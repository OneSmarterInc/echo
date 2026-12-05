"""Authenticated, audited maintenance actions; no direct client ledger writes."""
from django.contrib.auth import get_user_model, update_session_auth_hash
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.decorators import api_view, throttle_classes
from rest_framework.exceptions import ValidationError, PermissionDenied
from rest_framework.response import Response
from .api import LoginThrottle, require_admin, response_snapshot
from .models import Audit, Campaign, Contact, Enrollment, Group, Outbound, Sender, Suppression
from .services import schedule_next


class PasswordThrottle(LoginThrottle):
    rate = '5/min'

    def identity(self, request):
        return str(request.user.pk)


class PasswordInput(serializers.Serializer):
    currentPassword = serializers.CharField(trim_whitespace=False, max_length=4096)
    newPassword = serializers.CharField(trim_whitespace=False, max_length=4096)


@api_view(['POST'])
@throttle_classes([PasswordThrottle])
def change_password(request):
    data = PasswordInput(data=request.data)
    data.is_valid(raise_exception=True)
    with transaction.atomic():
        user = get_user_model().objects.select_for_update().get(pk=request.user.pk)
        if not user.check_password(data.validated_data['currentPassword']):
            raise ValidationError({'detail': 'Current password is incorrect.'})
        password = data.validated_data['newPassword']
        if user.check_password(password):
            raise ValidationError({'detail': 'Choose a different new password.'})
        try:
            validate_password(password, user)
        except DjangoValidationError as exc:
            raise ValidationError({'newPassword': exc.messages})
        user.set_password(password)
        user.save(update_fields=['password'])
        Audit.objects.create(actor=user, action='Changed own password', target_kind='account', target_id=str(user.pk))
        update_session_auth_hash(request, user)
    return Response({'detail': 'Password changed. Other sessions will be signed out.'})


class ResolutionInput(serializers.Serializer):
    outcome = serializers.ChoiceField(choices=['sent', 'not_sent'])
    note = serializers.CharField(max_length=500)
    sentAt = serializers.DateTimeField(required=False)

    def validate(self, attrs):
        if attrs['outcome'] == 'sent':
            if 'sentAt' not in attrs or attrs['sentAt'] > timezone.now():
                raise ValidationError({'sentAt': 'Enter the past submission time shown by your provider.'})
        return attrs


@api_view(['POST'])
def resolve_uncertain(request, identifier):
    data = ResolutionInput(data=request.data)
    data.is_valid(raise_exception=True)
    visible = Outbound.objects.all()
    if not request.user.is_staff:
        visible = visible.filter(enrollment__campaign__owner=request.user)
    candidate = get_object_or_404(visible.select_related('enrollment'), pk=identifier)
    with transaction.atomic():
        Sender.objects.select_for_update().get(pk=candidate.enrollment.sender_id)
        campaign = Campaign.objects.select_for_update().get(pk=candidate.enrollment.campaign_id)
        job = Outbound.objects.select_for_update().get(pk=identifier)
        enrollment = Enrollment.objects.select_for_update().get(pk=job.enrollment_id)
        if job.status != 'uncertain':
            raise ValidationError({'detail': 'This message is no longer awaiting resolution. Refresh the queue.'})
        values = data.validated_data
        if values['outcome'] == 'sent':
            job.status, job.sent_at = 'accepted', values['sentAt']
        else:
            if Suppression.objects.filter(email=enrollment.email).exists() or (enrollment.stopped and not job.is_reply) or campaign.status in ['Archived', 'Completed']:
                raise ValidationError({'detail': 'This message cannot be retried because the recipient or campaign is stopped.'})
            job.status, job.due_at = 'queued', timezone.now()
        job.error = ''
        job.save(update_fields=['status', 'sent_at', 'due_at', 'error'])
        if job.status == 'accepted' and not job.is_reply:
            schedule_next(enrollment)
        Audit.objects.create(actor=request.user, action='Resolved uncertain submission', target_kind='outbound', target_id=str(job.pk), details={'outcome': values['outcome'], 'note': values['note'], 'sentAt': job.sent_at.isoformat() if job.sent_at else None})
    return Response(response_snapshot(request))


@api_view(['POST'])
def remove_contact(request, identifier):
    visible = Contact.objects.all() if request.user.is_staff else Contact.objects.filter(group__owner=request.user)
    candidate = get_object_or_404(visible, pk=identifier)
    with transaction.atomic():
        group = Group.objects.select_for_update().get(pk=candidate.group_id)
        contact = get_object_or_404(Contact.objects.select_for_update(), pk=identifier)
        contact.delete()
        group.revision += 1
        group.save(update_fields=['revision'])
        Audit.objects.create(actor=request.user, action='Removed contact from group', target_kind='contact', target_id=str(identifier), details={'groupId': str(group.pk)})
    return Response(response_snapshot(request))


class SuppressionInput(serializers.Serializer):
    email = serializers.EmailField()
    reason = serializers.CharField(max_length=500)


@api_view(['POST'])
def remove_suppression(request):
    require_admin(request.user)
    data = SuppressionInput(data=request.data)
    data.is_valid(raise_exception=True)
    email = data.validated_data['email'].lower()
    with transaction.atomic():
        block = get_object_or_404(Suppression.objects.select_for_update(), email=email)
        if block.reason.strip().casefold().startswith('unsubscrib'):
            raise PermissionDenied('Unsubscribe blocks cannot be removed. Recipient consent policy is required.')
        Audit.objects.create(actor=request.user, action='Removed suppression', target_kind='suppression', target_id=str(block.pk), details={'email': email, 'previousReason': block.reason, 'reason': data.validated_data['reason']})
        block.delete()
    # Previously cancelled/failed messages remain unchanged; this permits future campaigns.
    return Response(response_snapshot(request))
