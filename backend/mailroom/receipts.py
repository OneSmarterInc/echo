"""Correlate optional RFC 8098 receipts without claiming verified human reading."""
import re
from django.utils import timezone
from .models import Outbound


def consume_read_receipt(sender, message):
    for part in message.walk():
        if part.get_content_type() != 'message/disposition-notification':
            continue
        blocks = part.get_payload()
        if not isinstance(blocks, list):
            continue
        for block in blocks:
            original = str(block.get('Original-Message-ID', '')).strip()
            recipient = str(block.get('Final-Recipient', '')).split(';')[-1].strip().lower()
            disposition = str(block.get('Disposition', '')).lower()
            if not re.fullmatch(r'<[^<>\s]+>', original):
                continue
            if ';' not in disposition or disposition.split(';', 1)[1].split('/', 1)[0].strip() != 'displayed':
                continue
            Outbound.objects.filter(
                message_id=original, enrollment__sender=sender,
                enrollment__email=recipient, status='accepted',
                read_receipt_requested=True, read_receipt_at__isnull=True,
            ).update(read_receipt_at=timezone.now())
