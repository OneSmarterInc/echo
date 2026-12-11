from .account_suppression import is_suppressed
from .bounce_recovery import recover_report  # noqa: F401
from .sequence_tests import dispatch_tests, send_test_message  # noqa: F401
from itertools import chain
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


def smtp_evidence(code, response):
    text = response.decode('utf-8', errors='replace') if isinstance(response, bytes) else str(response)
    match = re.search(r'(?<![\d.])([245]\.\d{1,3}\.\d{1,3})(?![\d.])', text)
    enhanced = match.group(1) if match else None
    return f"SMTP {code}; enhanced {enhanced or 'not supplied'}", enhanced


class MessageBuildError(Exception):
    pass


def queued_candidates(
    sender: Sender, campaign_ids: list[UUID], now: datetime, replies_only=None,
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
    if replies_only is not None:
        candidates = candidates.filter(is_reply=replies_only)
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
    dispatch_tests()
    from .models import OperationalHeartbeat
    OperationalHeartbeat.objects.update_or_create(name='sending-dispatch', defaults={'seen_at': timezone.now()})
    from .models import CampaignPreparation
    from .preparation import prepare_campaign
    for campaign_id in CampaignPreparation.objects.filter(status='pending').values_list('campaign_id', flat=True).iterator():
        prepare_campaign.apply_async(args=[str(campaign_id)], expires=30)
    # A process death after submission never causes an automatic duplicate.
    Outbound.objects.filter(status='sending', attempted_at__lt=timezone.now()-timedelta(minutes=5)).update(status='uncertain', error='Submission interrupted. Review provider records before retrying.')
    for sender_id in Sender.objects.filter(status='Ready').values_list('id', flat=True):
        send_one.apply_async(args=[str(sender_id)], expires=30)
    for campaign in Campaign.objects.filter(status__in=['Running', 'Scheduled']):
        jobs = Outbound.objects.filter(enrollment__campaign=campaign, is_reply=False)
        if jobs.exists() and not jobs.filter(status__in=['queued', 'sending', 'uncertain', 'preparing', 'prepared']).exists():
            Campaign.objects.filter(id=campaign.id, status__in=['Running', 'Scheduled']).update(status='Completed')


def sending_permitted(job, sender, owner):
    """API-initiated work must never inherit the portal staff bypass."""
    strict = job.integration_scoped or job.enrollment.campaign.integration_scoped or job.enrollment.campaign.created_via == 'api'
    if not owner.is_active:
        return False
    if strict:
        return sender.created_by_id == owner.pk or sender.users.filter(pk=owner.pk).exists()
    return owner.is_staff or sender.users.filter(pk=owner.pk).exists()


@shared_task
def send_one(sender_id):
    # Serialize every campaign and manual reply sharing this mailbox.
    with transaction.atomic():
        sender = Sender.objects.select_for_update(skip_locked=True).filter(id=sender_id, status='Ready').first()
        if not sender:
            return
        if Outbound.objects.filter(enrollment__sender=sender, status='sending').exists():
            return
        now = timezone.now()
        from .scheduling import mailbox_available
        from .models import SendReservation
        available = sender.next_send_at or now
        capacity = {}
        eligible_campaigns = [c.id for c in Campaign.objects.filter(
            status__in=['Running', 'Scheduled'], senders=sender
        ) if allowed_time(c.config, now)]
        job = None
        for item in chain(queued_candidates(sender, [], now, True),
                          queued_candidates(sender, eligible_campaigns, now, False) if available <= now else ()):
            enrollment = item.enrollment
            owner = enrollment.campaign.owner
            if not sending_permitted(item, sender, owner):
                item.status = 'cancelled'
                item.error = 'Campaign owner no longer has permission to use this sender.'
                item.save(update_fields=['status', 'error'])
                continue
            if is_suppressed(enrollment.email, enrollment.campaign.owner_id) or (enrollment.stopped and not item.is_reply):
                item.status = 'cancelled'
                item.save(update_fields=['status'])
                continue
            if not item.is_reply and (enrollment.campaign.status not in ['Running', 'Scheduled'] or not allowed_time(enrollment.campaign.config, timezone.now())):
                continue
            if not item.is_reply:
                key = (enrollment.campaign_id, item.step)
                if key not in capacity:
                    capacity[key] = mailbox_available(sender, now, enrollment.campaign, item.step)[0]
                if capacity[key] > now:
                    continue
            job = item
            break
        if not job:
            return
        job.status = 'sending'
        job.image_tracking = not job.is_reply and job.enrollment.campaign.config.get('imageTracking', False)
        job.read_receipt_requested = not job.is_reply and job.enrollment.campaign.config.get('requestReadReceipt', False)
        previous_attempted_at = job.attempted_at
        job.attempts += 1
        job.attempted_at = timezone.now()
        job.save(update_fields=['status', 'attempts', 'attempted_at', 'read_receipt_requested', 'image_tracking'])
        from .services import sending_pause
        reservation = None
        if not job.is_reply:
            sender.next_send_at = timezone.now() + timedelta(seconds=(30 if job.enrollment.campaign.config.get('autoSpacing') else max(sender.min_interval, sending_pause(job.enrollment.campaign.config))))
            sender.save(update_fields=['next_send_at'])
            reservation = SendReservation.objects.create(sender=sender, campaign=job.enrollment.campaign, step=job.step, reserved_at=job.attempted_at)
    # Commit 'sending' before network I/O; all other workers respect the reservation.
    client = None
    submitted = False
    mailbox_fault = False
    mailbox_status = None
    auth_failure = False
    recipient_response = False
    try:
        try:
            message = build_message(job)
            message.as_bytes()  # Validate MIME/header serialization before opening SMTP.
        except Exception as exc:
            raise MessageBuildError() from exc
        client = smtp(sender)
        job.refresh_from_db()
        job.enrollment.refresh_from_db()
        sender.refresh_from_db()
        job.enrollment.campaign.refresh_from_db()
        owner = job.enrollment.campaign.owner
        owner.refresh_from_db()
        permitted = sending_permitted(job, sender, owner)
        if not permitted or job.status != 'sending' or sender.status != 'Ready' or is_suppressed(job.enrollment.email, job.enrollment.campaign.owner_id) or (not job.is_reply and (job.enrollment.stopped or job.enrollment.campaign.status not in ['Running', 'Scheduled'])):
            job.status = 'cancelled'
            job.error = 'Sending permission or campaign availability changed before submission.'
        elif not job.is_reply and not allowed_time(job.enrollment.campaign.config, timezone.now()):
            job.status = 'queued'
            job.error = 'Sending window closed before submission; waiting for the next window.'
        else:
            submitted = True
            dsn = client.has_extn('dsn')
            refused = client.send_message(message, from_addr=sender.email, to_addrs=[job.enrollment.email],
                                          mail_options=('RET=HDRS',) if dsn else (),
                                          rcpt_options=('NOTIFY=SUCCESS,FAILURE,DELAY',) if dsn else ())
            if refused:
                raise smtplib.SMTPRecipientsRefused(refused)
            job.status = 'accepted'
            job.error = ''
            job.sent_at = timezone.now()
    except MessageBuildError:
        job.status = 'failed'
        job.error = 'Message build failed before submission. Review message content and sender details; no email was sent.'
        logger.warning('Message build failed for outbound %s', job.id)
    except smtplib.SMTPAuthenticationError as exc:
        evidence, _ = smtp_evidence(exc.smtp_code, exc.smtp_error)
        job.status = 'queued'
        job.attempts -= 1
        job.attempted_at = previous_attempted_at
        job.error = f'Mailbox authentication failed ({evidence}). Waiting for reconnection.'
        mailbox_status, auth_failure = 'Not connected', True
    except smtplib.SMTPRecipientsRefused as exc:
        recipient_response = True
        code, response = next(iter(exc.recipients.values()))
        evidence, enhanced = smtp_evidence(code, response)
        temporary = 400 <= code < 500
        job.status = 'queued' if temporary and job.attempts < 3 else 'failed'
        job.due_at = timezone.now()+timedelta(minutes=10*job.attempts)
        job.error = f'Recipient rejected ({evidence}).'
        if job.status == 'failed':
            Enrollment.objects.filter(pk=job.enrollment_id).update(stopped=True)
            Outbound.objects.filter(enrollment_id=job.enrollment_id, status='queued', is_reply=False).update(status='cancelled')
        if 500 <= code < 600 and enhanced and enhanced.startswith('5.1.'):
            Suppression.objects.get_or_create(email=job.enrollment.email, defaults={'reason': f'Recipient address rejected ({evidence})'})
    except smtplib.SMTPSenderRefused as exc:
        evidence, _ = smtp_evidence(exc.smtp_code, exc.smtp_error)
        mailbox_fault = True
        job.status = 'queued'
        job.due_at = timezone.now()+timedelta(minutes=10*min(job.attempts, 3))
        job.error = f'Mailbox submission rejected ({evidence}). Message retained for retry.'
        if 500 <= exc.smtp_code < 600:
            mailbox_status = 'Paused'
    except smtplib.SMTPResponseException as exc:
        evidence, _ = smtp_evidence(exc.smtp_code, exc.smtp_error)
        # DATA refusal is a known rejection, not an uncertain submission or
        # proof of a broken mailbox. Bound retries without globally blocking it.
        mailbox_fault = not isinstance(exc, smtplib.SMTPDataError)
        job.status = 'queued' if job.attempts < 3 else 'failed'
        job.due_at = timezone.now()+timedelta(minutes=10*min(job.attempts, 3))
        job.error = f'Message submission rejected ({evidence}). ' + ('Retry limit reached.' if job.status == 'failed' else 'Waiting for retry.')
        if job.status == 'failed':
            Enrollment.objects.filter(pk=job.enrollment_id).update(stopped=True)
            Outbound.objects.filter(enrollment_id=job.enrollment_id, status='queued', is_reply=False).update(status='cancelled')
    except Exception:
        mailbox_fault = True
        job.status = 'uncertain' if submitted else 'queued'
        job.due_at = timezone.now()+timedelta(minutes=10*min(job.attempts, 3))
        job.error = 'Submission outcome uncertain; review required.' if submitted else 'Connection failed before submission.'
        logger.warning('Mail transport failed for outbound %s, status %s', job.id, job.status)
    finally:
        if client:
            try:
                client.close()
            except Exception:
                logger.warning('SMTP connection cleanup failed for outbound %s', job.id)
    with transaction.atomic():
        # Persist mailbox state and job outcome together while holding the shared lock.
        current_sender = Sender.objects.select_for_update().get(pk=sender.pk)
        if auth_failure and reservation is not None:
            reservation.delete()
            current_sender.next_send_at = None
        if mailbox_fault:
            current_sender.consecutive_send_failures += 1
            if current_sender.consecutive_send_failures >= 3:
                mailbox_status = 'Paused'
        elif job.status == 'accepted' or recipient_response:
            current_sender.consecutive_send_failures = 0
        if mailbox_status:
            current_sender.status = mailbox_status
            current_sender.error = (job.error + (' Sending paused; review provider settings and test the connection before resuming.' if mailbox_status == 'Paused' else ''))[:200]
        current_sender.save(update_fields=['status', 'error', 'next_send_at', 'consecutive_send_failures'])
        # Preserve tracking events received while SMTP submission was in flight.
        job.save(update_fields=['status', 'error', 'due_at', 'sent_at', 'attempts', 'attempted_at'])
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
                    from .bounces import evidence_from, classify
                    evidence = evidence_from(block, message)
                    jobs.filter(delivery__in=['unconfirmed', 'reported']).update(
                        delivery='bounce_reported', bounce_evidence=evidence,
                        bounce_category=classify(evidence['status'], evidence['diagnostic']),
                        bounce_reported_at=timezone.now(),
                    )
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
    from .bounce_recovery import dispatch_recoveries
    dispatch_recoveries()
    from .models import OperationalHeartbeat
    OperationalHeartbeat.objects.update_or_create(name='mailbox-dispatch', defaults={'seen_at': timezone.now()})
    for sender_id in Sender.objects.filter(status='Ready').values_list('id', flat=True).iterator():
        sync_sender.apply_async(args=[str(sender_id)], expires=55)


@shared_task
def sync_sender(sender_id):
    from .mailbox_sync import poll_mailbox
    poll_mailbox(sender_id)


@shared_task
def cleanup_expired_sessions():
    from django.contrib.sessions.models import Session
    Session.objects.filter(expire_date__lt=timezone.now()).delete()
