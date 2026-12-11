"""Authenticated, durable sequence tests, isolated from the campaign ledger."""
from .account_suppression import is_suppressed, blocked_emails

from datetime import timedelta
from types import SimpleNamespace
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.decorators import api_view, throttle_classes, permission_classes, authentication_classes
from rest_framework.permissions import AllowAny
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from celery import shared_task
from .models import CampaignTestBatch, Audit
from .serializers import StepSerializer
from .transport import smtp, render_html, build_message
from .personalization import personalize


class TestThrottle(UserRateThrottle):
    rate = '10/hour'
    scope = 'sequence_tests'


class TestRequest(serializers.Serializer):
    requestId = serializers.UUIDField()
    stepIndex = serializers.IntegerField(min_value=0, required=False)
    senderId = serializers.UUIDField()
    fromEmail = serializers.EmailField(required=False, allow_blank=True)
    fromName = serializers.CharField(max_length=200, required=False, allow_blank=True)
    emails = serializers.ListField(child=serializers.EmailField(), min_length=1, max_length=5)
    steps = serializers.ListField(child=StepSerializer(), min_length=1, max_length=20)


def projection(batch):
    messages = []
    for index, item in enumerate(batch.payload['messages']):
        status = (
            'sent'
            if index < batch.cursor
            else batch.status
            if index == batch.cursor
            else 'not_sent'
            if batch.status in ['failed', 'uncertain']
            else 'waiting'
        )
        messages.append(
            {
                'email': item['email'],
                'label': item['label'],
                'status': status,
                'error': batch.error if index == batch.cursor else '',
            }
        )
    return {'id': str(batch.pk), 'status': batch.status, 'messages': messages}


@api_view(['POST'])
@throttle_classes([TestThrottle])
def create_test(request):
    from .api import sender_scope

    data = TestRequest(data=request.data)
    data.is_valid(raise_exception=True)
    values = data.validated_data
    sender = sender_scope(request.user).filter(pk=values['senderId'], status='Ready').first()
    if not sender:
        raise PermissionDenied('Choose an assigned sender with a working connection.')
    emails = list(dict.fromkeys(email.lower() for email in values['emails']))
    if blocked_emails(emails, request.user.pk):
        raise ValidationError('A test address is suppressed. Use another controlled inbox.')
    selected_step = values.get('stepIndex')
    if request.path.endswith('/single/') and selected_step is None:
        raise ValidationError('Choose an active email to test.')
    if selected_step is not None and (
        selected_step >= len(values['steps']) or values['steps'][selected_step].get('disabled')
    ):
        raise ValidationError('Choose an active email to test.')
    messages = [
        {'email': email, 'step': step, 'label': 'First email' if i == 0 else f'Follow-up {i}'}
        for email in emails
        for i, step in enumerate(values['steps'])
        if not step.get('disabled') and (selected_step is None or i == selected_step)
    ]
    if not messages:
        raise ValidationError('Add at least one active email.')
    from .sender_identity import from_address, from_name
    payload = {'messages': messages, 'fromEmail': from_address(sender, values.get('fromEmail', '')), 'fromName': from_name(sender, values.get('fromName', ''))}
    with transaction.atomic():
        batch, created = CampaignTestBatch.objects.get_or_create(
            owner=request.user,
            request_id=values['requestId'],
            defaults={'sender': sender, 'payload': payload},
        )
        if batch.sender_id != sender.pk or batch.payload != payload:
            raise ValidationError('This test identifier was already used. Start a new test.')
        if created:
            Audit.objects.create(
                actor=request.user,
                action='Queued campaign sequence test',
                details={'batch': str(batch.pk), 'messages': len(messages)},
            )
    # Periodic dispatch also picks up this durable batch if the worker is offline.
    return Response(projection(batch), status=202)


@api_view(['GET'])
def test_status(request, identifier):
    rows = (
        CampaignTestBatch.objects.all()
        if request.user.is_staff
        else CampaignTestBatch.objects.filter(owner=request.user)
    )
    return Response(projection(get_object_or_404(rows, pk=identifier)))


def test_sender_scope(batch):
    """Recheck integration ownership even when the key belongs to portal staff."""
    if batch.payload.get('createdVia') == 'api':
        from .integration_api import account_rows
        return account_rows('senders', batch.owner)
    from .api import sender_scope
    return sender_scope(batch.owner)


@shared_task
def send_test_message(identifier):
    with transaction.atomic():
        batch = (
            CampaignTestBatch.objects.select_for_update()
            .select_related('sender', 'owner')
            .filter(pk=identifier)
            .first()
        )
        if not batch or batch.status != 'queued':
            return
        if (
            not batch.owner.is_active
            or not test_sender_scope(batch).filter(pk=batch.sender_id, status='Ready').exists()
        ):
            batch.status, batch.error = 'failed', 'Sender unavailable or permission removed.'
            batch.save(update_fields=['status', 'error', 'updated'])
            return
        batch.status = 'sending'
        batch.save(update_fields=['status', 'updated'])
    client = None
    submitting = False
    try:
        item = batch.payload['messages'][batch.cursor]
        if is_suppressed(item['email'], batch.owner_id):
            raise ValueError('Recipient unsubscribed or blocked.')
        from .opt_out import preview_unsubscribe_url
        step = item['step']
        fields = {'email': item['email'], 'first_name': '', 'last_name': '', 'name': ''}
        outbound = SimpleNamespace(
            enrollment=SimpleNamespace(sender=batch.sender, email=item['email'], from_email=batch.payload.get('fromEmail', ''), from_name=batch.payload.get('fromName', '')),
            subject=personalize(step['subject'], fields),
            body=personalize(step['body'], fields),
            html=render_html(step.get('html', ''), step.get('css', ''), fields, step)
            if step.get('format') == 'html'
            else '',
            message_id=f'<echo-test-{batch.pk}-{batch.cursor}@{batch.sender.email.split("@")[1]}>',
            is_reply=True,
            preview_unsubscribe_url=preview_unsubscribe_url(batch, batch.cursor),
            read_receipt_requested=False,
            in_reply_to='',
            image_tracking=False,
        )
        message = build_message(outbound)
        client = smtp(batch.sender)
        batch.owner.refresh_from_db()
        # Recheck authorization immediately before submission.
        if (
            not test_sender_scope(batch).filter(pk=batch.sender_id, status='Ready').exists()
            or not type(batch.owner).objects.filter(pk=batch.owner_id, is_active=True).exists()
        ):
            raise ValueError('Sender unavailable or permission removed.')
        if is_suppressed(item['email'], batch.owner_id):
            raise ValueError('Recipient unsubscribed or blocked.')
        submitting = True
        refused = client.send_message(message, from_addr=batch.sender.email, to_addrs=[item['email']])
        if refused:
            raise ValueError('Provider refused the test recipient.')
        batch.cursor += 1
        batch.status = 'complete' if batch.cursor == len(batch.payload['messages']) else 'queued'
        batch.error = ''
    except Exception:
        import smtplib
        import sys

        exc = sys.exc_info()[1]
        batch.status = (
            'uncertain'
            if submitting
            and not isinstance(
                exc, (smtplib.SMTPResponseException, smtplib.SMTPRecipientsRefused, ValueError)
            )
            else 'failed'
        )
        batch.error = (
            'Submission outcome unknown; check the test inbox before sending again.'
            if batch.status == 'uncertain'
            else 'Test send failed. Check the sender connection and recipient address.'
        )
    finally:
        if client:
            try:
                client.close()
            except Exception:
                pass
    batch.save(update_fields=['cursor', 'status', 'error', 'updated'])


def dispatch_tests():
    CampaignTestBatch.objects.filter(
        status='sending', updated__lt=timezone.now() - timedelta(minutes=5)
    ).update(
        status='uncertain', error='Worker interrupted; inspect the test inbox before repeating.'
    )
    for identifier in (
        CampaignTestBatch.objects.filter(status='queued')
        .order_by('created')
        .values_list('pk', flat=True)[:100]
    ):
        send_test_message.apply_async(args=[str(identifier)], expires=30)


@api_view(['GET', 'POST'])
@permission_classes([AllowAny])
@authentication_classes([])
def preview_unsubscribe(request, token):
    from django.core import signing
    from django.http import HttpResponse
    from .unsubscribe_page import render_page
    try:
        values = signing.loads(token, salt='echo.preview-unsubscribe')
        batch = CampaignTestBatch.objects.select_related('sender').get(pk=values['batch'])
        index = values['index']
        if not isinstance(index, int) or index < 0:
            raise ValueError()
        item = batch.payload['messages'][index]
    except (signing.BadSignature, CampaignTestBatch.DoesNotExist, KeyError, IndexError, TypeError, ValueError):
        return HttpResponse('Link not found.', status=404)
    # Deliberately no writes: test links must never create a real suppression.
    enrollment = SimpleNamespace(email=item['email'], sender=batch.sender, from_name=batch.payload.get('fromName', ''))
    return HttpResponse(render_page(enrollment, complete=request.method == 'POST', preview=True), headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'})
