from .personalization import first_name
"""Render large HTML launches in restartable, bounded batches before releasing mail."""
import uuid
from datetime import timedelta
from celery import shared_task
from django.db import transaction
from django.utils import timezone
from .models import CampaignPreparation, Outbound
from .transport import render_html


@shared_task
def prepare_campaign(campaign_id):
    with transaction.atomic():
        preparation = CampaignPreparation.objects.select_for_update(skip_locked=True).filter(campaign_id=campaign_id, status='pending').select_related('campaign').first()
        if not preparation or preparation.expires_at and preparation.expires_at > timezone.now():
            return
        token = uuid.uuid4()
        preparation.token, preparation.expires_at = token, timezone.now() + timedelta(seconds=180)
        preparation.save(update_fields=['token', 'expires_at'])
    try:
        batch = list(Outbound.objects.filter(enrollment__campaign_id=campaign_id, status='preparing').select_related('enrollment').order_by('id')[:100])
        for job in batch:
            step = preparation.campaign.config['steps'][job.step]
            job.html = render_html(step.get('html', ''), step.get('css', ''), first_name(job.enrollment.name), step)
            job.status = 'prepared'
        with transaction.atomic():
            current = CampaignPreparation.objects.select_for_update().get(campaign_id=campaign_id)
            if current.token != token or current.expires_at <= timezone.now():
                return
            Outbound.objects.bulk_update(batch, ['html', 'status'], batch_size=100)
            if not Outbound.objects.filter(enrollment__campaign_id=campaign_id, status='preparing').exists():
                Outbound.objects.filter(enrollment__campaign_id=campaign_id, status='prepared').update(status='queued')
                current.status = 'complete'
            current.token, current.expires_at, current.error = None, None, ''
            current.save()
    except Exception:
        CampaignPreparation.objects.filter(campaign_id=campaign_id, token=token).update(token=None, expires_at=None, status='failed', error='Message preparation failed. Review the template before creating a replacement campaign.')
