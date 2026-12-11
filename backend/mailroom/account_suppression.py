"""Global safety suppressions plus account-owned manual recipient blocks."""
from django.db.models import Exists, OuterRef
from .models import AccountSuppression, Suppression


def is_suppressed(email, owner_id):
    email = str(email).strip().lower()
    return (Suppression.objects.filter(email__iexact=email).exists()
            or AccountSuppression.objects.filter(owner_id=owner_id, email__iexact=email).exists())


def blocked_emails(emails, owner_id):
    emails = {str(email).strip().lower() for email in emails}
    return set(Suppression.objects.filter(email__in=emails).values_list('email', flat=True)) | set(
        AccountSuppression.objects.filter(owner_id=owner_id, email__in=emails).values_list('email', flat=True))


def blocked_expression(owner_id):
    return (Exists(Suppression.objects.filter(email=OuterRef('email')))
            | Exists(AccountSuppression.objects.filter(owner_id=owner_id, email=OuterRef('email'))))


def portal_rows(user, global_rows, config=None):
    """SQL-paginated effective list: global blocks take precedence for an address."""
    from django.db.models import Q, Value, CharField
    config = config or {}
    manual = AccountSuppression.objects.filter(owner=user).exclude(email__in=Suppression.objects.values('email'))
    search = config.get('search', '')
    if search:
        manual = manual.filter(Q(email__icontains=search) | Q(reason__icontains=search))
    fields = ['email', 'reason', 'scope']
    global_rows = global_rows.order_by().annotate(scope=Value('global', output_field=CharField())).values(*fields)
    manual = manual.order_by().annotate(scope=Value('account', output_field=CharField())).values(*fields)
    sort = config.get('sort', '') or '0'
    field = 'reason' if sort.removeprefix('-') == '1' else 'email'
    return global_rows.union(manual).order_by(('-' if sort.startswith('-') else '') + field, 'email')
