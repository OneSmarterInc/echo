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
    def result(state, message):
        cache.set(key, {'state': state, 'message': message}, timeout=600)
    try:
        job = Outbound.objects.select_related('enrollment__sender').get(
            pk=job_id, delivery__in=['bounce_reported', 'bounced'], status='accepted')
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
        if client:
            try:
                client.logout()
            except Exception:
                pass
