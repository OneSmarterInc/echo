from .account_suppression import is_suppressed
import ipaddress
from django.conf import settings
import uuid
import hashlib
import time
from django.contrib.auth import authenticate, logout, get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, Q, Prefetch
from django.http import HttpResponse
from django.middleware.csrf import get_token
from django.utils import timezone
from django.views.decorators.csrf import csrf_protect
from django.utils.decorators import method_decorator
from rest_framework.decorators import api_view, permission_classes, authentication_classes
from rest_framework.exceptions import APIException, ValidationError, PermissionDenied
from redis.exceptions import RedisError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView
from .models import AccountSuppression, Sender, Group, Contact, Template, Campaign, Enrollment, Outbound, Suppression, Draft, Audit
from .services import launch, validate_config
from .transport import encrypt, smtp, imap
from .serializers import MutationSerializer, ReplySerializer
from .concurrency import revisions, check_preconditions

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


def snapshot(user, selection=None):
    """Bounded state by default; selected records only for internal edit tokens."""
    if selection is None:
        from types import SimpleNamespace
        from .read_api import compact_state
        return compact_state(SimpleNamespace(user=user, headers={}))

    def selected(query, field, key='id'):
        return query.filter(**{key + '__in': selection.get(field, [])})

    from .integration_api import provenance
    from datetime import timedelta
    from .models import SendReservation, AlertPreference
    senders = list(selected(sender_scope(user).select_related('created_by', 'created_by_key'), 'senders'))
    accounts = list(selected(User.objects.all() if user.is_staff else User.objects.filter(pk=user.pk), 'accounts').prefetch_related(Prefetch('senders', queryset=Sender.objects.only('id'))))
    alert_preferences = dict(AlertPreference.objects.filter(user__in=accounts).values_list('user_id', 'receive_alerts'))
    usage = dict(SendReservation.objects.filter(sender__in=senders, reserved_at__gt=timezone.now()-timedelta(hours=24)).values('sender_id').annotate(n=Count('id')).values_list('sender_id', 'n'))
    suppressed = selected(Suppression.objects.all(), 'suppression', 'email')
    if not user.is_staff:
        suppressed = suppressed.filter(Q(email__in=Contact.objects.filter(group__owner=user).values('email')) | Q(email__in=Enrollment.objects.filter(campaign__owner=user).values('email')) | Q(email__in=AccountSuppression.objects.filter(owner=user).values('email')))
    global_blocks = list(suppressed)
    manual_blocks = AccountSuppression.objects.filter(owner=user, email__in=selection.get('suppression', [])).exclude(email__in=Suppression.objects.values('email'))
    suppression_rows = [{'email': row.email, 'reason': row.reason if user.is_staff else 'Do not send', 'scope': 'global'} for row in global_blocks]
    suppression_rows += [{'email': row.email, 'reason': row.reason, 'scope': 'account'} for row in manual_blocks]
    result = {
        'version': 1, 'currentAccountId': str(user.pk),
        'senders': [{'id': str(s.pk), 'name': s.name, 'email': s.email, 'provider': s.provider,
                     'host': s.host, 'port': s.port, 'imap': s.imap, 'limit': s.limit,
                     'hourlyLimit': s.hourly_limit, 'minInterval': s.min_interval, 'status': s.status,
                     'sent': usage.get(s.pk, 0), 'signatureHtml': s.signature_html, 'signatureCss': s.signature_css, 'fromEmail': s.from_email, 'fromName': s.from_name, 'replyTo': s.reply_to,
                     'lastSync': s.last_sync.isoformat() if s.last_sync else None, 'error': s.error, **provenance(s)} for s in senders],
        'groups': [{'id': str(g.pk), 'name': g.name, 'description': g.description, 'revision': g.revision, 'columns': g.columns, 'contacts': []}
                   for g in selected(owned(Group.objects.all(), user), 'groups')],
        'templates': [{**t.content, 'id': str(t.pk), **provenance(t)} for t in selected(owned(Template.objects.select_related('owner', 'created_by_key'), user), 'templates')],
        'campaigns': [{**c.config, 'id': str(c.pk), 'name': c.name, 'status': c.status,
                       'senderIds': [str(sender.pk) for sender in c.senders.all()]}
                      for c in selected(owned(Campaign.objects.filter(deleted_at__isnull=True), user), 'campaigns').prefetch_related('senders')],
        'accounts': [{'id': str(a.pk), 'name': a.first_name or a.username, 'email': a.email,
                      'role': 'Super Admin' if a.is_superuser else 'Admin' if a.is_staff else 'User', 'active': a.is_active, 'receiveAlerts': alert_preferences.get(a.pk, False),
                      'senderIds': [str(sender.pk) for sender in a.senders.all()]} for a in accounts],
        'suppression': suppression_rows,
        'draft': Draft.objects.filter(owner=user).values_list('content', flat=True).first() if selection.get('_includeDraft', True) else None,
        'activity': [f'{row.created.isoformat()} Ãƒâ€šÃ‚Â· {row.action}' for row in Audit.objects.filter(Q(actor=user) | Q(actor__isnull=True)).order_by('-created')[:100]] if selection.get('_includeActivity', True) else [],
        'queue': [], 'conversations': [], 'hourly': [],
    }
    secrets = {f'senders:{row.pk}': row.credential for row in senders}
    secrets.update({f'accounts:{row.pk}': row.password for row in accounts})
    result['revisions'] = revisions(result, secrets)
    return result


@api_view(['GET'])
@permission_classes([AllowAny])
def session(request):
    return Response({'csrfToken': get_token(request), 'authenticated': request.user.is_authenticated})


class LoginUnavailable(APIException):
    status_code = 503
    default_detail = 'Sign-in is temporarily unavailable. Please retry shortly.'
    default_code = 'login_unavailable'


class LoginThrottle(SimpleRateThrottle):
    scope = 'login'

    def allow_request(self, request, view):
        # Atomic counters in the shared Redis cache; authenticated callers also count.
        # Forwarded addresses are considered only behind explicitly trusted proxies.
        identity = self.identity(request)
        now = time.time()
        bucket = int(now // self.duration)
        key = f'login:{type(self).__name__}:{hashlib.sha256(identity.encode()).hexdigest()}:{bucket}'
        self.bucket_key = key
        self.retry_after = self.duration - now % self.duration
        try:
            if cache.add(key, 1, timeout=self.duration + 1):
                return True
            return cache.incr(key) <= self.num_requests
        except (RedisError, OSError):
            # Fail closed without exposing cache hosts or credentials.
            raise LoginUnavailable() from None

    def identity(self, request):
        peer = request.META.get('REMOTE_ADDR', 'unknown')
        try:
            address = ipaddress.ip_address(peer)
            if any(address in ipaddress.ip_network(network) for network in settings.TRUSTED_PROXIES):
                forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '').split(',')[-1].strip()
                if '%' in forwarded:
                    return str(address)
                return str(ipaddress.ip_address(forwarded))
            return str(address)
        except ValueError:
            return peer

    def wait(self):
        return self.retry_after


class LoginAccountThrottle(LoginThrottle):
    def allow_request(self, request, view):
        allowed = super().allow_request(request, view)
        request.login_account_bucket = self.bucket_key
        return allowed

    def identity(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        return str(data.get('email', '')).strip().lower()


@method_decorator(csrf_protect, name='dispatch')
class Login(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [LoginThrottle, LoginAccountThrottle]

    def post(self, request):
        if not isinstance(request.data, dict) or not isinstance(request.data.get('password'), str):
            raise ValidationError('Email and password are required.')
        email = str(request.data.get('email', '')).strip().lower()
        user = authenticate(request, username=email, password=request.data.get('password', ''))
        if not user:
            return Response({'detail': 'Email or password is incorrect.'}, status=400)
        try:
            cache.delete(request.login_account_bucket)
        except (RedisError, OSError):
            raise LoginUnavailable() from None
        from .mfa import begin
        return begin(request, user)


@api_view(['POST'])
def sign_out(request):
    logout(request)
    return Response({'ok': True})


@api_view(['GET'])
def state(request):
    return Response(response_snapshot(request))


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
    return Response(response_snapshot(request))


def save_sender(user, data):
    require_admin(user)
    identifier = check_id(data.get('id'))
    old = Sender.objects.select_for_update().filter(id=identifier).first()
    if not old and not data.get('password'):
        raise ValidationError('A mailbox password is required for a new sender.')
    if data.get('status') == 'Ready' and (not old or old.status != 'Ready'):
        raise ValidationError('Use Test connection to enable a sender.')
    sender = old or Sender(id=identifier, created_by=user)
    email = check_email(data.get('email', sender.email))
    if Sender.objects.exclude(id=identifier).filter(email=email).exists():
        raise ValidationError('This sender already exists.')
    changed = any(str(getattr(sender, key)) != str(data.get(key, getattr(sender, key))) for key in ['email', 'host', 'port', 'imap']) or bool(data.get('password'))
    for key in ['name', 'provider', 'host', 'imap']:
        if old and key not in data:
            continue
        value = str(data.get(key, getattr(sender, key))).strip()
        if not value or len(value) > (253 if key in ['host', 'imap'] else 150):
            raise ValidationError('Enter valid sender names and server addresses.')
        setattr(sender, key, value)
    sender.email = email
    sender.port = int(data.get('port', sender.port))
    sender.limit = int(data.get('limit', sender.limit))
    sender.hourly_limit = int(data.get('hourlyLimit', sender.hourly_limit))
    sender.min_interval = int(data.get('minInterval', sender.min_interval))
    if sender.port not in [465, 587] or not 1 <= sender.limit <= 10000:
        raise ValidationError('Invalid mail port or sending limit.')
    if data.get('password'):
        sender.credential = encrypt(data['password'])
    sender.status = 'Not connected' if changed else data.get('status', sender.status)
    if sender.status not in ['Ready', 'Paused', 'Not connected']:
        raise ValidationError('Invalid sender status.')
    sender.signature_html = str(data.get('signatureHtml', sender.signature_html))[:50000]
    sender.signature_css = str(data.get('signatureCss', sender.signature_css))[:20000]
    from .sender_identity import apply_sender_identity
    apply_sender_identity(sender, data)
    sender.save()


def save_campaign(user, data):
    identifier = check_id(data.get('id'))
    campaign = Campaign.objects.select_for_update().filter(id=identifier).first()
    if campaign and not user.is_staff and campaign.owner_id != user.id:
        raise PermissionDenied()
    previous = campaign.status if campaign else 'Draft'
    status = data.get('status', previous)
    if status not in ['Draft', 'Running', 'Scheduled', 'Paused', 'Archived', 'Completed']:
        raise ValidationError('Invalid campaign state.')
    if status == 'Completed' and previous != 'Completed':
        raise ValidationError('Campaign completion is determined by the sending worker.')
    from .campaign_states import validate_transition
    if campaign and campaign.deleted_at:
        raise ValidationError('This campaign was deleted.')
    launched = bool(campaign and campaign.enrollments.exists())
    validate_transition(previous, status, launched)
    if launched:
        editable = ['groupIds', 'steps', 'excludeRecent', 'start', 'timezone', 'windowStart', 'windowEnd', 'weekdays', 'interval', 'sendingDays', 'randomizeInterval', 'intervalMax', 'requestReadReceipt', 'imageTracking', 'timeBlocks', 'stepDailyLimit', 'stepHourlyLimit', 'autoSpacing', 'fromEmails', 'fromNames']
        proposed = {**campaign.config, **{key: data[key] for key in editable if key in data}}
        proposed = validate_config(proposed)
        original = validate_config(campaign.config)
        from .sender_identity import validate_from_addresses
        validate_from_addresses(proposed, campaign.senders.all())
        name = str(data.get('name', campaign.name)).strip()
        if not name or len(name) > 150:
            raise ValidationError('Campaign name is required, up to 150 characters.')
        if 'senderIds' in data and set(data['senderIds']) != set(str(pk) for pk in campaign.senders.values_list('pk', flat=True)):
            raise ValidationError('Keep the original sending mailboxes after launch.')
        if not proposed.get('groupIds'):
            raise ValidationError('Choose at least one recipient group.')
        from .audience import audience_rows
        audience_rows(proposed, user)  # Validate group ownership before any writes.
        if proposed != original or name != campaign.name or (previous == 'Paused' and status == 'Paused' and any(key in data for key in ['steps', 'groupIds'])):
            if status != 'Paused':
                raise ValidationError('Save campaign edits while paused, then resume separately.')
            from .campaign_editing import revise_campaign
            revise_campaign(campaign, proposed, name, user=user)
        if status in ['Running', 'Scheduled'] and campaign.senders.count() != sender_scope(user).filter(campaign=campaign, status='Ready').count():
            raise PermissionDenied('Restore access to all selected sending mailboxes before resuming.')
        if status == 'Draft' or previous == 'Archived' and status != 'Archived':
            raise ValidationError('Launched campaigns cannot become drafts. Duplicate the campaign instead.')
        campaign.status = status
        campaign.save(update_fields=['status'])
        return
    if campaign:
        data = {**campaign.config, 'name': campaign.name, 'senderIds': [str(pk) for pk in campaign.senders.values_list('pk', flat=True)], **data}
    ids = [check_id(x) for x in data.get('senderIds', [])]
    selected = sender_scope(user).filter(id__in=ids)
    if selected.count() != len(set(ids)):
        raise PermissionDenied('Sender access denied.')
    group_ids = [check_id(x) for x in data.get('groupIds', [])]
    if owned(Group.objects.all(), user).filter(id__in=group_ids).count() != len(set(group_ids)):
        raise PermissionDenied('Recipient group access denied.')
    config = {k: data.get(k) for k in ['groupIds', 'steps', 'excludeRecent', 'start', 'timezone', 'windowStart', 'windowEnd', 'weekdays', 'interval']}
    config.update({key: data[key] for key in ['sendingDays', 'randomizeInterval', 'intervalMax', 'requestReadReceipt', 'imageTracking', 'timeBlocks', 'stepDailyLimit', 'stepHourlyLimit', 'autoSpacing', 'fromEmails', 'fromNames'] if key in data})
    config = validate_config(config)
    from .sender_identity import validate_from_addresses
    validate_from_addresses(config, selected)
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
    serializer = MutationSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    patch = serializer.validated_data['patch']
    try:
        with transaction.atomic():
            # Serializes account administration and changes by this user.
            locks = Q(id=request.user.id) | (Q(is_staff=True) if patch.get('accounts') else Q(pk__in=[]))
            locks |= Q(id__in=[int(row['id']) for row in patch.get('accounts', []) if str(row.get('id', '')).isdigit()])
            list(User.objects.select_for_update().filter(locks).order_by('id'))
            from .models import MutationReceipt
            from .concurrency import token
            request_id = serializer.validated_data.get('requestId')
            digest = token(serializer.validated_data)
            if request_id:
                receipt = MutationReceipt.objects.filter(owner=request.user, request_id=request_id).first()
                if receipt:
                    if receipt.digest != digest:
                        raise ValidationError('This save identifier was already used for different changes.')
                    return Response(response_snapshot(request))
            # Lock only touched records, in stable order, before checking their
            # revisions. Cross-owner admin edits must not race an owner's save.
            for field, model in [('senders', Sender), ('groups', Group), ('templates', Template), ('campaigns', Campaign), ('conversations', Enrollment)]:
                identifiers = [row['id'] for row in patch.get(field, [])]
                if identifiers:
                    list(model.objects.select_for_update().filter(pk__in=identifiers).order_by('pk').values_list('pk', flat=True))
            if 'ifMatch' in request.data:
                check_preconditions(patch, serializer.validated_data['ifMatch'], revision_snapshot(request.user, patch))
            for data in patch.get('senders', []):
                save_sender(request.user, data)
            for data in patch.get('groups', []):
                identifier = check_id(data['id'])
                group = Group.objects.select_for_update().filter(id=identifier).first()
                if group and not request.user.is_staff and group.owner_id != request.user.id:
                    raise PermissionDenied()
                if not str(data.get('name', '')).strip() or len(data['name']) > 150:
                    raise ValidationError('Group name is required, up to 150 characters.')
                group = group or Group(id=identifier, owner=request.user)
                group.name = data['name']
                group.description = str(data.get('description', group.description))[:300]
                if 'columns' in data:
                    group.columns = list(dict.fromkeys(data['columns']))
                group.revision += 1
                group.save()
                if len(data.get('contacts', [])) > 50000:
                    raise ValidationError('Import at most 50,000 contacts at a time.')
                contacts = {check_email(c['email']): c for c in data.get('contacts', [])}
                existing = {row['email']: row for row in group.contacts.values('email', 'name', 'company', 'attributes')}
                if len(existing.keys() | contacts.keys()) > 50000:
                    raise ValidationError('A group can contain at most 50,000 contacts.')
                Contact.objects.bulk_create([
                    Contact(group=group, email=email, attributes=c.get('attributes', existing.get(email, {}).get('attributes', {})), name=c.get('name', existing.get(email, {}).get('name', '')), company=c.get('company', existing.get(email, {}).get('company', '')))
                    for email, c in contacts.items()
                ], batch_size=1000, update_conflicts=True, unique_fields=['group', 'email'], update_fields=['name', 'company', 'attributes'])
            for data in patch.get('templates', []):
                identifier = check_id(data['id'])
                template = Template.objects.filter(id=identifier).first()
                if template and not request.user.is_staff and template.owner_id != request.user.id:
                    raise PermissionDenied()
                if not all(str(data.get(k, '')).strip() for k in ['name', 'subject', 'body']):
                    raise ValidationError('Template name, subject, and plain-text message are required.')
                template = template or Template(id=identifier, owner=request.user)
                template.content = {**template.content, **{k: data[k] for k in ['name', 'subject', 'body', 'format', 'html', 'css', 'accent', 'background', 'radius'] if k in data}}
                template.save()
            for data in patch.get('campaigns', []):
                save_campaign(request.user, data)
            for data in patch.get('suppression', []):
                require_admin(request.user)
                Suppression.objects.get_or_create(email=check_email(data['email']), defaults={'reason': str(data.get('reason', 'Manual block'))[:100]})
            for data in patch.get('accounts', []):
                require_admin(request.user)
                account = User.objects.filter(pk=data.get('id')).first() if str(data.get('id', '')).isdigit() else None
                if not request.user.is_superuser and (
                    (account and (account.is_staff or account.is_superuser))
                    or data.get('role') in ['Admin', 'Super Admin']
                ):
                    raise PermissionDenied('Only a Super Admin can manage Admin or Super Admin accounts.')
                if account and account.is_superuser and account.is_active and (
                    data.get('role', 'Super Admin') != 'Super Admin' or not data.get('active', True)
                ) and User.objects.filter(is_superuser=True, is_active=True).count() <= 1:
                    raise ValidationError('Keep at least one active Super Admin.')
                before = {'admin': account.is_staff, 'active': account.is_active} if account else None
                email = check_email(data['email'])
                if User.objects.exclude(pk=account.pk if account else None).filter(username=email).exists():
                    raise ValidationError('This login email already exists.')
                if not account and 'role' not in data:
                    raise ValidationError({'role': 'Choose a role for a new account.'})
                admin = data['role'] in ['Admin', 'Super Admin'] if 'role' in data else account.is_staff
                active = data.get('active', account.is_active if account else True)
                if account and account.is_staff and account.is_active and (not admin or not active) and User.objects.filter(is_staff=True, is_active=True).count() <= 1:
                    raise ValidationError('Keep at least one active administrator.')
                if account and account.id == request.user.id and not active:
                    raise ValidationError('You cannot deactivate your own account.')
                if not account and not data.get('password'):
                    raise ValidationError('A password is required for a new account.')
                account = account or User()
                account.username = account.email = email
                account.first_name = str(data.get('name', account.first_name))[:150]
                account.is_staff, account.is_active = admin, active
                if 'role' in data:
                    account.is_superuser = data['role'] == 'Super Admin'
                if data.get('password'):
                    try:
                        validate_password(data['password'], account)
                    except DjangoValidationError as exc:
                        raise ValidationError({'password': exc.messages})
                    account.set_password(data['password'])
                account.save()
                if 'receiveAlerts' in data:
                    from .models import AlertPreference
                    AlertPreference.objects.update_or_create(user=account, defaults={'receive_alerts': data['receiveAlerts']})
                if 'senderIds' in data:
                    assigned_ids = [check_id(x) for x in data['senderIds']]
                    assigned = Sender.objects.filter(id__in=assigned_ids)
                    if assigned.count() != len(set(assigned_ids)):
                        raise ValidationError('Unknown sender assignment.')
                    account.senders.set(assigned)
                Audit.objects.create(actor=request.user, action='Updated account access', target_kind='account', target_id=str(account.pk), details={'before': before, 'after': {'admin': admin, 'active': active}, 'passwordChanged': bool(data.get('password'))})
            for data in patch.get('conversations', []):
                enrollment = Enrollment.objects.filter(id=check_id(data['id'])).select_related('campaign').first()
                if not enrollment or not request.user.is_staff and enrollment.campaign.owner_id != request.user.id:
                    raise PermissionDenied()
                if not enrollment.incoming.exists():
                    raise ValidationError('Only matched reply conversations can be updated.')
                flags = {key: data[key] for key in ['unread', 'archived'] if key in data}
                if flags:
                    enrollment.incoming.update(**flags)
                # Outgoing messages are created only through the dedicated reply endpoint.
            if 'draft' in patch:
                Draft.objects.update_or_create(owner=request.user, defaults={'content': patch['draft']})
            if set(patch) - {'draft'}:
                Audit.objects.create(actor=request.user, action='Updated '+', '.join(key for key in patch if key != 'draft'))
            if request_id:
                MutationReceipt.objects.create(owner=request.user, request_id=request_id, digest=digest)
            result = response_snapshot(request)
    except (ValueError, TypeError, KeyError, DjangoValidationError) as exc:
        raise ValidationError(str(exc) if isinstance(exc, DjangoValidationError) else 'Invalid field value.')
    return Response(result)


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
        sender.consecutive_send_failures = 0
        sender.save(update_fields=['status', 'error', 'consecutive_send_failures'])
        Audit.objects.create(actor=request.user, action='Tested mailbox connection', target_kind='sender', target_id=str(sender.pk))
    except Exception:
        sender.status, sender.error = 'Not connected', 'Connection test failed. Check credentials, TLS ports, and the server allowlist.'
        sender.save(update_fields=['status', 'error'])
        Audit.objects.create(actor=request.user, action='Tested mailbox connection', target_kind='sender', target_id=str(sender.pk), outcome='failure')
        return Response({'detail': sender.error}, status=400)
    finally:
        if outgoing:
            outgoing.close()
        if incoming:
            try:
                incoming.logout()
            except Exception:
                pass
    return Response(response_snapshot(request))


@api_view(['POST'])
def reply(request, identifier):
    serializer = ReplySerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data
    with transaction.atomic():
        enrollment = Enrollment.objects.select_for_update().select_related('campaign', 'sender').filter(id=identifier).first()
        if not enrollment or not request.user.is_staff and enrollment.campaign.owner_id != request.user.id:
            raise PermissionDenied()
        if not sender_scope(request.user).filter(id=enrollment.sender_id).exists():
            raise PermissionDenied('You no longer have access to this mailbox.')
        last = enrollment.incoming.order_by('-received_at').first()
        if not last:
            raise ValidationError('No matched incoming reply exists.')
        if enrollment.sender.status != 'Ready' or is_suppressed(enrollment.email, enrollment.campaign.owner_id):
            raise ValidationError('Sender unavailable or recipient suppressed.')
        body = data['body']
        if not body or len(body) > 100000:
            raise ValidationError('Enter a reply up to 100,000 characters.')
        identifier = check_id(data['id'])
        if not Outbound.objects.filter(id=identifier).exists():
            index = min([0]+list(enrollment.outbound.values_list('step', flat=True)))-1
            Outbound.objects.create(id=identifier, enrollment=enrollment, step=index, is_reply=True,
                                    subject=(last.subject if last.subject.lower().startswith('re:') else 'Re: '+last.subject)[:998],
                                    body=body, due_at=timezone.now(), message_id=f'<{identifier}@{enrollment.sender.email.split("@")[1]}>', in_reply_to=last.message_id)
        from .tasks import send_one
        transaction.on_commit(lambda: send_one.apply_async(args=[str(enrollment.sender_id)], expires=30), robust=True)
        Audit.objects.create(actor=request.user, action='Queued a conversation reply')
    return Response(response_snapshot(request))


@api_view(['GET', 'POST'])
@permission_classes([AllowAny])
@authentication_classes([])
def unsubscribe(request, token):
    enrollment = Enrollment.objects.select_related('sender').filter(token=token).first()
    if not enrollment:
        return HttpResponse('Link not found.', status=404)
    from .unsubscribe_page import render_page
    if request.method == 'GET':
        return HttpResponse(render_page(enrollment), headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'})
    with transaction.atomic():
        # Recipient opt-out overrides an older administrative/bounce block.
        Suppression.objects.update_or_create(email=enrollment.email, defaults={'reason': 'Unsubscribed'})
        Enrollment.objects.filter(email=enrollment.email).update(stopped=True)
        Outbound.objects.filter(enrollment__email=enrollment.email, status__in=['queued', 'preparing', 'prepared']).update(status='cancelled')
    return HttpResponse(render_page(enrollment, complete=True), headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'})


@api_view(['GET'])
@permission_classes([AllowAny])
def health(request):
    from django.db import connection
    with connection.cursor() as cursor:
        cursor.execute('SELECT 1')
    return Response({'status': 'ok'})


def response_snapshot(request):
    from .read_api import compact_state
    return compact_state(request)


def revision_snapshot(user, patch):
    selection = {field: [row.get('id', row.get('email')) for row in rows] for field, rows in patch.items() if field != 'draft'}
    selection['accounts'] = [value for value in selection.get('accounts', []) if str(value).isascii() and str(value).isdigit() and len(str(value)) < 19]
    # Conversation preconditions require only their owning campaigns, never all history.
    if selection.get('conversations'):
        selection['campaigns'] = list(Enrollment.objects.filter(pk__in=selection['conversations']).values_list('campaign_id', flat=True))
    result = snapshot(user, selection)['revisions']
    if selection.get('conversations'):
        from .concurrency import token
        items = Enrollment.objects.filter(pk__in=selection['conversations'])
        if not user.is_staff:
            items = items.filter(campaign__owner=user)
        for item in items:
            result[f'conversations:{item.id}'] = token([{'id': str(item.id), 'unread': item.incoming.filter(unread=True).exists(), 'archived': not item.incoming.filter(archived=False).exists()}, None])
    return result
