"""Read-only bounded recovery; never changes sending state or mailbox cursors."""
import logging
import re
import time
from celery import shared_task
from django.core.cache import cache
from django.utils import timezone
from .models import Outbound
from .transport import imap
from .bounces import matched_evidence, classify

logger = logging.getLogger(__name__)


def recovery_key(job_id):
    return f'bounce-recovery:{job_id}'


@shared_task(soft_time_limit=90, time_limit=110)
def recover_report(job_id):
    key = recovery_key(job_id)
    client = None
    sender_lock = None
    def result(state, message):
        cache.set(key, {'state': state, 'message': message}, timeout=600)
        Outbound.objects.filter(pk=job_id).update(recovery_state=state, recovery_message=message[:600])
    try:
        job = Outbound.objects.select_related('enrollment__sender', 'enrollment__campaign__owner').get(
            pk=job_id, delivery__in=['bounce_reported', 'bounced'], status='accepted')
        def permitted():
            if not job.integration_scoped and not job.enrollment.campaign.integration_scoped:
                return True
            from django.db.models import Q
            from django.contrib.auth import get_user_model
            from .models import Sender
            owner_id = job.enrollment.campaign.owner_id
            return get_user_model().objects.filter(pk=owner_id, is_active=True).exists() and Sender.objects.filter(
                Q(created_by_id=owner_id) | Q(users__pk=owner_id), pk=job.enrollment.sender_id).exists()
        if not permitted():
            result('error', 'Account or mailbox access was revoked. Recovery was not performed.')
            return
        sender_lock = f'bounce-recovery-sender:{job.enrollment.sender_id}'
        if not cache.add(sender_lock, str(job_id), timeout=150):
            sender_lock = None
            result('pending', 'Waiting for another report from this mailbox to finish.')
            return
        if not re.fullmatch(r'<[^<>\s"\\]+>', job.message_id):
            result('error', 'The original message ID is unavailable or invalid. Request a provider trace.')
            return
        result('running', 'Searching the sender inbox without marking messages read…')
        deadline = time.monotonic() + 65
        client = imap(job.enrollment.sender)
        status, _ = client.select('INBOX', readonly=True)
        if status != 'OK':
            raise ValueError('Inbox unavailable')
        status, values = client.uid('search', None, 'TEXT', '"' + job.message_id + '"')
        if status != 'OK' or not values or not isinstance(values[0], bytes):
            raise ValueError('Search unavailable')
        identifiers = values[0].split()[-20:]
        for uid in reversed(identifiers):
            if time.monotonic() > deadline:
                result('limited', 'The inbox search reached its time limit. Try again or request a provider trace.')
                return
            status, values = client.uid('fetch', uid, '(RFC822.SIZE)')
            size = re.search(rb'RFC822.SIZE (\d+)', b' '.join(v for v in (values or []) if isinstance(v, bytes)))
            if status != 'OK' or not size or int(size[1]) > 5 * 1024 * 1024:
                continue
            status, values = client.uid('fetch', uid, '(BODY.PEEK[])')
            raw = next((v[1] for v in (values or []) if isinstance(v, tuple) and isinstance(v[1], bytes)), None)
            if status != 'OK' or raw is None or len(raw) > 5 * 1024 * 1024:
                continue
            evidence = matched_evidence(raw, job.message_id, job.enrollment.email)
            if not evidence or not (evidence['status'] or evidence['diagnostic']):
                continue
            if not permitted():
                result('error', 'Account or mailbox access was revoked during recovery.')
                return
            evidence['recoveredAt'] = timezone.now().isoformat()
            Outbound.objects.filter(pk=job.pk).update(
                bounce_evidence=evidence,
                bounce_category=classify(evidence['status'], evidence['diagnostic']))
            result('complete', 'Recovered a matching delivery report. No emails were sent or recipient statuses changed.')
            return
        result('not_found', 'No usable matching report was found among up to 20 matching inbox messages (5 MB maximum each). It may be archived, deleted, or missing a standard delivery report. Ask your provider for a trace using the original message ID.')
    except Exception:
        logger.warning('Bounce report recovery failed for outbound %s', job_id)
        result('error', 'Could not read the sender inbox. Check IMAP settings and credentials, then try again. No sending state was changed.')
    finally:
        cache.delete(key + ':lock')
        if sender_lock and cache.get(sender_lock) == str(job_id):
            cache.delete(sender_lock)
        if client:
            try:
                client.logout()
            except Exception:
                pass


def missing_reports(rows):
    from django.db.models import Q
    return rows.filter(Q(bounce_evidence={}) | Q(bounce_evidence__diagnostic='') | Q(bounce_evidence__diagnostic__isnull=True))


def dispatch_recoveries():
    """Periodic durable queue: one job per mailbox, bounded dispatch, no retry storm."""
    from datetime import timedelta
    from django.db import transaction
    stale = timezone.now() - timedelta(minutes=5)
    # A killed task is surfaced for manual retry instead of looping indefinitely.
    Outbound.objects.filter(recovery_state__in=['queued', 'running'], recovery_started_at__lt=stale).update(
        recovery_state='error', recovery_message='Recovery timed out. Use Recover all to retry unresolved reports.')
    # One automatic upgrade pass for previously recovered status-only reports.
    missing_reports(Outbound.objects.filter(recovery_state='complete', bounce_evidence__bodyChecked__isnull=True)).update(recovery_state='pending')
    candidates = missing_reports(Outbound.objects.filter(
        status='accepted', delivery__in=['bounce_reported', 'bounced'],
        recovery_state__in=['idle', 'pending']))
    sender_ids = list(candidates.order_by('enrollment__sender_id').values_list('enrollment__sender_id', flat=True).distinct()[:10])
    for sender_id in sender_ids:
        if cache.get(f'bounce-recovery-sender:{sender_id}'):
            continue
        with transaction.atomic():
            job = candidates.filter(enrollment__sender_id=sender_id).select_for_update(skip_locked=True).order_by('id').first()
            if not job:
                continue
            if Outbound.objects.filter(enrollment__sender_id=sender_id, recovery_state__in=['queued', 'running']).exists():
                continue
            job.recovery_state = 'queued'
            job.recovery_started_at = timezone.now()
            job.recovery_message = 'Queued for automatic report recovery.'
            job.save(update_fields=['recovery_state', 'recovery_started_at', 'recovery_message'])
            job_id = str(job.pk)
            def enqueue(identifier=job_id):
                try:
                    recover_report.delay(identifier)
                except Exception:
                    Outbound.objects.filter(pk=identifier).update(recovery_state='pending', recovery_message='Waiting for the recovery worker.')
            transaction.on_commit(enqueue)
