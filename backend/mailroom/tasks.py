import logging
import re
import smtplib
from collections.abc import Iterator
from datetime import datetime, timedelta
from email import policy
from email.parser import BytesParser
from email.utils import parseaddr
from uuid import UUID

from celery import shared_task
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from .models import Sender, Campaign, Enrollment, Outbound, Incoming, Suppression
from .services import allowed_time
from .transport import smtp, build_message
from .transport import imap as imap

logger = logging.getLogger(__name__)


def queued_candidates(
    sender: Sender, campaign_ids: list[UUID], now: datetime,
) -> Iterator[Outbound]:
    """Walk due candidates in bounded, locked batches without revisiting a prefix.

    Called inside the sender reservation transaction. The UUID tie-breaker makes
    the cursor stable when several jobs have the same due time.
    """
    candidates = Outbound.objects.select_for_update(skip_locked=True).filter(
        enrollment__sender=sender, status='queued', due_at__lte=now,
    ).filter(
        Q(is_reply=True) | Q(enrollment__campaign_id__in=campaign_ids),
    ).select_related('enrollment__campaign__owner', 'enrollment__sender')
    cursor = None
    while True:
        page = candidates
        if cursor is not None:
            due_at, identifier = cursor
            page = page.filter(
                Q(due_at__gt=due_at) | Q(due_at=due_at, id__gt=identifier),
            )
        batch = list(page.order_by('due_at', 'id')[:100])
        if not batch:
            return
        cursor = (batch[-1].due_at, batch[-1].id)
        yield from batch
        if len(batch) < 100:
            return


@shared_task
def dispatch():
    from .models import OperationalHeartbeat
    OperationalHeartbeat.objects.update_or_create(name='sending-dispatch', defaults={'seen_at': timezone.now()})
    from .models import CampaignPreparation
    from .preparation import prepare_campaign
    for campaign_id in CampaignPreparation.objects.filter(status='pending').values_list('campaign_id', flat=True).iterator():
        prepare_campaign.delay(str(campaign_id))
    # A process death after submission never causes an automatic duplicate.
    Outbound.objects.filter(status='sending', attempted_at__lt=timezone.now()-timedelta(minutes=5)).update(status='uncertain', error='Submission interrupted. Review provider records before retrying.')
    for sender_id in Sender.objects.filter(status='Ready').values_list('id', flat=True):
        send_one.delay(str(sender_id))
    for campaign in Campaign.objects.filter(status__in=['Running', 'Scheduled']):
        jobs = Outbound.objects.filter(enrollment__campaign=campaign, is_reply=False)
        if jobs.exists() and not jobs.filter(status__in=['queued', 'sending', 'uncertain', 'preparing', 'prepared']).exists():
            Campaign.objects.filter(id=campaign.id, status__in=['Running', 'Scheduled']).update(status='Completed')


@shared_task
def send_one(sender_id):
    # Serialize every campaign and manual reply sharing this mailbox.
    with transaction.atomic():
        sender = Sender.objects.select_for_update(skip_locked=True).filter(id=sender_id, status='Ready').first()
        if not sender or (sender.next_send_at and sender.next_send_at > timezone.now()):
            return
        if Outbound.objects.filter(enrollment__sender=sender, status='sending').exists():
            return
        day = timezone.now().replace(hour=0, minute=0, second=0, microsecond=0)
        used = Outbound.objects.filter(enrollment__sender=sender, attempted_at__gte=day).exclude(status='queued').count()
        if used >= sender.limit:
            return
        now = timezone.now()
        eligible_campaigns = [c.id for c in Campaign.objects.filter(
            status__in=['Running', 'Scheduled'], senders=sender
        ) if allowed_time(c.config, now)]
        job = None
        for item in queued_candidates(sender, eligible_campaigns, now):
            enrollment = item.enrollment
            owner = enrollment.campaign.owner
            if not owner.is_active or (not owner.is_staff and not sender.users.filter(pk=owner.id).exists()):
                item.status = 'cancelled'
                item.error = 'Campaign owner no longer has permission to use this sender.'
                item.save(update_fields=['status', 'error'])
                continue
            if Suppression.objects.filter(email=enrollment.email).exists() or (enrollment.stopped and not item.is_reply):
                item.status = 'cancelled'
                item.save(update_fields=['status'])
                continue
            if not item.is_reply and (enrollment.campaign.status not in ['Running', 'Scheduled'] or not allowed_time(enrollment.campaign.config, timezone.now())):
                continue
            job = item
            break
        if not job:
            return
        job.status = 'sending'
        job.image_tracking = not job.is_reply and job.enrollment.campaign.config.get('imageTracking', False)
        job.read_receipt_requested = not job.is_reply and job.enrollment.campaign.config.get('requestReadReceipt', False)
        job.attempts += 1
        job.attempted_at = timezone.now()
        job.save(update_fields=['status', 'attempts', 'attempted_at', 'read_receipt_requested', 'image_tracking'])
        from .services import sending_pause
        sender.next_send_at = timezone.now() + timedelta(seconds=sending_pause(job.enrollment.campaign.config))
        sender.save(update_fields=['next_send_at'])
    # Commit 'sending' before network I/O; all other workers respect the reservation.
    client = None
    submitted = False
    try:
        client = smtp(sender)
        job.refresh_from_db()
        job.enrollment.refresh_from_db()
        sender.refresh_from_db()
        job.enrollment.campaign.refresh_from_db()
        owner = job.enrollment.campaign.owner
        owner.refresh_from_db()
        permitted = owner.is_active and (owner.is_staff or sender.users.filter(pk=owner.pk).exists())
        if not permitted or job.status != 'sending' or sender.status != 'Ready' or Suppression.objects.filter(email=job.enrollment.email).exists() or (not job.is_reply and (job.enrollment.stopped or job.enrollment.campaign.status not in ['Running', 'Scheduled'])):
            job.status = 'cancelled'
            job.error = 'Sending permission or campaign availability changed before submission.'
        elif not job.is_reply and not allowed_time(job.enrollment.campaign.config, timezone.now()):
            job.status = 'queued'
            job.error = 'Sending window closed before submission; waiting for the next window.'
        else:
            message = build_message(job)
            submitted = True
            dsn = client.has_extn('dsn')
            refused = client.send_message(message, from_addr=sender.email, to_addrs=[job.enrollment.email],
                                          mail_options=('RET=HDRS',) if dsn else (),
                                          rcpt_options=('NOTIFY=SUCCESS,FAILURE,DELAY',) if dsn else ())
            if refused:
                raise smtplib.SMTPRecipientsRefused(refused)
            job.status = 'accepted'
            job.sent_at = timezone.now()
    except smtplib.SMTPAuthenticationError:
        job.status = 'failed'
        job.error = 'Mailbox authentication failed.'
        Sender.objects.filter(id=sender.id).update(status='Not connected', error=job.error)
    except smtplib.SMTPRecipientsRefused as exc:
        temporary = all(400 <= code < 500 for code, _ in exc.recipients.values())
        job.status = 'queued' if temporary and job.attempts < 3 else 'failed'
        job.due_at = timezone.now()+timedelta(minutes=10*job.attempts)
        job.error = 'Recipient rejected during SMTP submission.'
        if not temporary:
            Suppression.objects.get_or_create(email=job.enrollment.email, defaults={'reason': 'Recipient rejected'})
    except smtplib.SMTPResponseException as exc:
        job.status = 'queued' if 400 <= exc.smtp_code < 500 and job.attempts < 3 else 'failed'
        job.due_at = timezone.now()+timedelta(minutes=10*job.attempts)
        job.error = f'SMTP response {exc.smtp_code}.'
    except Exception:
        job.status = 'uncertain' if submitted else ('queued' if job.attempts < 3 else 'failed')
        job.due_at = timezone.now()+timedelta(minutes=10*job.attempts)
        job.error = 'Submission outcome uncertain; review required.' if submitted else 'Connection failed before submission.'
        logger.warning('Mail transport failed for outbound %s, status %s', job.id, job.status)
    finally:
        if client:
            try:
                client.close()
            except Exception:
                logger.warning('SMTP connection cleanup failed for outbound %s', job.id)
    with transaction.atomic():
        # Preserve tracking events received while SMTP submission was in flight.
        job.save(update_fields=['status', 'error', 'due_at', 'sent_at'])
        if job.status == 'accepted' and not job.is_reply:
            from .services import schedule_next
            schedule_next(job.enrollment)
            Campaign.objects.filter(id=job.enrollment.campaign_id, status='Scheduled').update(status='Running')


def consume_message(sender, raw):
    message = BytesParser(policy=policy.default).parsebytes(raw)
    references = re.findall(r'<[^<>\s]+>', str(message.get('In-Reply-To', ''))+' '+str(message.get('References', '')))
    # Correlation is not authentication. Keep reports separate from verified outcomes.
    if message.get_content_type() == 'multipart/report':
        from .receipts import consume_read_receipt
        consume_read_receipt(sender, message)
        original_ids = []
        for part in message.walk():
            if part.get_content_type() in ['message/rfc822', 'text/rfc822-headers']:
                original_ids += re.findall(r'Message-ID:\s*(<[^>]+>)', part.as_string(), re.I)
        for part in message.walk():
            if part.get_content_type() != 'message/delivery-status':
                continue
            for block in part.get_payload():
                recipient = str(block.get('Final-Recipient', '')).split(';')[-1].strip().lower()
                action = str(block.get('Action', '')).lower()
                jobs = Outbound.objects.filter(message_id__in=original_ids, enrollment__sender=sender, enrollment__email=recipient, status='accepted')
                if action == 'delivered':
                    jobs.filter(delivery='unconfirmed').update(delivery='reported')
                elif action == 'failed':
                    jobs.filter(delivery__in=['unconfirmed', 'reported']).update(delivery='bounce_reported')
                    # Hold only this correlated conversation pending review; an
                    # unauthenticated report must never create a global block.
                    enrollment_ids = list(jobs.filter(delivery='bounce_reported').values_list('enrollment_id', flat=True))
                    Enrollment.objects.filter(id__in=enrollment_ids).update(stopped=True)
                    Outbound.objects.filter(enrollment_id__in=enrollment_ids, status='queued', is_reply=False).update(status='cancelled')
        return
    address = parseaddr(str(message.get('From', '')))[1].lower()
    job = Outbound.objects.filter(message_id__in=references, enrollment__sender=sender, enrollment__email=address, status='accepted').select_related('enrollment').order_by('-sent_at').first()
    if not job or str(message.get('Auto-Submitted', 'no')).lower() != 'no':
        return
    message_id = str(message.get('Message-ID', ''))[:255]
    if not message_id:
        return
    part = message.get_body(preferencelist=('plain',))
    body = part.get_content() if part else ''
    if not body:
        import bleach
        part = message.get_body(preferencelist=('html',))
        body = bleach.clean(part.get_content(), tags=[], strip=True) if part else '[No readable message body]'
    Incoming.objects.get_or_create(enrollment=job.enrollment, message_id=message_id, defaults={'body': str(body)[:100000], 'subject': str(message.get('Subject', ''))[:998]})
    Enrollment.objects.filter(id=job.enrollment_id).update(stopped=True)
    Outbound.objects.filter(enrollment=job.enrollment, status='queued', is_reply=False).update(status='cancelled')


@shared_task
def sync_all():
    from .models import OperationalHeartbeat
    OperationalHeartbeat.objects.update_or_create(name='mailbox-dispatch', defaults={'seen_at': timezone.now()})
    for sender_id in Sender.objects.filter(status='Ready').values_list('id', flat=True).iterator():
        sync_sender.delay(str(sender_id))


@shared_task
def sync_sender(sender_id):
    from .mailbox_sync import poll_mailbox
    poll_mailbox(sender_id)


@shared_task
def cleanup_expired_sessions():
    from django.contrib.sessions.models import Session
    Session.objects.filter(expire_date__lt=timezone.now()).delete()
