"""Signed per-message image-load signals. No recipient identity or IP is recorded."""
import base64
import uuid
import ipaddress
from urllib.parse import urlsplit
from django.conf import settings
from django.core import signing
from django.http import HttpResponse
from django.utils import timezone
from django.views.decorators.http import require_safe
from .models import Outbound

# GIF89a, one transparent pixel. The response is identical for unknown tokens.
PIXEL = base64.b64decode('R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7')
SALT = 'echo.image-load.v1'


def validate_tracking_origin():
    from rest_framework.exceptions import ValidationError
    try:
        url = urlsplit(settings.TRACKING_PUBLIC_URL)
        host = url.hostname or ''
        valid = bool(host) and url.scheme in ['http', 'https'] and not (url.username or url.password or url.query or url.fragment or url.path)
        if not settings.DEBUG:
            valid = valid and url.scheme == 'https' and '.' in host and not host.endswith(('.localhost', '.local')) and host != 'localhost'
            try:
                valid = valid and ipaddress.ip_address(host).is_global
            except ValueError:
                pass
    except ValueError:
        valid = False
    if not valid:
        raise ValidationError('Set ECHO_TRACKING_PUBLIC_URL to the public HTTPS backend origin. HTTP localhost is supported only in development.')


def pixel_url(identifier):
    validate_tracking_origin()
    token = signing.Signer(salt=SALT).sign(str(identifier))
    return f'{settings.TRACKING_PUBLIC_URL}/api/tracking/pixel/{token}.gif'


@require_safe
def pixel(request, token):
    if request.method == 'GET' and len(token) <= 200:
        try:
            identifier = uuid.UUID(signing.Signer(salt=SALT).unsign(token))
        except (signing.BadSignature, ValueError):
            identifier = None
        if identifier:
            Outbound.objects.filter(
                pk=identifier, image_tracking=True, is_reply=False,
                status__in=['sending', 'accepted', 'uncertain'], first_image_load_at__isnull=True,
            ).update(first_image_load_at=timezone.now())
    response = HttpResponse(PIXEL, content_type='image/gif')
    response['Cache-Control'] = 'private, no-store, no-cache, max-age=0, must-revalidate'
    response['Pragma'] = 'no-cache'
    response['Expires'] = '0'
    response['Referrer-Policy'] = 'no-referrer'
    response['X-Content-Type-Options'] = 'nosniff'
    response['X-Robots-Tag'] = 'noindex, nofollow'
    return response
