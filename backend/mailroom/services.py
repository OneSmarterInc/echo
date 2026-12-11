from .personalization import values_for, personalize
import uuid
import secrets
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
    from .scheduling import in_window
    from .scheduling import scheduled_start
    start = scheduled_start(config)
    return (not start or start <= now) and in_window(config, now)


def sending_pause(config):
    minimum = max(30, int(config.get('interval', 90)))
    if not config.get('randomizeInterval', False):
        return minimum
    maximum = max(minimum, int(config.get('intervalMax', minimum)))
    return minimum + secrets.randbelow(maximum - minimum + 1)


def make_outbound(enrollment, index, due, occurrence=1):
    step = enrollment.campaign.config['steps'][index]
    first = values_for(enrollment)
    body = personalize(step['body'], first)
    subject = personalize(step['subject'], first)
    return Outbound.objects.get_or_create(enrollment=enrollment, step=index, occurrence=occurrence, defaults={
        'message_id': f'<{uuid.uuid4()}@{enrollment.sender.email.split("@")[1]}>',
        'due_at': due, 'subject': subject, 'body': body,
        'html': render_html(step.get('html', ''), step.get('css', ''), first, step) if step.get('format') == 'html' else '',
    })[0]


def next_slot(enrollment, jobs):
    """Use the immutable submission ledger, never a mutable UI counter."""
    if enrollment.stopped or any(j.status in ['sending', 'uncertain'] for j in jobs):
        return None
    by_slot = {(j.step, j.occurrence): j for j in jobs if not j.is_reply}
    sent = [j.sent_at for j in jobs if not j.is_reply and j.status == 'accepted' and j.sent_at]
    anchor = max(sent) if sent else None
    from django.utils import timezone
    from .scheduling import followup_due
    for index, step in enumerate(enrollment.campaign.config['steps']):
        if step.get('disabled'):
            continue
        for occurrence in range(1, step.get('sendCount', 1) + 1):
            existing = by_slot.get((index, occurrence))
            if existing and existing.status == 'accepted':
                continue
            if existing and not (existing.status == 'cancelled' and existing.error == 'Removed by campaign edit.'):
                return None
            days = step.get('repeatDelay', 1) if occurrence > 1 else step.get('delay', 0)
            due = followup_due(enrollment.campaign.config, anchor, days) if anchor else start_time(enrollment.campaign.config)
            return index, occurrence, max(timezone.now(), due, start_time(enrollment.campaign.config)), existing
    return None


def schedule_next(enrollment):
    jobs = list(enrollment.outbound.all())
    slot = next_slot(enrollment, jobs)
    if slot:
        index, occurrence, due, existing = slot
        if existing:
            step = enrollment.campaign.config['steps'][index]
            first = values_for(enrollment)
            existing.subject = personalize(step['subject'], first)
            existing.body = personalize(step['body'], first)
            existing.html = render_html(step.get('html', ''), step.get('css', ''), first, step) if step.get('format') == 'html' else ''
            existing.status, existing.error, existing.due_at = 'queued', '', due
            existing.save(update_fields=['status', 'error', 'due_at', 'subject', 'body', 'html'])
            return existing
        return make_outbound(enrollment, index, due, occurrence)


@transaction.atomic
def launch(campaign: Campaign, user):
    config = campaign.config
    validate_config(config)
    from .sender_identity import validate_from_addresses
    validate_from_addresses(config, campaign.senders.all())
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
    for count, contact in enumerate(eligible_contacts(config, user, suppression_owner_id=campaign.owner_id), start=1):
        sender = senders[(count-1) % len(senders)]
        from .sender_identity import from_address, from_name
        enrollment = Enrollment(campaign=campaign, sender=sender, from_email=from_address(sender, config.get('fromEmails', {}).get(str(sender.pk), '')), from_name=from_name(sender, config.get('fromNames', {}).get(str(sender.pk), '')), email=contact.email, name=contact.name, company=contact.company, attributes=contact.attributes)
        first = values_for(contact)
        enrollments.append(enrollment)
        jobs.append(Outbound(enrollment=enrollment, step=0, message_id=f'<{uuid.uuid4()}@{sender.email.split("@")[1]}>',
                             due_at=due, subject=personalize(step['subject'], first),
                             body=personalize(step['body'], first), status='preparing' if needs_render else 'queued'))
        if len(enrollments) == 500:
            flush_batch()
    if enrollments:
        flush_batch()
    if not count:
        raise ValidationError('No eligible recipients remain after exclusions.')
    if needs_render:
        CampaignPreparation.objects.create(campaign=campaign)
