"""Conservative classification of provider-reported evidence, not delivery proof."""
import re

CATEGORIES = {
    'recipient': ('Recipient address rejected', 'Verify the address with the contact. Do not retry a nonexistent mailbox.'),
    'mailbox_full': ('Mailbox full', 'Ask the recipient to free mailbox space. Confirm recovery before a new send.'),
    'authentication': ('Authentication or policy rejection', 'Review SPF, DKIM and DMARC with your sending provider. Verify a fresh test before resuming.'),
    'policy': ('Spam or policy rejection', 'Review the exact provider response, recipient consent and sending reputation with your provider.'),
    'temporary': ('Temporary delivery problem', 'Check the provider queue and retry policy. Do not resend while the provider may still be retrying.'),
    'routing': ('Domain or routing problem', 'Verify the recipient domain and its MX records with the recipient or provider.'),
    'unknown': ('Reason unavailable', 'Ask your provider for the delivery trace using the message ID. Older reports may not have retained diagnostics.'),
}


def classify(status, diagnostic):
    code = str(status).strip()
    text = str(diagnostic).lower()
    if code in {'5.1.1', '5.1.3', '5.1.6'} or any(x in text for x in ['user unknown', 'no such user', 'mailbox does not exist']):
        return 'recipient'
    if code.endswith('.2.2') or 'mailbox full' in text or 'quota exceeded' in text:
        return 'mailbox_full'
    if any(x in text for x in ['dkim', 'dmarc', 'spf', 'unauthenticated']):
        return 'authentication'
    if code.startswith('5.7.') or 'spam' in text or 'blocklist' in text:
        return 'policy'
    if code.startswith('4.'):
        return 'temporary'
    if code in {'5.1.2', '5.4.4'} or 'domain not found' in text:
        return 'routing'
    return 'unknown'


def evidence_from(block, message):
    def bounded(value, limit=2000):
        return re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', str(value))[:limit]
    return {
        'status': bounded(block.get('Status', ''), 80),
        'diagnostic': bounded(block.get('Diagnostic-Code', '')),
        'remoteMta': bounded(block.get('Remote-MTA', ''), 255),
        'reportMessageId': bounded(message.get('Message-ID', ''), 255),
        'action': bounded(block.get('Action', ''), 40),
    }
