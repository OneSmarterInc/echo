import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from django.db import transaction
from django.db.models import Case, When, Value, IntegerField
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from .models import Campaign, Contact, Enrollment, Outbound, Suppression
from .transport import render_html


def validate_config(data):
    try:
        if not isinstance(data, dict) or not isinstance(data.get('steps'), list):
            raise ValueError()
        for key in ['timezone', 'windowStart', 'windowEnd']:
            if not isinstance(data.get(key), str):
                raise ValueError()
        for key in ['weekdays', 'excludeRecent']:
            if key in data and not isinstance(data[key], bool):
                raise ValueError()
        ZoneInfo(data['timezone'])
        start = datetime.strptime(data['windowStart'], '%H:%M').time()
        end = datetime.strptime(data['windowEnd'], '%H:%M').time()
        if start >= end or not 30 <= int(data['interval']) <= 86400:
            raise ValueError()
        steps = data['steps']
        if not 1 <= len(steps) <= 20:
            raise ValueError()
        for step in steps:
            if not isinstance(step, dict) or any(not isinstance(step.get(k, ''), str) for k in ['subject', 'body', 'html', 'css']):
                raise ValueError()
            if not step['subject'].strip() or not step['body'].strip() or '\n' in step['subject'] or '\r' in step['subject']:
                raise ValueError()
            if len(step['subject']) > 998 or len(step['body']) > 100000 or len(step.get('html', '')) > 200000 or len(step.get('css', '')) > 50000:
                raise ValueError()
            if not 0 <= int(step.get('delay', 0)) <= 90:
                raise ValueError()
        if data.get('start'):
            datetime.fromisoformat(data['start'])
    except (ValueError, KeyError, TypeError, ZoneInfoNotFoundError):
        raise ValidationError('Check sequence, time zone, sending window, and spacing (minimum 30 seconds).')


def start_time(config):
    if not config.get('start'):
        return timezone.now()
    value = datetime.fromisoformat(config['start'])
    if value.tzinfo is None:
        value = value.replace(tzinfo=ZoneInfo(config['timezone']))
    return max(value, timezone.now())


def allowed_time(config, now):
    local = now.astimezone(ZoneInfo(config['timezone']))
    return (not config.get('weekdays', True) or local.weekday() < 5) and config['windowStart'] <= local.strftime('%H:%M') < config['windowEnd']


def make_outbound(enrollment, index, due):
    step = enrollment.campaign.config['steps'][index]
    first = enrollment.name.split(' ')[0] or 'there'
    body = step['body'].replace('{{first_name}}', first)
    subject = step['subject'].replace('{{first_name}}', first)
    return Outbound.objects.get_or_create(enrollment=enrollment, step=index, defaults={
        'message_id': f'<{uuid.uuid4()}@{enrollment.sender.email.split("@")[1]}>',
        'due_at': due, 'subject': subject, 'body': body,
        'html': render_html(step.get('html', ''), step.get('css', ''), first, step) if step.get('format') == 'html' else '',
    })[0]


@transaction.atomic
def launch(campaign: Campaign, user):
    config = campaign.config
    validate_config(config)
    senders = list(campaign.senders.filter(status='Ready'))
    if not senders or len(senders) != campaign.senders.count():
        raise ValidationError('All selected senders must pass SMTP and IMAP connection tests.')
    groups = Contact.objects.filter(group_id__in=config.get('groupIds', []))
    if not user.is_staff:
        groups = groups.filter(group__owner=user)
    priority = Case(*[When(group_id=identifier, then=Value(index))
                      for index, identifier in enumerate(config.get('groupIds', []))],
                    default=Value(0), output_field=IntegerField())
    groups = groups.order_by(priority, 'email', 'id')
    suppressed = set(Suppression.objects.values_list('email', flat=True))
    recent = set()
    if config.get('excludeRecent', True):
        recent = set(Outbound.objects.filter(sent_at__gte=timezone.now()-timedelta(days=30)).values_list('enrollment__email', flat=True))
    seen = set()
    for contact in groups.iterator():
        if contact.email in seen or contact.email in suppressed or contact.email in recent:
            continue
        seen.add(contact.email)
        enrollment = Enrollment.objects.create(campaign=campaign, sender=senders[(len(seen)-1) % len(senders)],
                                               email=contact.email, name=contact.name, company=contact.company)
        make_outbound(enrollment, 0, start_time(config))
    if not seen:
        raise ValidationError('No eligible recipients remain after exclusions.')
