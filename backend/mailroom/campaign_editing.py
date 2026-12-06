from .personalization import values_for, personalize
"""Edit paused campaign plans without discarding the submission ledger."""
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from .models import CampaignPreparation, Enrollment, Outbound, Sender
from .services import next_slot


@transaction.atomic
def revise_campaign(campaign, config, name, user=None):
    if campaign.status != 'Paused':
        raise ValidationError('Pause the campaign before editing its sending plan.')
    if len(config['steps']) < len(campaign.config['steps']):
        raise ValidationError('Existing sequence steps cannot be removed after launch; their sending history must stay attached.')
    # Workers reserve a mailbox before committing a submission. Wait for their
    # short reservation transactions, then refuse to edit any in-flight send.
    list(Sender.objects.select_for_update().filter(campaign=campaign).order_by('pk').values_list('pk', flat=True))
    if Outbound.objects.filter(enrollment__campaign=campaign, status='sending').exists():
        raise ValidationError('A message is currently being submitted. Wait for it to finish, then save again.')
    preparation = CampaignPreparation.objects.select_for_update().filter(campaign=campaign).first()
    if preparation and preparation.expires_at and preparation.expires_at > timezone.now():
        raise ValidationError('Email content is being prepared. Try saving again after preparation finishes.')
    campaign.config, campaign.name = config, name
    campaign.save(update_fields=['config', 'name'])
    from .audience import eligible_contacts
    senders = list(campaign.senders.order_by('pk'))
    existing_emails = set(campaign.enrollments.values_list('email', flat=True))
    additions = []
    for contact in eligible_contacts(config, user or campaign.owner):
        if contact.email in existing_emails:
            continue
        sender = senders[len(existing_emails) % len(senders)]
        additions.append(Enrollment(campaign=campaign, sender=sender, email=contact.email,
            name=contact.name, company=contact.company, attributes=contact.attributes))
        existing_emails.add(contact.email)
        if len(additions) == 500:
            Enrollment.objects.bulk_create(additions, batch_size=500)
            additions.clear()
    if additions:
        Enrollment.objects.bulk_create(additions, batch_size=500)
    updated, created = [], []
    needs_preparation = False

    def flush():
        Outbound.objects.bulk_update(updated, ['status', 'error', 'subject', 'body', 'html', 'due_at'], batch_size=500)
        Outbound.objects.bulk_create(created, batch_size=500)
        updated.clear()
        created.clear()

    import uuid
    for enrollment in Enrollment.objects.filter(campaign=campaign).select_related('sender').prefetch_related('outbound').iterator(chunk_size=500):
        enrollment.campaign = campaign
        jobs = list(enrollment.outbound.all())
        for job in jobs:
            if not job.is_reply and job.status in ['queued', 'preparing', 'prepared']:
                job.status, job.error = 'cancelled', 'Removed by campaign edit.'
                updated.append(job)
        slot = next_slot(enrollment, jobs)
        if slot:
            index, occurrence, due, job = slot
            step = config['steps'][index]
            first = values_for(enrollment)
            if job is None:
                job = Outbound(enrollment=enrollment, step=index, occurrence=occurrence,
                               message_id=f'<{uuid.uuid4()}@{enrollment.sender.email.split("@")[1]}>')
                created.append(job)
            elif job not in updated:
                updated.append(job)
            job.subject = personalize(step['subject'], first)
            job.body = personalize(step['body'], first)
            job.html, job.error, job.due_at = '', '', due
            job.status = 'preparing' if step.get('format') == 'html' else 'queued'
            needs_preparation |= job.status == 'preparing'
        if len(updated) + len(created) >= 500:
            flush()
    flush()
    CampaignPreparation.objects.update_or_create(campaign=campaign, defaults={
        'status': 'pending' if needs_preparation else 'complete', 'token': None, 'expires_at': None, 'error': '',
    })
