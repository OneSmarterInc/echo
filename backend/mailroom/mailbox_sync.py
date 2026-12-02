"""Bounded mailbox polling. Only cursor commits hold a database lock."""
import logging
import re
import uuid
from datetime import timedelta
from email.errors import MessageError
from django.db import transaction
from django.utils import timezone
from .models import Sender, MailboxSyncLease, MailboxQuarantine

logger = logging.getLogger(__name__)


def acquire(sender_id):
    MailboxSyncLease.objects.get_or_create(sender_id=sender_id)
    with transaction.atomic():
        lease = MailboxSyncLease.objects.select_for_update(skip_locked=True).filter(sender_id=sender_id).first()
        if not lease or lease.expires_at and lease.expires_at > timezone.now():
            return None
        lease.token = uuid.uuid4()
        lease.expires_at = timezone.now() + timedelta(seconds=180)
        lease.save(update_fields=['token', 'expires_at'])
        return lease.token


def locked_lease(sender, token):
    lease = MailboxSyncLease.objects.select_for_update().get(sender=sender)
    if lease.token != token or not lease.expires_at or lease.expires_at <= timezone.now():
        raise ValueError('Mailbox polling lease expired')
    if not Sender.objects.filter(pk=sender.pk, status='Ready', credential=sender.credential,
                                 email=sender.email, imap=sender.imap).exists():
        raise ValueError('Mailbox configuration changed')
    return lease


def poll_mailbox(sender_id):
    from .tasks import consume_message, imap
    sender = Sender.objects.filter(pk=sender_id, status='Ready').first()
    if not sender:
        return
    token = acquire(sender.pk)
    if token is None:
        return
    client = None
    try:
        client = imap(sender)
        status, _ = client.select('INBOX', readonly=True)
        if status != 'OK':
            raise ValueError('INBOX unavailable')
        validity = (client.response('UIDVALIDITY')[1] or [b''])[0].decode()
        if not validity or len(validity) > 40:
            raise ValueError('UIDVALIDITY unavailable')
        with transaction.atomic():
            locked_lease(sender, token)
            if sender.uid_validity != validity:
                sender.sync_uid = 0
                Sender.objects.filter(pk=sender.pk).update(sync_uid=0, uid_validity=validity)
        status, result = client.uid('search', None, f'UID {sender.sync_uid+1}:*')
        if status != 'OK' or not result or not isinstance(result[0], bytes):
            raise ValueError('UID search failed')
        identifiers = sorted({int(value) for value in result[0].split() if int(value) > sender.sync_uid})[:100]
        for uid in identifiers:
            status, result = client.uid('fetch', str(uid), '(RFC822.SIZE)')
            size = re.search(rb'RFC822.SIZE (\d+)', b' '.join(v for v in (result or []) if isinstance(v, bytes)))
            if status != 'OK' or not size:
                raise ValueError('Message size unavailable')
            reason, raw = '', None
            if int(size[1]) > 5 * 1024 * 1024:
                reason = 'Message exceeds 5 MB; retained in provider inbox.'
            else:
                status, result = client.uid('fetch', str(uid), '(BODY.PEEK[])')
                raw = next((v[1] for v in (result or []) if isinstance(v, tuple) and isinstance(v[1], bytes)), None)
                if status != 'OK' or raw is None:
                    raise ValueError('Message body unavailable')
                if len(raw) > 5 * 1024 * 1024:
                    reason = 'Message exceeds 5 MB; retained in provider inbox.'
            with transaction.atomic():
                locked_lease(sender, token)
                if not reason:
                    try:
                        with transaction.atomic():
                            consume_message(sender, raw)
                    except (ValueError, TypeError, UnicodeError, LookupError, MessageError):
                        reason = 'Message could not be parsed; review original in provider inbox.'
                if reason:
                    MailboxQuarantine.objects.get_or_create(sender=sender, validity=validity, uid=uid, defaults={'reason': reason})
                Sender.objects.filter(pk=sender.pk).update(sync_uid=uid)
        with transaction.atomic():
            locked_lease(sender, token)
            Sender.objects.filter(pk=sender.pk).update(last_sync=timezone.now(), error='')
    except Exception:
        # Keep the last committed UID: transient database/network errors are retried.
        if MailboxSyncLease.objects.filter(sender=sender, token=token).exists():
            Sender.objects.filter(pk=sender.pk).update(error='Incoming sync incomplete. Retrying; review mailbox health if this persists.')
        logger.warning('Incoming sync incomplete for sender %s', sender.pk)
    finally:
        MailboxSyncLease.objects.filter(sender=sender, token=token).update(token=None, expires_at=None)
        if client:
            try:
                client.logout()
            except Exception:
                pass
