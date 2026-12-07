"""Campaign-visible sender identities; SMTP credentials remain mailbox-owned."""
from django.core.validators import validate_email
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.exceptions import ValidationError


def from_address(sender, value=''):
    address = (value or sender.email).strip()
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
    if set(addresses) - selected.keys():
        raise ValidationError('From email must belong to a selected sending mailbox.')
    for identifier, value in addresses.items():
        from_address(selected[identifier], value)
