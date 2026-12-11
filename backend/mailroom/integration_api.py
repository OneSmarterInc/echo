"""Account-scoped integration API; bearer keys never authorize portal sessions."""
import hashlib
import hmac
import json
import secrets
import uuid
from datetime import timedelta
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied, ValidationError, MethodNotAllowed
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView
from .authentication import VerifiedSessionAuthentication
from .models import APIKey, IntegrationIdempotency, Audit, Sender, Group, Contact, Template, Campaign, Outbound, CampaignTestBatch
from .serializers import SenderSerializer, GroupSerializer, TemplateSerializer, CampaignSerializer, ContactSerializer

SCOPES = ['senders:read', 'senders:write', 'senders:test', 'groups:read', 'groups:write',
          'templates:read', 'templates:write', 'campaigns:read', 'campaigns:write', 'campaigns:send', 'campaigns:test', 'inbox:read', 'inbox:write', 'inbox:send',
          'queue:read', 'queue:write', 'bounces:read', 'bounces:write', 'suppressions:read', 'suppressions:write', 'dashboard:read']
MODELS = {'senders': Sender, 'groups': Group, 'templates': Template, 'campaigns': Campaign}


def provenance(row):
    owner = getattr(row, 'owner', None) or getattr(row, 'created_by', None)
    key = getattr(row, 'created_by_key', None)
    return {'ownerId': str(owner.pk) if owner else None,
            'ownerName': (owner.first_name or owner.email or owner.username) if owner else 'Shared mailbox',
            'createdVia': row.created_via, 'apiKeyId': str(key.pk) if key else None,
            'apiKeyName': key.name if key else None}


def key_projection(key):
    return {'id': str(key.pk), 'name': key.name, 'prefix': key.prefix,
            'ownerId': str(key.owner_id), 'ownerName': key.owner.first_name or key.owner.email,
            'scopes': key.scopes, 'created': key.created, 'expiresAt': key.expires_at,
            'revokedAt': key.revoked_at, 'lastUsedAt': key.last_used_at,
            'active': key.revoked_at is None and key.expires_at > timezone.now() and key.owner.is_active}


class KeyInput(serializers.Serializer):
    name = serializers.CharField(max_length=100)
    ownerId = serializers.IntegerField(required=False, min_value=1)
    scopes = serializers.ListField(child=serializers.ChoiceField(choices=SCOPES), min_length=1, max_length=len(SCOPES))
    expiresAt = serializers.DateTimeField()
    def validate_expiresAt(self, value):
        if not timezone.now() < value <= timezone.now() + timedelta(days=365):
            raise ValidationError('Expiry must be in the future and within one year.')
        return value


class KeyManagement(APIView):
    authentication_classes = [VerifiedSessionAuthentication]
    permission_classes = [IsAuthenticated]
    def get(self, request):
        rows = APIKey.objects.select_related('owner').order_by('-created')
        accounts = get_user_model().objects.filter(is_active=True).order_by('email')
        if not request.user.is_staff:
            rows, accounts = rows.filter(owner=request.user), accounts.filter(pk=request.user.pk)
        elif not request.user.is_superuser:
            accounts = accounts.filter(is_superuser=False)
            rows = rows.filter(owner__is_superuser=False)
        return Response({'items': [key_projection(key) for key in rows[:500]], 'availableScopes': SCOPES,
            'accounts': [{'id': str(a.pk), 'email': a.email, 'name': a.first_name or a.email} for a in accounts[:1000]]})
    @transaction.atomic
    def post(self, request):
        form = KeyInput(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        owner_id = data.get('ownerId', request.user.pk)
        if owner_id != request.user.pk and not request.user.is_staff:
            raise PermissionDenied('Keys can only be issued for your own account.')
        owner = get_object_or_404(get_user_model().objects.select_for_update(), pk=owner_id, is_active=True)
        if owner.is_superuser and not request.user.is_superuser and owner_id != request.user.pk:
            raise PermissionDenied('Only a Super Admin can issue a key for this account.')
        if APIKey.objects.filter(owner=owner, revoked_at__isnull=True, expires_at__gt=timezone.now()).count() >= 25:
            raise ValidationError('Revoke an unused key first (25 active keys per account).')
        prefix = 'echo_' + secrets.token_hex(6)
        secret = prefix + '.' + secrets.token_urlsafe(32)
        key = APIKey.objects.create(owner=owner, name=data['name'], prefix=prefix,
            digest=hashlib.sha256(secret.encode()).hexdigest(), scopes=sorted(set(data['scopes'])), expires_at=data['expiresAt'])
        Audit.objects.create(actor=request.user, action='Issued integration API key', target_kind='api_key', target_id=str(key.pk), details={'ownerId': str(owner.pk)})
        return Response({'item': key_projection(key), 'key': secret}, status=201, headers={'Cache-Control': 'no-store'})


class KeyRevoke(KeyManagement):
    @transaction.atomic
    def post(self, request, identifier):
        rows = APIKey.objects.select_for_update()
        if not request.user.is_staff: rows = rows.filter(owner=request.user)
        key = get_object_or_404(rows.select_related('owner'), pk=identifier)
        if key.owner.is_superuser and not request.user.is_superuser and key.owner_id != request.user.pk:
            raise PermissionDenied('Only a Super Admin can revoke this key.')
        if key.revoked_at is None:
            key.revoked_at = timezone.now()
            key.save(update_fields=['revoked_at'])
            Audit.objects.create(actor=request.user, action='Revoked integration API key', target_kind='api_key', target_id=str(key.pk))
        return Response(key_projection(key))
    def get(self, request, identifier):
        raise PermissionDenied('Use the key list endpoint.')


class APIKeyAuthentication(BaseAuthentication):
    def authenticate_header(self, request): return 'Bearer'
    def authenticate(self, request):
        parts = get_authorization_header(request).split()
        if len(parts) != 2 or parts[0].lower() != b'bearer':
            raise AuthenticationFailed('Use Authorization: Bearer <API key>.')
        try: secret = parts[1].decode('ascii')
        except UnicodeError: raise AuthenticationFailed('Invalid API key.') from None
        if len(secret) > 200 or '.' not in secret: raise AuthenticationFailed('Invalid API key.')
        key = APIKey.objects.select_related('owner').filter(prefix=secret.split('.', 1)[0]).first()
        if not key or not hmac.compare_digest(key.digest, hashlib.sha256(secret.encode()).hexdigest()) or key.revoked_at or key.expires_at <= timezone.now() or not key.owner.is_active:
            raise AuthenticationFailed('Invalid, expired or revoked API key.')
        APIKey.objects.filter(pk=key.pk).filter(Q(last_used_at__isnull=True) | Q(last_used_at__lt=timezone.now()-timedelta(minutes=5))).update(last_used_at=timezone.now())
        return key.owner, key


class KeyThrottle(SimpleRateThrottle):
    rate = '120/min'
    scope = 'integration'
    def get_cache_key(self, request, view):
        return f'integration:{request.auth.pk}' if isinstance(request.auth, APIKey) else None


class IntegrationTestThrottle(KeyThrottle):
    rate = '10/hour'
    def get_cache_key(self, request, view): return f'integration-tests:{request.user.pk}'


def require_scope(request, scope):
    if scope not in request.auth.scopes: raise PermissionDenied(f'This key requires the {scope} scope.')


def account_rows(kind, user):
    # Staff-owned keys have no staff bypass.
    if kind == 'senders': return Sender.objects.filter(Q(created_by=user) | Q(pk__in=user.senders.values('pk')))
    rows = MODELS[kind].objects.filter(owner=user)
    return rows.filter(deleted_at__isnull=True) if kind == 'campaigns' else rows


def resource(row, kind):
    base = {'id': str(row.pk), **provenance(row)}
    if kind == 'senders':
        return {**base, 'name': row.name, 'email': row.email, 'host': row.host, 'port': row.port, 'imap': row.imap,
                'provider': row.provider, 'status': row.status, 'error': row.error, 'limit': row.limit,
                'hourlyLimit': row.hourly_limit, 'minInterval': row.min_interval, 'signatureHtml': row.signature_html, 'signatureCss': row.signature_css, 'fromEmail': row.from_email, 'fromName': row.from_name, 'replyTo': row.reply_to}
    if kind == 'groups':
        count = row.contact_count if hasattr(row, 'contact_count') else row.contacts.count()
        return {**base, 'name': row.name, 'description': row.description, 'columns': row.columns, 'contactCount': count}
    if kind == 'templates': return {**row.content, **base}
    return {**row.config, **base, 'name': row.name, 'status': row.status,
            'senderIds': [str(s.pk) for s in row.senders.all()], 'created': row.created}


def page(request, rows, serialize):
    try:
        number, size = int(request.query_params.get('page', 1)), int(request.query_params.get('pageSize', 25))
        if number < 1 or number > 100000 or size not in [25, 50, 100]: raise ValueError
    except ValueError: raise ValidationError('Use page >= 1 and pageSize 25, 50 or 100.')
    return {'items': [serialize(row) for row in rows[(number-1)*size:number*size]], 'page': number, 'pageSize': size, 'total': rows.count()}


def idempotent(request, operation):
    token = request.headers.get('Idempotency-Key', '')
    if not 8 <= len(token) <= 128 or not token.isascii() or any(ord(c) < 33 for c in token):
        raise ValidationError('Supply a unique Idempotency-Key header (8–128 printable ASCII characters) for every write.')
    encoded = json.dumps({'method': request.method, 'path': request.path, 'body': request.data}, sort_keys=True, separators=(',', ':'), cls=DjangoJSONEncoder)
    digest = hashlib.sha256(encoded.encode()).hexdigest()
    with transaction.atomic():
        key = APIKey.objects.select_for_update().get(pk=request.auth.pk)
        if key.revoked_at or key.expires_at <= timezone.now() or not get_user_model().objects.filter(pk=key.owner_id, is_active=True).exists():
            raise AuthenticationFailed('API key is no longer active.')
        old = IntegrationIdempotency.objects.filter(key=key, token=token).first()
        if old:
            if old.digest != digest: return Response({'detail': 'Idempotency-Key was already used with a different request.'}, status=409)
            return Response(old.response, status=old.status, headers={'Idempotency-Replayed': 'true'})
        value, status = operation()
        value = json.loads(json.dumps(value, cls=DjangoJSONEncoder))
        IntegrationIdempotency.objects.create(key=key, token=token, digest=digest, response=value, status=status)
        return Response(value, status=status)


class IntegrationView(APIView):
    authentication_classes = [APIKeyAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [KeyThrottle]
    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response['Cache-Control'] = 'no-store'
        return response


def validate_resource(kind, payload, identifier, partial=False):
    forms = {'senders': SenderSerializer, 'groups': GroupSerializer, 'templates': TemplateSerializer, 'campaigns': CampaignSerializer}
    form = forms[kind](data={**payload, 'id': str(identifier)}, partial=partial)
    unknown = set(payload) - set(form.fields) - ({'recipients'} if kind == 'campaigns' else set())
    if unknown: raise ValidationError({'fields': f"Unknown fields: {', '.join(sorted(unknown))}"})
    form.is_valid(raise_exception=True)
    return form.validated_data


def save_group(user, data, key, row=None):
    row = row or Group(owner=user, created_via='api', created_by_key=key)
    row.name, row.description = data.get('name', row.name), data.get('description', row.description)
    row.columns = data.get('columns', row.columns)
    row.revision += 1
    row.save()
    contacts = {value['email']: value for value in data.get('contacts', [])}
    if row.contacts.exclude(email__in=contacts).count() + len(contacts) > 50000:
        raise ValidationError('A recipient group may contain at most 50,000 contacts.')
    Contact.objects.bulk_create([Contact(group=row, email=email, name=value.get('name', ''), company=value.get('company', ''), attributes=value.get('attributes', {})) for email, value in contacts.items()], batch_size=1000, update_conflicts=True, unique_fields=['group', 'email'], update_fields=['name', 'company', 'attributes'])
    return row


def save_mailbox(user, data, key, row=None):
    from .transport import encrypt
    new = row is None
    row = row or Sender(created_by=user, created_via='api', created_by_key=key)
    if new and any(not data.get(field) for field in ['name', 'email', 'host', 'imap', 'password']):
        raise ValidationError('name, email, host, imap and password are required for a new sender.')
    if data.get('status') == 'Ready' and (new or row.status != 'Ready'):
        raise ValidationError('Use the sender test endpoint to enable the mailbox.')
    if Sender.objects.exclude(pk=row.pk).filter(email=data.get('email', row.email)).exists():
        raise ValidationError('This mailbox cannot be registered. Ask an administrator to assign an existing mailbox.')
    changed = new or bool(data.get('password')) or any(field in data and data[field] != getattr(row, field) for field in ['host', 'port', 'imap', 'email'])
    for source, field in [('name','name'), ('email','email'), ('provider','provider'), ('host','host'), ('port','port'), ('imap','imap'), ('limit','limit'), ('hourlyLimit','hourly_limit'), ('minInterval','min_interval'), ('signatureHtml','signature_html'), ('signatureCss','signature_css')]:
        if source in data: setattr(row, field, data[source])
    if row.host.lower() not in settings.MAIL_HOST_ALLOWLIST or row.imap.lower() not in settings.MAIL_HOST_ALLOWLIST:
        raise ValidationError('SMTP and IMAP hosts must be approved in the administrator mail-host allowlist.')
    if data.get('password'): row.credential = encrypt(data['password'])
    row.status = 'Not connected' if changed else data.get('status', row.status)
    from .sender_identity import apply_sender_identity
    apply_sender_identity(row, data)
    row.save()
    row.users.add(user)
    return row


def save_public_campaign(user, data, key, row=None, recipients=None):
    from .api import save_campaign
    if 'status' in data and data['status'] != ('Draft' if row is None else row.status):
        raise ValidationError('Use campaign action endpoints to launch, pause or resume.')
    values = dict(data)
    values['id'] = str(row.pk) if row else str(uuid.uuid4())
    if row:
        values = {**row.config, 'name': row.name, 'senderIds': [str(pk) for pk in row.senders.values_list('pk', flat=True)], **values}
    else:
        values = {'timezone': 'UTC', 'windowStart': '09:00', 'windowEnd': '17:00', 'interval': 600,
                  'weekdays': True, 'start': '', 'groupIds': [], **values, 'status': 'Draft'}
    if recipients is not None:
        if row and row.enrollments.exists():
            raise ValidationError('Update the existing recipient group while paused; launched recipient snapshots are retained.')
        contacts = serializers.ListField(child=ContactSerializer(), min_length=1, max_length=50000).run_validation(recipients)
        group = save_group(user, {'name': values.get('name', 'Campaign')[:130] + ' recipients', 'contacts': contacts}, key)
        values['groupIds'] = [str(group.pk)]
    group_ids, sender_ids = values.get('groupIds', []), values.get('senderIds', [])
    if not group_ids or Group.objects.filter(owner=user, pk__in=group_ids).count() != len(set(group_ids)):
        raise PermissionDenied('Provide recipient groups owned by this account or a recipients array.')
    if not sender_ids or account_rows('senders', user).filter(pk__in=sender_ids).count() != len(set(sender_ids)):
        raise PermissionDenied('Choose mailboxes assigned to this account.')
    steps = []
    for step in values.get('steps', []):
        if step.get('templateId'):
            template = get_object_or_404(Template, pk=step['templateId'], owner=user)
            step = {**template.content, **step}
            step.pop('id', None)
            step.pop('name', None)
        steps.append(step)
    values['steps'] = steps
    save_campaign(user, values)
    saved = Campaign.objects.get(pk=values['id'], owner=user)
    if row is None:
        saved.created_via, saved.created_by_key, saved.integration_scoped = 'api', key, True
        saved.save(update_fields=['created_via', 'created_by_key', 'integration_scoped'])
    return saved


class Resources(IntegrationView):
    def get(self, request, kind, identifier=None):
        require_scope(request, kind + ':read')
        rows = account_rows(kind, request.user).select_related('created_by_key', 'created_by' if kind == 'senders' else 'owner')
        if kind == 'campaigns': rows = rows.prefetch_related('senders')
        if kind == 'groups': rows = rows.annotate(contact_count=Count('contacts'))
        if identifier: return Response(resource(get_object_or_404(rows, pk=identifier), kind))
        search = request.query_params.get('search', '').strip()[:200]
        if search: rows = rows.filter(content__name__icontains=search) if kind == 'templates' else rows.filter(name__icontains=search)
        return Response(page(request, rows.order_by('id'), lambda row: resource(row, kind)))

    def post(self, request, kind, identifier=None):
        if identifier is not None:
            raise MethodNotAllowed('POST')
        require_scope(request, kind + ':write')
        if not isinstance(request.data, dict): raise ValidationError('Send a JSON object.')
        def create():
            data = validate_resource(kind, expand_templates(request, kind), uuid.uuid4())
            if kind == 'senders': row = save_mailbox(request.user, data, request.auth)
            elif kind == 'groups': row = save_group(request.user, data, request.auth)
            elif kind == 'templates': row = Template.objects.create(owner=request.user, content={k:v for k,v in data.items() if k != 'id'}, created_via='api', created_by_key=request.auth)
            else: row = save_public_campaign(request.user, data, request.auth, recipients=request.data.get('recipients'))
            Audit.objects.create(actor=request.user, action='API created ' + kind, target_kind=kind, target_id=str(row.pk), details={'apiKeyId': str(request.auth.pk)})
            return resource(row, kind), 201
        return idempotent(request, create)

    def patch(self, request, kind, identifier=None):
        if identifier is None:
            raise MethodNotAllowed('PATCH')
        require_scope(request, kind + ':write')
        if not isinstance(request.data, dict): raise ValidationError('Send a JSON object.')
        def update():
            row = lock_campaign(request.user, identifier) if kind == 'campaigns' else get_object_or_404(account_rows(kind, request.user).select_for_update(), pk=identifier)
            data = validate_resource(kind, expand_templates(request, kind), identifier, partial=True)
            if kind == 'senders':
                if row.created_by_id != request.user.pk: raise PermissionDenied('Only the mailbox owner can change its configuration through the API.')
                row = save_mailbox(request.user, data, request.auth, row)
            elif kind == 'groups': row = save_group(request.user, data, request.auth, row)
            elif kind == 'templates':
                row.content = {**row.content, **{k:v for k,v in data.items() if k != 'id'}}
                row.save(update_fields=['content'])
            else: row = save_public_campaign(request.user, data, request.auth, row, request.data.get('recipients'))
            Audit.objects.create(actor=request.user, action='API updated ' + kind, target_kind=kind, target_id=str(row.pk), details={'apiKeyId': str(request.auth.pk)})
            return resource(row, kind), 200
        return idempotent(request, update)

    def delete(self, request, kind, identifier=None):
        if identifier is None:
            raise MethodNotAllowed('DELETE')
        require_scope(request, kind + ':write')
        def remove():
            row = lock_campaign(request.user, identifier) if kind == 'campaigns' else get_object_or_404(account_rows(kind, request.user).select_for_update(), pk=identifier)
            if kind == 'senders':
                if row.created_by_id != request.user.pk: raise PermissionDenied('Only the mailbox owner can disable this sender.')
                row.status = 'Paused'
                row.save(update_fields=['status'])
            elif kind == 'campaigns':
                if row.enrollments.filter(outbound__status='sending').exists(): raise ValidationError('A message is being submitted. Retry after it finishes.')
                row.deleted_at, row.status = timezone.now(), 'Archived'
                row.save(update_fields=['deleted_at', 'status'])
                Outbound.objects.filter(enrollment__campaign=row, status__in=['queued','preparing','prepared'], is_reply=False).update(status='cancelled', error='Campaign deleted.')
            else: row.delete()
            Audit.objects.create(actor=request.user, action='API removed ' + kind, target_kind=kind, target_id=str(identifier), details={'apiKeyId': str(request.auth.pk)})
            return {'id': str(identifier), 'removed': True}, 200
        return idempotent(request, remove)


class GroupContacts(IntegrationView):
    def get(self, request, identifier):
        require_scope(request, 'groups:read')
        group = get_object_or_404(Group, pk=identifier, owner=request.user)
        rows = group.contacts.order_by('email', 'id')
        search = request.query_params.get('search', '').strip()[:200]
        if search: rows = rows.filter(Q(email__icontains=search) | Q(name__icontains=search))
        return Response(page(request, rows, lambda row: {'id': str(row.pk), 'email': row.email, 'name': row.name, 'company': row.company, 'attributes': row.attributes}))
    def post(self, request, identifier):
        require_scope(request, 'groups:write')
        def add():
            group = get_object_or_404(Group.objects.select_for_update(), pk=identifier, owner=request.user)
            data = serializers.ListField(child=ContactSerializer(), min_length=1, max_length=50000).run_validation(request.data.get('contacts') if isinstance(request.data, dict) else None)
            save_group(request.user, {'contacts': data}, request.auth, group)
            return resource(group, 'groups'), 200
        return idempotent(request, add)


class SenderTest(IntegrationView):
    throttle_classes = [KeyThrottle, IntegrationTestThrottle]
    def post(self, request, identifier):
        require_scope(request, 'senders:test')
        def test():
            from .transport import smtp, imap
            sender = get_object_or_404(Sender.objects.select_for_update(), pk=identifier, created_by=request.user)
            outgoing = incoming = None
            try:
                outgoing = smtp(sender)
                incoming = imap(sender)
                status, _ = incoming.select('INBOX', readonly=True)
                if status != 'OK': raise ValueError('INBOX unavailable')
                sender.status, sender.error, sender.consecutive_send_failures = 'Ready', '', 0
                code = 200
            except Exception:
                sender.status, sender.error = 'Not connected', 'Connection failed. Check TLS credentials and approved server hosts.'
                code = 400
            finally:
                if outgoing:
                    try: outgoing.close()
                    except Exception: pass
                if incoming:
                    try: incoming.logout()
                    except Exception: pass
            sender.save(update_fields=['status', 'error', 'consecutive_send_failures'])
            Audit.objects.create(actor=request.user, action='API tested sender connection', target_kind='sender', target_id=str(sender.pk), outcome='success' if code == 200 else 'failure', details={'apiKeyId': str(request.auth.pk)})
            return resource(sender, 'senders'), code
        return idempotent(request, test)


class CampaignAction(IntegrationView):
    def post(self, request, identifier, action):
        require_scope(request, 'campaigns:write' if action in ['pause', 'archive', 'restore'] else 'campaigns:send')
        if not isinstance(request.data, dict): raise ValidationError('Send a JSON object.')
        if set(request.data) - {'start'}: raise ValidationError('Only start is accepted for scheduled resume.')
        def change():
            from .api import save_campaign
            campaign = lock_campaign(request.user, identifier)
            if action not in ['launch','pause','resume','archive','restore']: raise ValidationError('Unknown campaign action.')
            if action == 'launch' and campaign.status != 'Draft': raise ValidationError('Only a draft campaign can be launched.')
            if action == 'resume' and campaign.status != 'Paused': raise ValidationError('Only a paused campaign can be resumed.')
            if action == 'pause' and campaign.status not in ['Running','Scheduled','Paused']: raise ValidationError('Only an active campaign can be paused.')
            if action == 'archive' and campaign.status == 'Draft': raise ValidationError('Delete an unlaunched draft instead.')
            if action in ['launch','resume']:
                campaign.integration_scoped = True
                campaign.save(update_fields=['integration_scoped'])
                ids = list(campaign.senders.values_list('pk', flat=True))
                if account_rows('senders', request.user).filter(pk__in=ids, status='Ready').count() != len(ids):
                    raise PermissionDenied('All sending mailboxes must remain assigned and ready.')
                groups = campaign.config.get('groupIds', [])
                if Group.objects.filter(pk__in=groups, owner=request.user).count() != len(set(groups)):
                    raise PermissionDenied('Recipient group access denied.')
            if action == 'restore':
                if campaign.status != 'Archived': raise ValidationError('Only archived campaigns can be restored.')
                campaign.status = 'Paused' if campaign.enrollments.exists() else 'Draft'
                campaign.save(update_fields=['status'])
                Audit.objects.create(actor=request.user, action='API campaign restore', target_kind='campaign', target_id=str(campaign.pk), details={'apiKeyId': str(request.auth.pk)})
                return resource(campaign, 'campaigns'), 200
            if action == 'resume' and request.data.get('start'):
                from .scheduling import scheduled_start
                from .serializers import Start
                config = {**campaign.config, 'start': Start().run_validation(request.data['start'])}
                start = scheduled_start(config)
                if not start or start <= timezone.now(): raise ValidationError('Choose a future resume date.')
                campaign.config, campaign.status = config, 'Scheduled'
                campaign.save(update_fields=['config', 'status'])
                return resource(campaign, 'campaigns'), 200
            target = {'launch': 'Running', 'resume': 'Running', 'pause': 'Paused', 'archive': 'Archived'}[action]
            save_campaign(request.user, {'id': str(campaign.pk), 'status': target})
            campaign.refresh_from_db()
            Audit.objects.create(actor=request.user, action='API campaign ' + action, target_kind='campaign', target_id=str(campaign.pk), details={'apiKeyId': str(request.auth.pk)})
            return resource(campaign, 'campaigns'), 200
        return idempotent(request, change)


class CampaignStatus(IntegrationView):
    def get(self, request, identifier):
        require_scope(request, 'campaigns:read')
        campaign = get_object_or_404(Campaign, pk=identifier, owner=request.user, deleted_at__isnull=True)
        jobs = Outbound.objects.filter(enrollment__campaign=campaign, is_reply=False)
        states = dict(jobs.values('status').annotate(n=Count('id')).values_list('status','n'))
        outcomes = dict(jobs.filter(status='accepted').values('delivery').annotate(n=Count('id')).values_list('delivery','n'))
        accepted = states.get('accepted', 0)
        bounced = outcomes.get('bounce_reported', 0) + outcomes.get('bounced', 0)
        return Response({'id': str(campaign.pk), 'status': campaign.status, 'recipients': campaign.enrollments.count(),
            'sending': states, 'delivery': outcomes, 'accepted': accepted, 'bounceReported': bounced,
            'estimatedDelivered': max(0, accepted-bounced),
            'imagesLoaded': jobs.filter(first_image_load_at__isnull=False).count(),
            'readReceipts': jobs.filter(read_receipt_at__isnull=False).count(),
            'replies': campaign.enrollments.filter(incoming__isnull=False).distinct().count(),
            'steps': list(jobs.values('step', 'status', 'delivery').annotate(count=Count('pk')).order_by('step', 'status', 'delivery')), 'deliveryNote': 'Provider acceptance and estimated delivery do not prove inbox placement.', **provenance(campaign)})


class CampaignMessages(IntegrationView):
    def get(self, request, identifier):
        require_scope(request, 'campaigns:read')
        campaign = get_object_or_404(Campaign, pk=identifier, owner=request.user, deleted_at__isnull=True)
        rows = Outbound.objects.filter(enrollment__campaign=campaign).select_related('enrollment').order_by('-due_at','id')
        state = request.query_params.get('status')
        if state:
            from .models import OutboundStatus
            if state not in OutboundStatus.values: raise ValidationError('Unknown message status.')
            rows = rows.filter(status=state)
        return Response(page(request, rows, lambda row: {'id': str(row.pk), 'email': row.enrollment.email, 'step': row.step,
            'status': row.status, 'delivery': row.delivery, 'sentAt': row.sent_at, 'dueAt': row.due_at,
            'error': row.error, 'messageId': row.message_id, 'bounceEvidence': row.bounce_evidence}))


class CampaignTest(IntegrationView):
    throttle_classes = [KeyThrottle, IntegrationTestThrottle]
    def post(self, request, identifier):
        require_scope(request, 'campaigns:test')
        def create():
            from .sequence_tests import TestRequest, projection
            from .sender_identity import from_address, from_name
            campaign = get_object_or_404(Campaign, pk=identifier, owner=request.user, deleted_at__isnull=True)
            if not isinstance(request.data, dict): raise ValidationError('Send a JSON object.')
            if set(request.data) - {'emails', 'senderId', 'stepIndex'}: raise ValidationError('Unknown campaign test field.')
            sender_id = request.data.get('senderId') or campaign.senders.order_by('pk').values_list('pk', flat=True).first()
            try: sender_id = uuid.UUID(str(sender_id))
            except (ValueError, TypeError): raise ValidationError('Choose a valid senderId.')
            sender = get_object_or_404(account_rows('senders', request.user), pk=sender_id, status='Ready')
            if not campaign.senders.filter(pk=sender.pk).exists(): raise PermissionDenied('Choose one of this campaign’s sending mailboxes.')
            values = {'requestId': str(uuid.uuid4()), 'senderId': str(sender.pk), 'emails': request.data.get('emails'), 'steps': campaign.config['steps']}
            if 'stepIndex' in request.data: values['stepIndex'] = request.data['stepIndex']
            form = TestRequest(data=values)
            form.is_valid(raise_exception=True)
            data = form.validated_data
            emails = list(dict.fromkeys(email.lower() for email in data['emails']))
            from .account_suppression import blocked_emails
            if blocked_emails(emails, campaign.owner_id): raise ValidationError('A test address is suppressed.')
            index = data.get('stepIndex')
            if index is not None and (index >= len(data['steps']) or data['steps'][index].get('disabled')): raise ValidationError('Choose an active email step.')
            messages = [{'email': email, 'step': step, 'label': 'First email' if i == 0 else f'Follow-up {i}'} for email in emails for i, step in enumerate(data['steps']) if not step.get('disabled') and (index is None or i == index)]
            if not messages: raise ValidationError('No active steps to test.')
            payload = {'createdVia': 'api', 'messages': messages, 'fromEmail': from_address(sender, campaign.config.get('fromEmails', {}).get(str(sender.pk), '')), 'fromName': from_name(sender, campaign.config.get('fromNames', {}).get(str(sender.pk), ''))}
            batch = CampaignTestBatch.objects.create(owner=request.user, sender=sender, request_id=uuid.uuid4(), payload=payload)
            Audit.objects.create(actor=request.user, action='API queued campaign test', target_kind='campaign', target_id=str(campaign.pk), details={'apiKeyId': str(request.auth.pk), 'batchId': str(batch.pk)})
            return projection(batch), 202
        return idempotent(request, create)


class TestStatus(IntegrationView):
    def get(self, request, identifier):
        require_scope(request, 'campaigns:read')
        from .sequence_tests import projection
        return Response(projection(get_object_or_404(CampaignTestBatch, pk=identifier, owner=request.user)))


class IntegrationDocs(APIView):
    """Public contracts only: no account data or credentials."""
    authentication_classes = []
    permission_classes = []
    def get(self, request):
        from django.http import HttpResponse
        from django.utils.html import escape
        from pathlib import Path
        content = (Path(__file__).resolve().parent.parent / 'INTEGRATION_API.md').read_text(encoding='utf-8')
        return HttpResponse('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Echo API reference</title><style>body{max-width:1000px;margin:40px auto;padding:0 24px;font:16px/1.6 system-ui;color:#172033}pre{white-space:pre-wrap;overflow-wrap:anywhere}a{color:#1649a5}</style><h1>Echo integration API</h1><a href="../schema/">Machine-readable field contracts</a><pre>' + escape(content) + '</pre></html>')


class IntegrationDocsDownload(APIView):
    """Download the same versioned guide used by the public reference page."""
    authentication_classes = []
    permission_classes = []

    def get(self, request):
        from pathlib import Path
        from django.http import HttpResponse
        content = (Path(__file__).resolve().parent.parent / 'INTEGRATION_API.md').read_text(encoding='utf-8')
        response = HttpResponse(content, content_type='text/markdown; charset=utf-8')
        response['Content-Disposition'] = 'attachment; filename="echo-api-v1-guide.md"'
        response['X-Content-Type-Options'] = 'nosniff'
        return response


class IntegrationSchema(APIView):
    authentication_classes = []
    permission_classes = []
    def get(self, request):
        def describe(field):
            item = {'type': field.__class__.__name__, 'required': field.required, 'nullable': field.allow_null, 'readOnly': field.read_only}
            for key in ['max_length', 'min_length', 'min_value', 'max_value']:
                value = getattr(field, key, None)
                if value is not None: item[key] = value
            if hasattr(field, 'choices'): item['choices'] = list(field.choices)
            if hasattr(field, 'fields'): item['fields'] = {k: describe(v) for k,v in field.fields.items()}
            if hasattr(field, 'child'): item['items'] = describe(field.child)
            return item
        return Response({'version': 'v1', 'authentication': 'Authorization: Bearer <key>',
            'writes': 'Idempotency-Key required, 8-128 printable ASCII characters', 'scopes': SCOPES,
            'resources': {name: {k: describe(v) for k,v in form().fields.items() if k != 'id'} for name,form in [('senders', SenderSerializer), ('groups', GroupSerializer), ('templates', TemplateSerializer), ('campaigns', CampaignSerializer)]},
            'operationalRoutes': ['/dashboard/', '/inbox/', '/inbox/{id}/', '/inbox/{id}/replies/', '/queue/', '/queue/{id}/resolve/', '/bounces/', '/bounces/{id}/', '/bounces/recover-all/', '/bounces/{id}/recover/', '/bounces/{id}/review/', '/suppressions/', '/email/render/', '/audience/preview/', '/campaigns/{id}/recipients/', '/campaigns/{id}/recipients/export/', '/groups/{id}/contacts/{contactId}/'],
            'campaignRecipients': describe(serializers.ListField(child=ContactSerializer(), max_length=50000)),
            'campaignTest': {'emails': '1-5 email addresses', 'senderId': 'optional campaign sender UUID', 'stepIndex': 'optional zero-based active step index'},
            'note': 'Server assigns resource IDs, ownership and provenance. Sender status/users cannot be set. See docs for action and lifecycle semantics.'})


def expand_templates(request, kind):
    data = dict(request.data)
    if kind != 'campaigns' or not isinstance(data.get('steps'), list): return data
    steps = []
    for step in data['steps']:
        if isinstance(step, dict) and step.get('templateId'):
            identifier = serializers.UUIDField().run_validation(step['templateId'])
            template = get_object_or_404(Template, pk=identifier, owner=request.user)
            step = {**{k:v for k,v in template.content.items() if k not in ['id', 'name']}, **step}
        steps.append(step)
    data['steps'] = steps
    return data


def lock_campaign(user, identifier):
    # Match worker lock order: sender, campaign, then outbound/enrollment rows.
    candidate = get_object_or_404(Campaign, pk=identifier, owner=user, deleted_at__isnull=True)
    list(Sender.objects.select_for_update().filter(campaign=candidate).order_by('pk'))
    return get_object_or_404(Campaign.objects.select_for_update(), pk=identifier, owner=user, deleted_at__isnull=True)
