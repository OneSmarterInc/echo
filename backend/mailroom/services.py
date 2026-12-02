import uuid
import secrets
from zoneinfo import ZoneInfo
from django.db import transaction
from rest_framework.exceptions import ValidationError
from .models import Campaign, Enrollment, Outbound
from .transport import render_html
from .serializers import ConfigSerializer
from .audience import eligible_contacts


def validate_config(data):
    serializer = ConfigSerializer(data=data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def start_time(config):
    from .scheduling import launch_start
    return launch_start(config)


def allowed_time(config, now):
    local = now.astimezone(ZoneInfo(config['timezone']))
    days = range(5) if config.get('weekdays', True) else config.get('sendingDays', range(7))
    return local.weekday() in days and config['windowStart'] <= local.strftime('%H:%M') < config['windowEnd']


def sending_pause(config):
    minimum = max(30, int(config.get('interval', 90)))
    if not config.get('randomizeInterval', False):
        return minimum
    maximum = max(minimum, int(config.get('intervalMax', minimum)))
    return minimum + secrets.randbelow(maximum - minimum + 1)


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
    from .models import CampaignPreparation
    count = 0
    due = start_time(config)
    step = config['steps'][0]
    needs_render = step.get('format') == 'html'
    enrollments, jobs = [], []
    def flush_batch():
        Enrollment.objects.bulk_create(enrollments, batch_size=500)
        Outbound.objects.bulk_create(jobs, batch_size=500)
        enrollments.clear()
        jobs.clear()
    for count, contact in enumerate(eligible_contacts(config, user), start=1):
        sender = senders[(count-1) % len(senders)]
        enrollment = Enrollment(campaign=campaign, sender=sender, email=contact.email, name=contact.name, company=contact.company)
        first = contact.name.split(' ')[0] or 'there'
        enrollments.append(enrollment)
        jobs.append(Outbound(enrollment=enrollment, step=0, message_id=f'<{uuid.uuid4()}@{sender.email.split("@")[1]}>',
                             due_at=due, subject=step['subject'].replace('{{first_name}}', first),
                             body=step['body'].replace('{{first_name}}', first), status='preparing' if needs_render else 'queued'))
        if len(enrollments) == 500:
            flush_batch()
    if enrollments:
        flush_batch()
    if not count:
        raise ValidationError('No eligible recipients remain after exclusions.')
    if needs_render:
        CampaignPreparation.objects.create(campaign=campaign)
