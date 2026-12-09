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


def report_body_reason(message):
    """Read report prose only, excluding returned originals, attachments and quotes."""
    from .transport import plain_from_html
    texts = []
    def visit(part):
        if part.get_content_type() in {'message/rfc822', 'text/rfc822-headers', 'message/delivery-status'} or part.get_content_disposition() == 'attachment':
            return
        if part.is_multipart():
            for child in part.iter_parts():
                visit(child)
        elif part.get_content_type() in {'text/plain', 'text/html'}:
            try:
                value = part.get_content()
                if not isinstance(value, str):
                    return
                if part.get_content_type() == 'text/html':
                    from lxml import html
                    tree = html.fromstring(value[:50000])
                    for node in tree.xpath('//script|//style|//blockquote'):
                        node.drop_tree()
                    value = plain_from_html(html.tostring(tree, encoding='unicode'))
                texts.append(value[:20000])
            except (ValueError, TypeError, LookupError, UnicodeError):
                return
    visit(message)
    # A shared prose section can describe a different failed recipient.
    recipients = set()
    for part in message.walk():
        if part.get_content_type() == 'message/delivery-status':
            for block in part.get_payload():
                if block.get('Final-Recipient'):
                    recipients.add(str(block['Final-Recipient']).lower())
    if len(recipients) > 1:
        return '', ''
    excerpt = []
    for text in texts:
        for line in text.splitlines():
            if re.search(r'original message|original headers|forwarded message|returned message|^from:|^subject:', line, re.I):
                break
            if line.lstrip().startswith('>'):
                continue
            excerpt.append(line.strip())
    body = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', '\n'.join(excerpt))[:4000].strip()
    reason = []
    for line in body.splitlines():
        if re.search(r'\b[45]\d{2}\b|\b[45]\.\d{1,3}\.\d{1,3}\b|user unknown|no such user|mailbox (?:full|does not exist)|quota exceeded|rejected by|blocked by|domain not found|authentication failed|dkim failed|spf failed|dmarc fail', line, re.I):
            if line not in reason:
                reason.append(line)
    return '\n'.join(reason)[:2000], body


def evidence_from(block, message):
    def bounded(value, limit=2000):
        return re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', str(value))[:limit]
    diagnostic = bounded(block.get('Diagnostic-Code', ''))
    fallback, body = report_body_reason(message) if not diagnostic else ('', '')
    return {
        'bodyChecked': True,
        'reportBody': body,
        'diagnosticSource': 'structured' if diagnostic else ('report_body' if fallback else 'none'),
        'status': bounded(block.get('Status', ''), 80),
        'diagnostic': diagnostic or fallback,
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
    detail = detailed_explanation(evidence, category)
    return {**detail, 'severity': severity, 'meaning': ('An Exchange mail-flow rule rejected this message. The rule owner and trigger require a provider trace.' if 'transport.rules.rejectmessage' in evidence.get('diagnostic', '').lower() else meanings.get(category, meanings['unknown'])),
            'basis': ('Bounce email body (not a structured diagnostic)' if evidence.get('diagnosticSource') == 'report_body' else 'Provider status and diagnostic') if evidence.get('diagnostic') else ('Provider status only' if code else 'Bounce flag only'),
            'smtpCode': (re.search(r'\b[245]\d{2}\b', evidence.get('diagnostic', '')) or [''])[0],
            'canDiagnose': bool(evidence.get('diagnostic') or category != 'unknown')}


def detailed_explanation(evidence, category):
    diagnostic = evidence.get('diagnostic', '')
    transport_rule = 'transport.rules.rejectmessage' in diagnostic.lower()
    if transport_rule:
        return {
            'title': 'Rejected by an organization mail-flow rule',
            'confirmed': ['The report identifies an Exchange transport rule that rejected this message.', 'The response is a policy rejection, not proof that the recipient address is invalid.'],
            'unknown': ['The exact rule and condition that triggered it are not included.', 'This diagnostic alone does not establish SPF/DKIM failure, spam classification, or which organization owns the rule.'],
            'nextSteps': ['Keep this recipient held; repeating the same send is not a confirmed fix.', 'Ask your sending provider to trace the original message ID and identify the rejecting system.', 'If the recipient organization owns the rule, its mail administrator must review the rejection.'],
            'fixability': 'Requires investigation by the administrator of the rejecting mail system. Echo cannot change that policy.',
        }
    actions = {
        'recipient': ['Verify the exact address with the recipient through another channel.', 'Correct a confirmed typo or remove an invalid address; do not retry unchanged.'],
        'mailbox_full': ['Ask the recipient to free mailbox space or provide another address.', 'Confirm the mailbox can receive mail before arranging a new send.'],
        'authentication': ['Ask the sending provider to inspect authentication results for this exact message.', 'Fix the specific signing or alignment issue identified by the provider, then verify a controlled test.'],
        'policy': ['Ask the provider to identify the rejecting server and policy using the message ID.', 'Review the identified restriction with the responsible mail administrator before retrying.'],
        'temporary': ['Check whether the provider is already retrying this message.', 'Resolve the reported transient condition before scheduling another send to avoid duplicates.'],
        'routing': ['Verify the recipient domain spelling and its mail routing with the recipient or provider.', 'Correct the confirmed routing problem before retrying.'],
        'unknown': ['Recover the original report from the sender inbox.', 'If recovery finds no usable report, request a provider delivery trace with the original message ID.'],
    }
    has_evidence = bool(evidence.get('status') or diagnostic)
    return {
        'title': ('Permanent failure — reason not supplied' if category == 'unknown' and evidence.get('status', '').startswith('5.') else CATEGORIES.get(category, CATEGORIES['unknown'])[0]),
        'confirmed': [f"Reported enhanced status: {evidence.get('status') or 'not supplied'}.", ('The bounce email body excerpt is shown below.' if evidence.get('diagnosticSource') == 'report_body' else 'The provider diagnostic is shown below.') if diagnostic else 'The report supplies no specific diagnostic reason.'] if has_evidence else ['Only a bounce flag is retained for this email.'],
        'unknown': ['The report does not reveal every server-side check or internal rule. Do not infer additional failures from this category.'] if has_evidence else ['The cause, rejecting system and failure type are not yet known.'],
        'nextSteps': (['The report was recovered but gives no specific reason. Request a provider trace using the original message ID and reported status.'] if category == 'unknown' and evidence.get('bodyChecked') and not diagnostic else actions.get(category, actions['unknown'])),
        'fixability': 'Requires a confirmed correction outside Echo; review does not resend mail or remove recipient holds.',
    }
