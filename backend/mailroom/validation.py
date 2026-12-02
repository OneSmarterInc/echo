"""Validate nested write shapes before acquiring database locks."""
from rest_framework.exceptions import ValidationError


def validate_record(data):
    strings = {
        'id': 255, 'name': 200, 'email': 254, 'company': 200,
        'description': 300, 'subject': 998, 'body': 100000,
        'html': 200000, 'css': 50000, 'password': 4096,
        'host': 253, 'imap': 253, 'provider': 80, 'role': 20,
        'status': 30, 'format': 20, 'accent': 80, 'background': 80,
        'signatureHtml': 50000, 'signatureCss': 20000, 'reason': 100,
    }
    if not isinstance(data, dict):
        raise ValidationError('Each record must be an object.')
    for key, maximum in strings.items():
        if key in data and (not isinstance(data[key], str) or len(data[key]) > maximum):
            raise ValidationError({key: f'Expected text up to {maximum} characters.'})
    for key in ['active', 'unread', 'archived', 'weekdays', 'excludeRecent']:
        if key in data and not isinstance(data[key], bool):
            raise ValidationError({key: 'Expected true or false.'})
    for key in ['senderIds', 'groupIds']:
        if key in data and (not isinstance(data[key], list) or len(data[key]) > 1000 or
                            any(not isinstance(item, str) for item in data[key])):
            raise ValidationError({key: 'Expected a list of record identifiers.'})
    for key, maximum in [('contacts', 50000), ('steps', 20)]:
        if key in data:
            if not isinstance(data[key], list) or len(data[key]) > maximum:
                raise ValidationError({key: f'Expected at most {maximum} records.'})
            for item in data[key]:
                validate_record(item)
    if 'role' in data and data['role'] not in ['Admin', 'User']:
        raise ValidationError({'role': 'Choose Admin or User.'})
    if 'format' in data and data['format'] not in ['html', 'text']:
        raise ValidationError({'format': 'Choose html or text.'})
