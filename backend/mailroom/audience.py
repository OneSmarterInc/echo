"""Audience eligibility shared by review and launch, without history disclosure."""
from datetime import timedelta
from django.db.models import BooleanField, Case, Exists, IntegerField, OuterRef, Value, When
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError
from .models import Contact, Group, Outbound, Suppression


def audience_rows(config, user, now=None):
    identifiers = config.get('groupIds', [])
    if not isinstance(identifiers, list) or len(identifiers) > 1000:
        raise ValidationError('Choose recipient groups.')
    groups = Group.objects.filter(pk__in=identifiers)
    if not user.is_staff:
        groups = groups.filter(owner=user)
    if groups.count() != len(set(identifiers)):
        raise PermissionDenied('Recipient group access denied.')
    priority = Case(*[When(group_id=value, then=Value(index)) for index, value in enumerate(identifiers)],
                    default=Value(0), output_field=IntegerField())
    recent = Outbound.objects.filter(sent_at__gte=(now or timezone.now()) - timedelta(days=30)).values('enrollment__email')
    return Contact.objects.filter(group__in=groups).annotate(
        blocked=Exists(Suppression.objects.filter(email=OuterRef('email'))),
        recent=Case(When(email__in=recent, then=Value(True)), default=Value(False), output_field=BooleanField()),
    ).order_by(priority, 'email', 'id')


def eligible_contacts(config, user, now=None):
    seen = set()
    for contact in audience_rows(config, user, now).iterator(chunk_size=1000):
        if contact.email in seen:
            continue
        seen.add(contact.email)
        if not contact.blocked and not (config.get('excludeRecent', True) and contact.recent):
            yield contact


def audience_summary(config, user, now=None):
    seen = set()
    result = {'count': 0, 'duplicates': 0, 'suppressed': 0, 'recent': 0, 'contacts': []}
    for contact in audience_rows(config, user, now).iterator(chunk_size=1000):
        if contact.email in seen:
            result['duplicates'] += 1
            continue
        seen.add(contact.email)
        if contact.blocked:
            result['suppressed'] += 1
        elif config.get('excludeRecent', True) and contact.recent:
            result['recent'] += 1
        else:
            result['count'] += 1
            if len(result['contacts']) < 5:
                result['contacts'].append({'id': str(contact.id), 'email': contact.email,
                                           'name': contact.name, 'company': contact.company})
    result['excluded'] = result['suppressed'] + result['recent']
    return result
