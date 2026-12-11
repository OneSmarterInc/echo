"""Account-isolated operational endpoints for integration keys."""
import uuid
import json
from django.core.serializers.json import DjangoJSONEncoder
from django.db.models import Q, Count, Exists, OuterRef, F, Value, CharField
from django.db.models.functions import Cast, Coalesce
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError, MethodNotAllowed
from rest_framework.response import Response
from .integration_api import IntegrationView, require_scope, idempotent, account_rows, page
from .models import Campaign, Enrollment, Outbound, Incoming, Suppression, Contact, Audit, Sender
from .account_suppression import is_suppressed


def campaigns(user):
    return Campaign.objects.filter(owner=user, deleted_at__isnull=True)


def jobs(user):
    return Outbound.objects.filter(enrollment__campaign__in=campaigns(user))


def audit(request, action, kind='', identifier='', **details):
    Audit.objects.create(actor=request.user, action='API ' + action, target_kind=kind,
                         target_id=str(identifier), details=json.loads(json.dumps({'apiKeyId': str(request.auth.pk), **details}, cls=DjangoJSONEncoder)))


def outbound(row):
    return {'id': str(row.pk), 'campaignId': str(row.enrollment.campaign_id),
            'email': row.enrollment.email, 'senderId': str(row.enrollment.sender_id),
            'status': row.status, 'delivery': row.delivery, 'dueAt': row.due_at,
            'sentAt': row.sent_at, 'subject': row.subject, 'error': row.error,
            'step': row.step, 'isReply': row.is_reply, 'messageId': row.message_id}


def filtered_jobs(request, rows):
    identifier = request.query_params.get('campaignId')
    if identifier:
        identifier = serializers.UUIDField().run_validation(identifier)
        get_object_or_404(campaigns(request.user), pk=identifier)
        rows = rows.filter(enrollment__campaign_id=identifier)
    search = request.query_params.get('search', '').strip()[:200]
    if search:
        rows = rows.filter(Q(enrollment__email__icontains=search) | Q(subject__icontains=search))
    return rows.select_related('enrollment').defer('body', 'html', 'enrollment__attributes')


class Dashboard(IntegrationView):
    def get(self, request):
        require_scope(request, 'dashboard:read')
        rows = campaigns(request.user)
        source = request.query_params.get('source', 'all')
        if source not in ['api', 'portal', 'all']:
            raise ValidationError('source must be api, portal or all.')
        if source != 'all': rows = rows.filter(created_via=source)
        mail = Outbound.objects.filter(enrollment__campaign__in=rows)
        from django.db.models.functions import ExtractHour
        from datetime import timedelta
        accepted = mail.filter(status='accepted', is_reply=False)
        since = timezone.now() - timedelta(hours=24)
        trend = dict(accepted.filter(sent_at__gte=since).annotate(hour=ExtractHour('sent_at', tzinfo=timezone.get_default_timezone())).values('hour').annotate(n=Count('pk')).values_list('hour','n'))
        return Response({'campaigns': dict(rows.values('status').annotate(n=Count('pk')).values_list('status', 'n')),
                         'messages': dict(mail.values('status').annotate(n=Count('pk')).values_list('status', 'n')),
                         'delivery': dict(mail.values('delivery').annotate(n=Count('pk')).values_list('delivery', 'n')),
                         'imagesLoaded': accepted.filter(first_image_load_at__isnull=False).count(),
                         'readReceipts': accepted.filter(read_receipt_at__isnull=False).count(),
                         'replies': Incoming.objects.filter(enrollment__campaign__in=rows).count(),
                         'hourlyAccepted': [{'hour':hour, 'count':trend.get(hour,0)} for hour in range(24)],
                         'trendSince':since, 'trendTimezone':str(timezone.get_default_timezone()),
                         'source': source, 'note': 'Provider acceptance does not prove inbox placement.'})


class Inbox(IntegrationView):
    def get(self, request, identifier=None):
        require_scope(request, 'inbox:read')
        rows = Enrollment.objects.filter(campaign__in=campaigns(request.user)).filter(
            Exists(Incoming.objects.filter(enrollment_id=OuterRef('pk'))))
        if identifier:
            item = get_object_or_404(rows, pk=identifier)
            left = item.incoming.order_by().annotate(key=Cast('id', CharField()), direction=Value('in'),
                time=F('received_at'), status=Value('received')).values('key', 'body', 'direction', 'time', 'status')
            right = item.outbound.filter(status__in=['accepted', 'queued', 'sending', 'uncertain']).order_by().annotate(
                key=Cast('id', CharField()), direction=Value('out'), time=Coalesce('sent_at', 'due_at')).values('key', 'body', 'direction', 'time', 'status')
            return Response(page(request, left.union(right, all=True).order_by('-time', '-key'), lambda row: row))
        search = request.query_params.get('search', '').strip()[:200]
        if search: rows = rows.filter(Q(email__icontains=search) | Q(name__icontains=search))
        rows = rows.order_by('email', 'pk')
        rows = rows.annotate(unread=Exists(Incoming.objects.filter(enrollment_id=OuterRef('pk'), unread=True)),
                             unarchived=Exists(Incoming.objects.filter(enrollment_id=OuterRef('pk'), archived=False)))
        return Response(page(request, rows, lambda row: {'id': str(row.pk), 'email': row.email,
            'name': row.name, 'campaignId': str(row.campaign_id), 'senderId': str(row.sender_id),
            'unread': row.unread, 'archived': not row.unarchived}))

    def patch(self, request, identifier=None):
        if identifier is None:
            raise MethodNotAllowed('PATCH')
        require_scope(request, 'inbox:write')
        class Flags(serializers.Serializer):
            unread = serializers.BooleanField(required=False)
            archived = serializers.BooleanField(required=False)
        form = Flags(data=request.data)
        form.is_valid(raise_exception=True)
        if not form.validated_data: raise ValidationError('Provide unread or archived.')
        def update():
            item = get_object_or_404(Enrollment.objects.select_for_update(), pk=identifier, campaign__in=campaigns(request.user))
            if not item.incoming.exists(): raise ValidationError('No matched conversation.')
            item.incoming.update(**form.validated_data)
            audit(request, 'updated conversation', 'enrollment', identifier)
            return {'id': str(identifier), **form.validated_data}, 200
        return idempotent(request, update)


class Reply(IntegrationView):
    def post(self, request, identifier):
        require_scope(request, 'inbox:send')
        class Input(serializers.Serializer):
            body = serializers.CharField(max_length=100000)
        form = Input(data=request.data)
        form.is_valid(raise_exception=True)
        def create():
            item = get_object_or_404(Enrollment.objects.select_for_update().select_related('sender'), pk=identifier, campaign__in=campaigns(request.user))
            if not account_rows('senders', request.user).filter(pk=item.sender_id, status='Ready').exists():
                raise PermissionDenied('Mailbox is not assigned and ready.')
            if is_suppressed(item.email, request.user.pk): raise ValidationError('Recipient is suppressed.')
            last = item.incoming.order_by('-received_at').first()
            if not last: raise ValidationError('No matched incoming reply exists.')
            message_id = uuid.uuid4()
            step = min([0] + list(item.outbound.values_list('step', flat=True))) - 1
            row = Outbound.objects.create(id=message_id, enrollment=item, step=step, is_reply=True, integration_scoped=True,
                subject=(last.subject if last.subject.lower().startswith('re:') else 'Re: '+last.subject)[:998],
                body=form.validated_data['body'], due_at=timezone.now(),
                message_id=f'<{message_id}@{item.sender.email.split("@")[1]}>', in_reply_to=last.message_id)
            audit(request, 'queued reply', 'outbound', row.pk)
            return outbound(row), 202
        return idempotent(request, create)


class Queue(IntegrationView):
    def get(self, request):
        require_scope(request, 'queue:read')
        rows = jobs(request.user).filter(status__in=['queued','preparing','prepared','sending','failed','uncertain'])
        state = request.query_params.get('status')
        if state:
            if state not in ['queued','preparing','prepared','sending','failed','uncertain']: raise ValidationError('Unknown queue status.')
            rows = rows.filter(status=state)
        return Response(page(request, filtered_jobs(request, rows).order_by('due_at', 'pk'), outbound))


class Resolve(IntegrationView):
    def post(self, request, identifier):
        require_scope(request, 'queue:write')
        from .maintenance_api import ResolutionInput
        from .services import schedule_next
        form = ResolutionInput(data=request.data)
        form.is_valid(raise_exception=True)
        def resolve():
            candidate = get_object_or_404(jobs(request.user).select_related('enrollment'), pk=identifier)
            Sender.objects.select_for_update().get(pk=candidate.enrollment.sender_id)
            campaign = Campaign.objects.select_for_update().get(pk=candidate.enrollment.campaign_id)
            row = Outbound.objects.select_for_update().get(pk=identifier)
            item = Enrollment.objects.select_for_update().get(pk=row.enrollment_id)
            if row.status != 'uncertain': raise ValidationError('This message is not awaiting resolution.')
            data = form.validated_data
            if data['outcome'] == 'sent': row.status, row.sent_at = 'accepted', data['sentAt']
            else:
                if is_suppressed(item.email, request.user.pk) or (item.stopped and not row.is_reply) or campaign.status in ['Archived','Completed']:
                    raise ValidationError('The recipient or campaign is stopped.')
                if not account_rows('senders', request.user).filter(pk=item.sender_id, status='Ready').exists():
                    raise PermissionDenied('Mailbox is not assigned and ready.')
                row.status, row.due_at = 'queued', timezone.now()
            row.error = ''
            row.integration_scoped = True
            row.save(update_fields=['status','sent_at','due_at','error','integration_scoped'])
            if row.status == 'accepted' and not row.is_reply: schedule_next(item)
            audit(request, 'resolved uncertain submission', 'outbound', row.pk, **data)
            return outbound(row), 200
        return idempotent(request, resolve)


def bounce(row):
    from .bounces import explain
    return {**outbound(row), 'category': row.bounce_category, 'analysis': explain(row.bounce_evidence, row.bounce_category),
            'evidence': row.bounce_evidence, 'reported': row.bounce_reported_at, 'reviewed': row.bounce_reviewed_at,
            'recoveryState': row.recovery_state, 'recoveryMessage': row.recovery_message, 'stopped': row.enrollment.stopped}


class Bounces(IntegrationView):
    def get(self, request, identifier=None):
        require_scope(request, 'bounces:read')
        rows = filtered_jobs(request, jobs(request.user).filter(delivery__in=['bounce_reported','bounced']))
        if identifier: return Response(bounce(get_object_or_404(rows, pk=identifier)))
        return Response(page(request, rows.order_by('-bounce_reported_at', 'pk'), bounce))


class BounceAction(IntegrationView):
    def post(self, request, action, identifier=None):
        require_scope(request, 'bounces:write')
        if action not in ['recover', 'recover-all', 'review']: raise ValidationError('Unknown action.')
        def update():
            rows = jobs(request.user).filter(delivery__in=['bounce_reported','bounced'])
            if identifier:
                row = get_object_or_404(rows.select_for_update(), pk=identifier)
                if action == 'review':
                    if not row.bounce_reviewed_at:
                        row.bounce_reviewed_at = timezone.now()
                        row.save(update_fields=['bounce_reviewed_at'])
                    audit(request, 'reviewed bounce', 'outbound', identifier)
                    return {'reviewed': row.bounce_reviewed_at}, 200
                rows = rows.filter(pk=identifier)
            elif action != 'recover-all': raise ValidationError('Message ID required.')
            from .bounce_recovery import missing_reports
            if action == 'recover-all': rows = missing_reports(rows)
            # Recovery reads the mailbox: a revoked assignment must remain revoked.
            rows = rows.filter(enrollment__sender__in=account_rows('senders', request.user))
            count = rows.exclude(recovery_state__in=['queued','running']).update(recovery_state='pending', recovery_message='Queued for report recovery.', integration_scoped=True)
            audit(request, 'requested bounce recovery', requested=count)
            return {'requested': count, 'state': 'pending'}, 202
        return idempotent(request, update)


class Suppressions(IntegrationView):
    def get(self, request):
        require_scope(request, 'suppressions:read')
        from .models import AccountSuppression
        contacts = Contact.objects.filter(group__owner=request.user).values('email')
        enrolled = Enrollment.objects.filter(campaign__owner=request.user).values('email')
        global_rows = Suppression.objects.filter(Q(email__in=contacts) | Q(email__in=enrolled)).annotate(
            scope=Value('global'), display_reason=Value('Do not send')).values('email', 'scope', 'display_reason', 'created')
        local_rows = AccountSuppression.objects.filter(owner=request.user).annotate(
            scope=Value('account'), display_reason=F('reason')).values('email', 'scope', 'display_reason', 'created')
        return Response(page(request, global_rows.union(local_rows, all=True).order_by('email', 'scope'), lambda row: {
            'email': row['email'], 'reason': row['display_reason'], 'scope': row['scope'], 'created': row['created']}))

    def post(self, request):
        require_scope(request, 'suppressions:write')
        class Input(serializers.Serializer):
            email = serializers.EmailField()
            reason = serializers.CharField(max_length=100, default='Manual block')
        form = Input(data=request.data)
        form.is_valid(raise_exception=True)
        def create():
            from .models import AccountSuppression
            row, _ = AccountSuppression.objects.get_or_create(owner=request.user,
                email=form.validated_data['email'].lower(), defaults={'reason':form.validated_data['reason']})
            audit(request, 'suppressed recipient', 'account_suppression', row.pk)
            return {'email':row.email, 'reason':row.reason, 'scope':'account'}, 201
        return idempotent(request, create)

    def delete(self, request):
        require_scope(request, 'suppressions:write')
        class Input(serializers.Serializer):
            email = serializers.EmailField()
            reason = serializers.CharField(max_length=500)
        form = Input(data=request.data)
        form.is_valid(raise_exception=True)
        def remove():
            from .models import AccountSuppression
            row = get_object_or_404(AccountSuppression.objects.select_for_update(), owner=request.user,
                                    email=form.validated_data['email'].lower())
            if row.reason.strip().casefold().startswith('unsubscrib'):
                raise PermissionDenied('Unsubscribe blocks cannot be removed through this API.')
            audit(request, 'removed account suppression', 'account_suppression', row.pk,
                  email=row.email, reason=form.validated_data['reason'])
            row.delete()
            return {'removed':True, 'scope':'account', 'note':'Global opt-outs and existing recipient holds are unchanged.'}, 200
        return idempotent(request, remove)


class Render(IntegrationView):
    def post(self, request):
        require_scope(request, 'templates:read')
        from .email_render_api import PreviewSerializer
        from .transport import render_html
        form = PreviewSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        return Response({'html': render_html(form.validated_data['html'], form.validated_data['css'], {})})


class Audience(IntegrationView):
    def post(self, request):
        require_scope(request, 'campaigns:read')
        from .planning_api import AudienceRequest
        from .audience import audience_summary
        from .models import Group
        form = AudienceRequest(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        if data.get('campaignId'): get_object_or_404(campaigns(request.user), pk=data['campaignId'])
        if Group.objects.filter(owner=request.user, pk__in=data['groupIds']).count() != len(set(data['groupIds'])):
            raise PermissionDenied('Recipient group access denied.')
        if account_rows('senders', request.user).filter(pk__in=data['senderIds']).count() != len(set(data['senderIds'])):
            raise PermissionDenied('Sender access denied.')
        return Response(audience_summary(data, request.user))


class Recipients(IntegrationView):
    def get(self, request, identifier):
        require_scope(request, 'campaigns:read')
        campaign = get_object_or_404(campaigns(request.user), pk=identifier)
        rows = campaign.enrollments.order_by('email', 'pk')
        search = request.query_params.get('search', '').strip()[:200]
        if search: rows = rows.filter(Q(email__icontains=search) | Q(name__icontains=search))
        return Response(page(request, rows, lambda row: {'id': str(row.pk), 'email': row.email,
            'name': row.name, 'company': row.company, 'senderId': str(row.sender_id), 'stopped': row.stopped,
            'attributes': row.attributes}))

class RecipientExport(IntegrationView):
    kind = 'campaigns'

    def get(self, request, identifier):
        require_scope(request, self.kind + ':read')
        import csv
        import io
        from django.http import StreamingHttpResponse
        from .models import Group
        if self.kind == 'groups':
            group = get_object_or_404(Group, pk=identifier, owner=request.user)
            records = group.contacts.order_by('email')
        else:
            campaign = get_object_or_404(campaigns(request.user), pk=identifier)
            records = campaign.enrollments.order_by('email')
        def stream():
            buffer = io.StringIO()
            writer = csv.writer(buffer)
            writer.writerow(['email', 'name', 'company', 'stopped'])
            yield buffer.getvalue()
            for row in records.iterator(chunk_size=1000):
                buffer.seek(0); buffer.truncate(0)
                values = [row.email, row.name, row.company, str(getattr(row, 'stopped', False))]
                writer.writerow(["'"+value if value.lstrip().startswith(('=', '+', '-', '@')) else value for value in values])
                yield buffer.getvalue()
        response = StreamingHttpResponse(stream(), content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = 'attachment; filename="recipients.csv"'
        response['Cache-Control'] = 'no-store'
        return response


class GroupContact(IntegrationView):
    def patch(self, request, identifier, contact_id):
        require_scope(request, 'groups:write')
        from .models import Group
        from .serializers import ContactSerializer
        form = ContactSerializer(data=request.data, partial=True)
        form.is_valid(raise_exception=True)
        def update():
            group = get_object_or_404(Group.objects.select_for_update(), pk=identifier, owner=request.user)
            row = get_object_or_404(Contact, pk=contact_id, group=group)
            data = form.validated_data
            if 'email' in data:
                data['email'] = data['email'].lower()
                if group.contacts.exclude(pk=row.pk).filter(email=data['email']).exists():
                    raise ValidationError('This email already belongs to the group.')
            for key, value in data.items(): setattr(row, key, value)
            row.save()
            group.revision += 1
            group.columns = sorted(set(group.columns) | set(row.attributes))
            group.save(update_fields=['revision','columns'])
            audit(request, 'updated group contact', 'contact', row.pk)
            return {'id':str(row.pk),'email':row.email,'name':row.name,'company':row.company,'attributes':row.attributes}, 200
        return idempotent(request, update)

    def delete(self, request, identifier, contact_id):
        require_scope(request, 'groups:write')
        from .models import Group
        def remove():
            group = get_object_or_404(Group.objects.select_for_update(), pk=identifier, owner=request.user)
            row = get_object_or_404(Contact, pk=contact_id, group=group)
            row.delete()
            group.revision += 1
            group.save(update_fields=['revision'])
            audit(request, 'removed group contact', 'contact', contact_id)
            return {'removed':True}, 200
        return idempotent(request, remove)


class GroupExport(RecipientExport):
    kind = 'groups'
