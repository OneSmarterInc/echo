"""Bearer opt-out links: public HTTPS in production, localhost only for development."""
import ipaddress
from urllib.parse import urlsplit
from django.conf import settings
from rest_framework.exceptions import ValidationError


def public_origin():
    try:
        origin = settings.PUBLIC_URL.rstrip('/')
        parsed = urlsplit(origin)
        host = parsed.hostname or ''
        parsed.port  # Reject malformed ports before building headers.
        valid = origin == origin.strip() and not any(ord(char) < 32 or ord(char) == 127 for char in origin) and bool(host) and parsed.scheme in ['http', 'https'] and not (parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path)
        if not settings.DEBUG:
            valid = valid and parsed.scheme == 'https' and '.' in host and host != 'localhost' and not host.endswith(('.localhost', '.local'))
            try:
                valid = valid and ipaddress.ip_address(host).is_global
            except ValueError:
                pass
        if not valid:
            raise ValueError()
    except ValueError:
        raise ValidationError('Set PUBLIC_URL to the public HTTPS backend origin before sending campaign emails.') from None
    return origin


def unsubscribe_url(enrollment):
    return f'{public_origin()}/api/unsubscribe/{enrollment.token}/'


def preview_unsubscribe_url(batch, index):
    from django.core import signing
    token = signing.dumps({'batch': str(batch.pk), 'index': index}, salt='echo.preview-unsubscribe')
    return f'{public_origin()}/api/unsubscribe-preview/{token}/'
