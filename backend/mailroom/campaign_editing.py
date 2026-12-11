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
    if config['steps'][0].get('disabled'):
        raise ValidationError('The first email cannot be removed.')
    # Workers reserve a mailbox before committing a submission. Wait for their
    # short reservation transactions, then refuse to edit any in-flight send.
    list(Sender.objects.select_for_update().filter(campaign=campaign).order_by('pk').values_list('pk', flat=True))
    if Outbound.objects.filter(enrollment__campaign=campaign, status='sending').exists():
        raise ValidationError('A message is currently being submitted. Wait for it to finish, then save again.')
    preparation = CampaignPreparation.objects.select_for_update().filter(campaign=campaign).first()
    if preparation and preparation.expires_at and preparation.expires_at > timezone.now():
        raise ValidationError('Email content is being prepared. Try saving again after preparation finishes.')
    stored_config = type(campaign).objects.values_list('config', flat=True).get(pk=campaign.pk)
    changed_keys = {key for key in stored_config.keys() | config.keys() if stored_config.get(key) != config.get(key)}
    timing_keys = {'start', 'timezone', 'windowStart', 'windowEnd', 'weekdays', 'sendingDays', 'timeBlocks'}
    old_steps = stored_config['steps']
    structure_defaults = {'delay': 0, 'sendCount': 1, 'repeatDelay': 1, 'disabled': False}
    rebuild = bool(changed_keys & timing_keys) or len(old_steps) != len(config['steps']) or any(
        any(old.get(key, default) != new.get(key, default) for key, default in structure_defaults.items())
        for old, new in zip(old_steps, config['steps'])
    )
    changed_steps = [index for index, step in enumerate(config['steps'])
                     if index >= len(old_steps) or step != old_steps[index]]
    campaign.config, campaign.name = config, name
    campaign.save(update_fields=['config', 'name'])
    from .audience import audience_rows
    from .sender_identity import from_address, from_name
    senders = list(campaign.senders.order_by('pk'))
    existing_count = campaign.enrollments.count()
    existing_emails = set()
    additions = []
    added_ids = []
    # Exclude existing enrollments in SQL instead of loading the full audience.
    new_contacts = audience_rows(config, user or campaign.owner, suppression_owner_id=campaign.owner_id).filter(blocked=False).exclude(
        email__in=campaign.enrollments.values('email')
    )
    for contact in new_contacts.iterator(chunk_size=500):
        if contact.email in existing_emails:
            continue
        sender = senders[(existing_count + len(existing_emails)) % len(senders)]
        additions.append(Enrollment(campaign=campaign, sender=sender, from_email=from_address(sender, config.get('fromEmails', {}).get(str(sender.pk), '')), from_name=from_name(sender, config.get('fromNames', {}).get(str(sender.pk), '')), email=contact.email,
            name=contact.name, company=contact.company, attributes=contact.attributes))
        added_ids.append(additions[-1].pk)
        existing_emails.add(contact.email)
        if len(additions) == 500:
            Enrollment.objects.bulk_create(additions, batch_size=500)
            additions.clear()
    if additions:
        Enrollment.objects.bulk_create(additions, batch_size=500)
    updated, created, identities = [], [], []
    needs_preparation = False

    def flush():
        Outbound.objects.bulk_update(updated, ['status', 'error', 'subject', 'body', 'html', 'due_at'], batch_size=500)
        Outbound.objects.bulk_create(created, batch_size=500)
        Enrollment.objects.bulk_update(identities, ['from_email', 'from_name'], batch_size=500)
        identities.clear()
        updated.clear()
        created.clear()

    import uuid
    enrollments = Enrollment.objects.filter(campaign=campaign)
    if not rebuild:
        stopped_jobs = Outbound.objects.filter(enrollment__campaign=campaign, enrollment__stopped=True,
            status__in=['queued', 'preparing', 'prepared'], is_reply=False)
        if stopped_jobs.exists():
            stopped_jobs.update(status='cancelled', error='Removed by campaign edit.')
        # Text/design edits retain job identity, due dates and the submission ledger.
        pending = Outbound.objects.filter(enrollment__campaign=campaign,
            status__in=['queued', 'preparing', 'prepared'], is_reply=False, step__in=changed_steps
        ).exclude(enrollment_id__in=added_ids).select_related('enrollment')
        for job in pending.iterator(chunk_size=500):
            step = config['steps'][job.step]
            first = values_for(job.enrollment)
            job.subject, job.body = personalize(step['subject'], first), personalize(step['body'], first)
            job.html, job.error = '', ''
            job.status = 'preparing' if step.get('format') == 'html' else 'queued'
            needs_preparation |= job.status == 'preparing'
            updated.append(job)
            if len(updated) >= 500:
                flush()
        if changed_keys & {'fromNames', 'fromEmails'}:
            started = Outbound.objects.filter(enrollment__campaign=campaign,
                status__in=['accepted', 'sending', 'uncertain']).values('enrollment_id')
            for enrollment in enrollments.exclude(pk__in=started).select_related('sender').iterator(chunk_size=500):
                enrollment.from_email = from_address(enrollment.sender, config.get('fromEmails', {}).get(str(enrollment.sender_id), ''))
                enrollment.from_name = from_name(enrollment.sender, config.get('fromNames', {}).get(str(enrollment.sender_id), ''))
                identities.append(enrollment)
                if len(identities) >= 500:
                    flush()
        flush()
        active = Outbound.objects.filter(enrollment__campaign=campaign,
            status__in=['queued', 'preparing', 'prepared', 'sending', 'uncertain'], is_reply=False).values('enrollment_id')
        # Also repair recipients with no pending job (for example after acceptance
        # but before a follow-up was scheduled), without revisiting active jobs.
        enrollments = enrollments.filter(stopped=False).exclude(pk__in=active)
        if not enrollments.exists():
            if needs_preparation:
                CampaignPreparation.objects.update_or_create(campaign=campaign, defaults={
                    'status': 'pending', 'token': None, 'expires_at': None, 'error': '',
                })
            return
    for enrollment in enrollments.select_related('sender').prefetch_related('outbound').iterator(chunk_size=500):
        enrollment.campaign = campaign
        jobs = list(enrollment.outbound.all())
        if not any(job.status in ['accepted', 'sending', 'uncertain'] for job in jobs):
            address = from_address(enrollment.sender, config.get('fromEmails', {}).get(str(enrollment.sender_id), ''))
            name = from_name(enrollment.sender, config.get('fromNames', {}).get(str(enrollment.sender_id), ''))
            if enrollment.from_email != address or enrollment.from_name != name:
                enrollment.from_email, enrollment.from_name = address, name
                identities.append(enrollment)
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
        if len(updated) + len(created) + len(identities) >= 500:
            flush()
    flush()
    needs_preparation |= Outbound.objects.filter(enrollment__campaign=campaign, status='preparing').exists()
    CampaignPreparation.objects.update_or_create(campaign=campaign, defaults={
        'status': 'pending' if needs_preparation else 'complete', 'token': None, 'expires_at': None, 'error': '',
    })
