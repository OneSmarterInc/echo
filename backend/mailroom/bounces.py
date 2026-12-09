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


def matched_evidence(raw, message_id, recipient):
    """Require both original Message-ID and final recipient; never infer a match."""
    from email import policy
    from email.parser import BytesParser
    message = BytesParser(policy=policy.default).parsebytes(raw)
    original_ids = []
    for part in message.walk():
        if part.get_content_type() in {'message/rfc822', 'text/rfc822-headers'}:
            original_ids += re.findall(r'Message-ID:\s*(<[^>]+>)', part.as_string(), re.I)
    if message_id not in original_ids:
        return None
    for part in message.walk():
        if part.get_content_type() != 'message/delivery-status':
            continue
        for block in part.get_payload():
            target = str(block.get('Final-Recipient', '')).split(';')[-1].strip().lower()
            if target == recipient.lower() and str(block.get('Action', '')).lower() == 'failed':
                evidence = evidence_from(block, message)
                evidence['source'] = 'Recovered from sender inbox'
                evidence['reportDate'] = str(message.get('Date', ''))[:100]
                return evidence
    return None


def explain(evidence, category):
    code = evidence.get('status', '')
    severity = 'Permanent rejection reported' if code.startswith('5.') else (
        'Temporary failure reported' if code.startswith('4.') else 'Failure type not specified')
    meanings = {
        'recipient': 'The receiving system rejected the destination mailbox or address.',
        'mailbox_full': 'The receiving mailbox exceeded its storage or quota limit.',
        'authentication': 'The diagnostic mentions sender authentication. The exact response below determines which check needs attention.',
        'policy': 'The receiving system rejected this message under its delivery or spam policy. This alone does not prove a DNS problem.',
        'temporary': 'The receiving system reported a transient problem. Confirm whether the provider is still retrying before sending again.',
        'routing': 'The message could not be routed to the recipient domain or mail server.',
        'unknown': 'There is not enough retained evidence to determine the cause of this specific bounce.',
    }
    return {'severity': severity, 'meaning': meanings.get(category, meanings['unknown']),
            'basis': 'Provider status and diagnostic' if evidence.get('diagnostic') or code else 'Bounce flag only',
            'smtpCode': (re.search(r'\b[245]\d{2}\b', evidence.get('diagnostic', '')) or [''])[0],
            'canDiagnose': bool(evidence.get('diagnostic') or code)}
