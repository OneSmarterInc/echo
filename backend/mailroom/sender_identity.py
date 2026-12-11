"""Campaign-visible sender identities; SMTP credentials remain mailbox-owned."""
from django.core.validators import validate_email
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.exceptions import ValidationError


def from_address(sender, value=''):
    address = value.strip() or getattr(sender, 'from_email', '') or sender.email
    try:
        validate_email(address)
    except DjangoValidationError:
        raise ValidationError('Enter a valid From email address.')
    if any(ord(c) < 32 or ord(c) == 127 for c in address):
        raise ValidationError('Invalid From email address.')
    if address.rsplit('@', 1)[1].lower() != sender.email.rsplit('@', 1)[1].lower():
        raise ValidationError('From email must use the same domain as its sending mailbox.')
    return address


def validate_from_addresses(config, senders):
    selected = {str(sender.pk): sender for sender in senders}
    addresses = config.get('fromEmails', {})
    names = config.get('fromNames', {})
    if set(names) - selected.keys():
        raise ValidationError('Sender name must belong to a selected sending mailbox.')
    for identifier, value in names.items():
        from_name(selected[identifier], value)
    if set(addresses) - selected.keys():
        raise ValidationError('From email must belong to a selected sending mailbox.')
    for identifier, value in addresses.items():
        from_address(selected[identifier], value)


def from_name(sender, value=''):
    name = value.strip() or getattr(sender, 'from_name', '') or sender.name
    if len(name) > 200 or any(ord(c) < 32 or ord(c) == 127 for c in name):
        raise ValidationError('Sender name must be at most 200 characters without line breaks or control characters.')
    return name


def reply_to_address(sender):
    address = getattr(sender, 'reply_to', '').strip()
    if not address:
        return ''
    try:
        validate_email(address)
    except DjangoValidationError:
        raise ValidationError('Enter a valid Reply-To email address.')
    if any(ord(c) < 32 or ord(c) == 127 for c in address):
        raise ValidationError('Invalid Reply-To email address.')
    return address


def apply_sender_identity(sender, data):
    for source, field in [('fromEmail', 'from_email'), ('fromName', 'from_name'), ('replyTo', 'reply_to')]:
        if source in data:
            setattr(sender, field, data[source].strip())
    # Validate the merged record, including changing the authenticated mailbox domain.
    from_address(sender)
    from_name(sender)
    reply_to_address(sender)
