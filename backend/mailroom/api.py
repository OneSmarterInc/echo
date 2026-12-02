import uuid
import hashlib
import time
from datetime import timedelta
from django.contrib.auth import authenticate, login, logout, get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpResponse
from django.middleware.csrf import get_token
from django.utils import timezone
from django.views.decorators.csrf import csrf_protect
from django.utils.decorators import method_decorator
from rest_framework.decorators import api_view, permission_classes, authentication_classes
from rest_framework.exceptions import ValidationError, PermissionDenied
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView
from .models import Sender, Group, Contact, Template, Campaign, Enrollment, Outbound, Incoming, Suppression, Draft, Audit
from .services import launch, validate_config
from .transport import encrypt, smtp, imap
from .validation import validate_record

User = get_user_model()


def owned(query, user):
    return query if user.is_staff else query.filter(owner=user)


def sender_scope(user):
    return Sender.objects.all() if user.is_staff else user.senders.all()


def check_email(value):
    value = str(value).strip().lower()
    try:
        validate_email(value)
    except DjangoValidationError:
        raise ValidationError('Enter a valid email address.')
    return value


def require_admin(user):
    if not user.is_staff:
        raise PermissionDenied('Administrator access required.')


def check_id(value):
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError):
        raise ValidationError('Invalid record identifier.')


def snapshot(user):
    suppressed = Suppression.objects.all()
    if not user.is_staff:
        known = Contact.objects.filter(group__owner=user).values('email')
        correspondents = Enrollment.objects.filter(campaign__owner=user).values('email')
        suppressed = suppressed.filter(Q(email__in=known) | Q(email__in=correspondents))
    senders = list(sender_scope(user).prefetch_related('users'))
    campaigns = list(owned(Campaign.objects.all(), user).prefetch_related('senders', 'enrollments__outbound', 'enrollments__incoming'))
    groups = owned(Group.objects.prefetch_related('contacts'), user)
    now = timezone.now()
    start_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    daily = dict(Outbound.objects.filter(enrollment__sender__in=senders, sent_at__gte=start_day).values('enrollment__sender_id').annotate(n=Count('id')).values_list('enrollment__sender_id', 'n'))
    sender_data = [{'id': str(s.id), 'name': s.name, 'email': s.email, 'provider': s.provider,
                    'host': s.host, 'port': s.port, 'imap': s.imap, 'limit': s.limit, 'status': s.status,
                    'sent': daily.get(s.id, 0), 'signatureHtml': s.signature_html, 'signatureCss': s.signature_css,
                    'lastSync': s.last_sync.isoformat() if s.last_sync else None, 'error': s.error} for s in senders]
    campaign_data, conversations, queue = [], [], []
    for campaign in campaigns:
        enrollments = list(campaign.enrollments.all())
        jobs = [job for enrollment in enrollments for job in enrollment.outbound.all()]
        accepted = [j for j in jobs if j.status == 'accepted']
        replies = [e for e in enrollments if list(e.incoming.all())]
        campaign_hours = [{'hour': h, 'sent': 0, 'replies': 0} for h in range(24)]
        for job in accepted:
            if job.sent_at and job.sent_at >= start_day:
                campaign_hours[job.sent_at.hour]['sent'] += 1
        for enrollment in replies:
            for message in enrollment.incoming.all():
                if message.received_at >= start_day:
                    campaign_hours[message.received_at.hour]['replies'] += 1
        campaign_data.append({**campaign.config, 'id': str(campaign.id), 'name': campaign.name, 'status': campaign.status,
                              'hourly': campaign_hours,
                              'senderIds': [str(s.id) for s in campaign.senders.all()],
                              'audience': [{'id': str(e.id), 'email': e.email, 'name': e.name, 'company': e.company} for e in enrollments],
                              'accepted': len(accepted), 'confirmed': sum(j.delivery == 'confirmed' for j in accepted),
                              'bounced': sum(j.delivery == 'bounced' for j in accepted), 'replies': len(replies),
                              'created': campaign.created.isoformat(), 'failed': sum(j.status == 'failed' for j in jobs)})
        for job in jobs:
            if job.delivery in ['reported', 'bounce_reported']:
                queue.append({'id': str(job.id), 'email': job.enrollment.email, 'campaign': campaign.name,
                              'status': 'Review delivery report', 'due': job.due_at.isoformat(),
                              'error': 'Delivery reported; not independently verified.' if job.delivery == 'reported' else 'Bounce reported; verify with provider before blocking this address.'})
            if job.status in ['queued', 'sending', 'uncertain', 'failed']:
                queue.append({'id': str(job.id), 'email': job.enrollment.email, 'campaign': campaign.name,
                              'status': job.status, 'due': job.due_at.isoformat(), 'error': job.error})
        for enrollment in replies:
            incoming = list(enrollment.incoming.all())
            outgoing = [j for j in enrollment.outbound.all() if j.status in ['accepted', 'queued', 'sending', 'uncertain']]
            messages = [{'id': str(m.id), 'direction': 'in', 'body': m.body, 'time': m.received_at.isoformat()} for m in incoming]
            messages += [{'id': str(j.id), 'direction': 'out', 'body': j.body,
                          'time': (j.sent_at or j.due_at).isoformat(), 'status': j.status} for j in outgoing]
            messages.sort(key=lambda m: m['time'])
            conversations.append({'id': str(enrollment.id), 'campaignId': str(campaign.id),
                                  'senderId': str(enrollment.sender_id),
                                  'contact': {'id': str(enrollment.id), 'name': enrollment.name, 'email': enrollment.email, 'company': enrollment.company},
                                  'subject': incoming[-1].subject, 'messages': messages, 'unread': any(m.unread for m in incoming),
                                  'archived': all(m.archived for m in incoming),
                                  'category': 'Replied' if messages[-1]['direction'] == 'out' else 'Needs reply'})
    accounts = User.objects.all().prefetch_related('senders') if user.is_staff else User.objects.filter(id=user.id).prefetch_related('senders')
    hours = [{'hour': h, 'sent': 0, 'replies': 0} for h in range(24)]
    for when in Outbound.objects.filter(enrollment__campaign__in=campaigns, sent_at__gte=start_day).values_list('sent_at', flat=True):
        hours[when.hour]['sent'] += 1
    for when in Incoming.objects.filter(enrollment__campaign__in=campaigns, received_at__gte=start_day).values_list('received_at', flat=True):
        hours[when.hour]['replies'] += 1
    return {'version': 1, 'currentAccountId': str(user.id), 'senders': sender_data,
            'groups': [{'id': str(g.id), 'name': g.name, 'description': g.description,
                        'contacts': [{'id': str(c.id), 'email': c.email, 'name': c.name, 'company': c.company} for c in g.contacts.all()]} for g in groups],
            'templates': [{**t.content, 'id': str(t.id)} for t in owned(Template.objects.all(), user)],
            'campaigns': campaign_data, 'conversations': conversations,
            'accounts': [{'id': str(a.id), 'name': a.first_name or a.username, 'email': a.email,
                          'role': 'Admin' if a.is_staff else 'User', 'active': a.is_active,
                          'senderIds': [str(s.id) for s in a.senders.all()]} for a in accounts],
            'suppression': [{'email': s.email, 'reason': s.reason if user.is_staff else 'Do not send'} for s in suppressed],
            'draft': Draft.objects.filter(owner=user).values_list('content', flat=True).first(),
            'activity': [f'{a.created.isoformat()} · {a.action}' for a in Audit.objects.filter(Q(actor=user) | Q(actor__isnull=True)).order_by('-created')[:100]],
            'queue': queue[:500], 'hourly': hours}


@api_view(['GET'])
@permission_classes([AllowAny])
def session(request):
    return Response({'csrfToken': get_token(request), 'authenticated': request.user.is_authenticated})


class LoginThrottle(SimpleRateThrottle):
    scope = 'login'

    def allow_request(self, request, view):
        # Atomic counters in the shared Redis cache; authenticated callers also count.
        # REMOTE_ADDR deliberately ignores client-supplied forwarding headers.
        identity = self.identity(request)
        now = time.time()
        bucket = int(now // self.duration)
        key = f'login:{type(self).__name__}:{hashlib.sha256(identity.encode()).hexdigest()}:{bucket}'
        self.retry_after = self.duration - now % self.duration
        if cache.add(key, 1, timeout=self.duration + 1):
            return True
        return cache.incr(key) <= self.num_requests

    def identity(self, request):
        return request.META.get('REMOTE_ADDR', 'unknown')

    def wait(self):
        return self.retry_after


class LoginAccountThrottle(LoginThrottle):
    def identity(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        return str(data.get('email', '')).strip().lower()


@method_decorator(csrf_protect, name='dispatch')
class Login(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [LoginThrottle, LoginAccountThrottle]

    def post(self, request):
        if not isinstance(request.data, dict) or not isinstance(request.data.get('password'), str):
            raise ValidationError('Email and password are required.')
        email = str(request.data.get('email', '')).strip().lower()
        user = authenticate(request, username=email, password=request.data.get('password', ''))
        if not user:
            return Response({'detail': 'Email or password is incorrect.'}, status=400)
        login(request, user)
        return Response({'csrfToken': get_token(request)})


@api_view(['POST'])
def sign_out(request):
    logout(request)
    return Response({'ok': True})


@api_view(['GET'])
def state(request):
    return Response(snapshot(request.user))


@api_view(['POST'])
def delete_group(request, identifier):
    with transaction.atomic():
        # Same user lock as imports: deletion cannot race a same-owner upsert.
        User.objects.select_for_update().get(pk=request.user.pk)
        group = Group.objects.select_for_update().filter(pk=identifier).first()
        if group:
            if not request.user.is_staff and group.owner_id != request.user.pk:
                raise PermissionDenied()
            group.delete()
            Audit.objects.create(actor=request.user, action='Deleted recipient group')
    # Campaign enrollments retain their independent recipient snapshot.
    return Response(snapshot(request.user))


def save_sender(user, data):
    require_admin(user)
    identifier = check_id(data.get('id'))
    old = Sender.objects.select_for_update().filter(id=identifier).first()
    if not old and not data.get('password'):
        raise ValidationError('A mailbox password is required for a new sender.')
    if data.get('status') == 'Ready' and (not old or old.status != 'Ready'):
        raise ValidationError('Use Test connection to enable a sender.')
    sender = old or Sender(id=identifier)
    email = check_email(data.get('email'))
    if Sender.objects.exclude(id=identifier).filter(email=email).exists():
        raise ValidationError('This sender already exists.')
    changed = any(str(getattr(sender, key)) != str(data.get(key)) for key in ['email', 'host', 'port', 'imap']) or bool(data.get('password'))
    for key in ['name', 'provider', 'host', 'imap']:
        value = str(data.get(key, '')).strip()
        if not value or len(value) > (253 if key in ['host', 'imap'] else 150):
            raise ValidationError('Enter valid sender names and server addresses.')
        setattr(sender, key, value)
    sender.email = email
    sender.port = int(data.get('port', 465))
    sender.limit = int(data.get('limit', 45))
    if sender.port not in [465, 587] or not 1 <= sender.limit <= 10000:
        raise ValidationError('Invalid mail port or sending limit.')
    if data.get('password'):
        sender.credential = encrypt(data['password'])
    sender.status = 'Not connected' if changed else data.get('status', sender.status)
    if sender.status not in ['Ready', 'Paused', 'Not connected']:
        raise ValidationError('Invalid sender status.')
    sender.signature_html = str(data.get('signatureHtml', ''))[:50000]
    sender.signature_css = str(data.get('signatureCss', ''))[:20000]
    sender.save()


def save_campaign(user, data):
    identifier = check_id(data.get('id'))
    campaign = Campaign.objects.select_for_update().filter(id=identifier).first()
    if campaign and not user.is_staff and campaign.owner_id != user.id:
        raise PermissionDenied()
    previous = campaign.status if campaign else 'Draft'
    status = data.get('status', 'Draft')
    if status not in ['Draft', 'Running', 'Scheduled', 'Paused', 'Archived', 'Completed']:
        raise ValidationError('Invalid campaign state.')
    if status == 'Completed' and previous != 'Completed':
        raise ValidationError('Campaign completion is determined by the sending worker.')
    if previous != 'Draft':
        if status == 'Draft' or previous == 'Archived' and status != 'Archived':
            raise ValidationError('Launched campaigns cannot become drafts. Duplicate the campaign instead.')
        campaign.status = status
        campaign.save(update_fields=['status'])
        return
    ids = [check_id(x) for x in data.get('senderIds', [])]
    selected = sender_scope(user).filter(id__in=ids)
    if selected.count() != len(set(ids)):
        raise PermissionDenied('Sender access denied.')
    group_ids = [check_id(x) for x in data.get('groupIds', [])]
    if owned(Group.objects.all(), user).filter(id__in=group_ids).count() != len(set(group_ids)):
        raise PermissionDenied('Recipient group access denied.')
    config = {k: data.get(k) for k in ['groupIds', 'steps', 'excludeRecent', 'start', 'timezone', 'windowStart', 'windowEnd', 'weekdays', 'interval']}
    validate_config(config)
    name = str(data.get('name', '')).strip()
    if not name or len(name) > 150:
        raise ValidationError('Campaign name is required, up to 150 characters.')
    campaign = campaign or Campaign(id=identifier, owner=user)
    campaign.name, campaign.config, campaign.status = name, config, status
    campaign.save()
    campaign.senders.set(selected)
    if status in ['Running', 'Scheduled']:
        launch(campaign, user)


@api_view(['POST'])
def mutate(request):
    if not isinstance(request.data, dict):
        raise ValidationError('Expected a workspace change object.')
    patch = request.data.get('patch', {})
    if not isinstance(patch, dict) or set(patch) - {'senders', 'groups', 'templates', 'campaigns', 'accounts', 'suppression', 'draft', 'conversations'}:
        raise ValidationError('Unsupported workspace change.')
    for key, value in patch.items():
        if key == 'draft':
            if value is not None and not isinstance(value, dict):
                raise ValidationError('Draft must be an object or null.')
        elif not isinstance(value, list) or len(value) > 1000 or any(not isinstance(row, dict) for row in value):
            raise ValidationError('Changes must contain lists of record objects, up to 1,000 per request.')
        else:
            for row in value:
                validate_record(row)
    try:
        with transaction.atomic():
            # Serializes account administration and changes by this user.
            list(User.objects.select_for_update().filter(Q(id=request.user.id) | Q(is_staff=True)).order_by('id'))
            for data in patch.get('senders', []):
                save_sender(request.user, data)
            for data in patch.get('groups', []):
                identifier = check_id(data['id'])
                group = Group.objects.filter(id=identifier).first()
                if group and not request.user.is_staff and group.owner_id != request.user.id:
                    raise PermissionDenied()
                if not str(data.get('name', '')).strip() or len(data['name']) > 150:
                    raise ValidationError('Group name is required, up to 150 characters.')
                group = group or Group(id=identifier, owner=request.user)
                group.name = data['name']
                group.description = str(data.get('description', ''))[:300]
                group.save()
                if len(data.get('contacts', [])) > 50000:
                    raise ValidationError('Import at most 50,000 contacts at a time.')
                contacts = {check_email(c['email']): c for c in data.get('contacts', [])}
                existing = set(group.contacts.values_list('email', flat=True))
                if len(existing | contacts.keys()) > 50000:
                    raise ValidationError('A group can contain at most 50,000 contacts.')
                Contact.objects.bulk_create([
                    Contact(group=group, email=email, name=c.get('name', ''), company=c.get('company', ''))
                    for email, c in contacts.items()
                ], batch_size=1000, update_conflicts=True, unique_fields=['group', 'email'], update_fields=['name', 'company'])
            for data in patch.get('templates', []):
                identifier = check_id(data['id'])
                template = Template.objects.filter(id=identifier).first()
                if template and not request.user.is_staff and template.owner_id != request.user.id:
                    raise PermissionDenied()
                if not all(str(data.get(k, '')).strip() for k in ['name', 'subject', 'body']):
                    raise ValidationError('Template name, subject, and plain-text message are required.')
                template = template or Template(id=identifier, owner=request.user)
                template.content = {k: data[k] for k in ['name', 'subject', 'body', 'format', 'html', 'css', 'accent', 'background', 'radius'] if k in data}
                template.save()
            for data in patch.get('campaigns', []):
                save_campaign(request.user, data)
            for data in patch.get('suppression', []):
                require_admin(request.user)
                Suppression.objects.get_or_create(email=check_email(data['email']), defaults={'reason': str(data.get('reason', 'Manual block'))[:100]})
            for data in patch.get('accounts', []):
                require_admin(request.user)
                account = User.objects.filter(pk=data.get('id')).first() if str(data.get('id', '')).isdigit() else None
                email = check_email(data['email'])
                if User.objects.exclude(pk=account.pk if account else None).filter(username=email).exists():
                    raise ValidationError('This login email already exists.')
                admin = data.get('role') == 'Admin'
                active = bool(data.get('active', True))
                if account and account.is_staff and (not admin or not active) and User.objects.filter(is_staff=True, is_active=True).count() <= 1:
                    raise ValidationError('Keep at least one active administrator.')
                if account and account.id == request.user.id and not active:
                    raise ValidationError('You cannot deactivate your own account.')
                if not account and not data.get('password'):
                    raise ValidationError('A password is required for a new account.')
                account = account or User()
                account.username = account.email = email
                account.first_name = str(data.get('name', ''))[:150]
                account.is_staff, account.is_active = admin, active
                if data.get('password'):
                    validate_password(data['password'], account)
                    account.set_password(data['password'])
                account.save()
                account.senders.set(Sender.objects.filter(id__in=[check_id(x) for x in data.get('senderIds', [])]))
            for data in patch.get('conversations', []):
                enrollment = Enrollment.objects.filter(id=check_id(data['id'])).select_related('campaign').first()
                if not enrollment or not request.user.is_staff and enrollment.campaign.owner_id != request.user.id:
                    raise PermissionDenied()
                if not enrollment.incoming.exists():
                    raise ValidationError('Only matched reply conversations can be updated.')
                enrollment.incoming.update(unread=bool(data.get('unread', False)), archived=bool(data.get('archived', False)))
                # Outgoing messages are created only through the dedicated reply endpoint.
            if 'draft' in patch:
                Draft.objects.update_or_create(owner=request.user, defaults={'content': patch['draft']})
            Audit.objects.create(actor=request.user, action='Updated '+', '.join(patch.keys()))
    except (ValueError, TypeError, KeyError, DjangoValidationError) as exc:
        raise ValidationError(str(exc) if isinstance(exc, DjangoValidationError) else 'Invalid field value.')
    return Response(snapshot(request.user))


@api_view(['POST'])
def test_sender(request, identifier):
    require_admin(request.user)
    sender = Sender.objects.filter(id=identifier).first()
    if not sender:
        raise ValidationError('Save the sender before testing.')
    outgoing = incoming = None
    try:
        outgoing = smtp(sender)
        incoming = imap(sender)
        status, _ = incoming.select('INBOX', readonly=True)
        if status != 'OK':
            raise ValueError('Cannot open inbox')
        sender.status, sender.error = 'Ready', ''
        sender.save(update_fields=['status', 'error'])
    except Exception:
        sender.status, sender.error = 'Not connected', 'Connection test failed. Check credentials, TLS ports, and the server allowlist.'
        sender.save(update_fields=['status', 'error'])
        return Response({'detail': sender.error}, status=400)
    finally:
        if outgoing:
            outgoing.close()
        if incoming:
            try:
                incoming.logout()
            except Exception:
                pass
    return Response(snapshot(request.user))


@api_view(['POST'])
def reply(request, identifier):
    with transaction.atomic():
        enrollment = Enrollment.objects.select_for_update().select_related('campaign', 'sender').filter(id=identifier).first()
        if not enrollment or not request.user.is_staff and enrollment.campaign.owner_id != request.user.id:
            raise PermissionDenied()
        if not sender_scope(request.user).filter(id=enrollment.sender_id).exists():
            raise PermissionDenied('You no longer have access to this mailbox.')
        last = enrollment.incoming.order_by('-received_at').first()
        if not last:
            raise ValidationError('No matched incoming reply exists.')
        if enrollment.sender.status != 'Ready' or Suppression.objects.filter(email=enrollment.email).exists():
            raise ValidationError('Sender unavailable or recipient suppressed.')
        body = str(request.data.get('body', '')).strip()
        if not body or len(body) > 100000:
            raise ValidationError('Enter a reply up to 100,000 characters.')
        identifier = check_id(request.data.get('id'))
        if not Outbound.objects.filter(id=identifier).exists():
            index = min([0]+list(enrollment.outbound.values_list('step', flat=True)))-1
            Outbound.objects.create(id=identifier, enrollment=enrollment, step=index, is_reply=True,
                                    subject=last.subject if last.subject.lower().startswith('re:') else 'Re: '+last.subject,
                                    body=body, due_at=timezone.now(), message_id=f'<{identifier}@{enrollment.sender.email.split("@")[1]}>', in_reply_to=last.message_id)
        Audit.objects.create(actor=request.user, action='Queued a conversation reply')
    return Response(snapshot(request.user))


@api_view(['GET', 'POST'])
@permission_classes([AllowAny])
@authentication_classes([])
def unsubscribe(request, token):
    enrollment = Enrollment.objects.filter(token=token).first()
    if not enrollment:
        return HttpResponse('Link not found.', status=404)
    if request.method == 'GET':
        return HttpResponse('<!doctype html><title>Unsubscribe from Echo</title><h1>Stop receiving these emails?</h1><form method="post"><button>Unsubscribe</button></form>')
    Suppression.objects.get_or_create(email=enrollment.email, defaults={'reason': 'Unsubscribed'})
    Enrollment.objects.filter(email=enrollment.email).update(stopped=True)
    Outbound.objects.filter(enrollment__email=enrollment.email, status='queued').update(status='cancelled')
    return HttpResponse('You have been unsubscribed.')


@api_view(['GET'])
@permission_classes([AllowAny])
def health(request):
    from django.db import connection
    with connection.cursor() as cursor:
        cursor.execute('SELECT 1')
    return Response({'status': 'ok'})
