import json
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import send_mail
from django.core.validators import validate_email
from django.core.serializers.json import DjangoJSONEncoder
from django.db import DatabaseError


def send_operations_alert(report):
    recipients = set(settings.ALERT_RECIPIENTS)
    try:
        recipients.update(get_user_model().objects.filter(is_staff=True, is_active=True, alert_preference__receive_alerts=True).values_list('email', flat=True))
    except DatabaseError:
        pass  # The configured fallback must work even during database outages.
    if not recipients or not settings.DEFAULT_FROM_EMAIL or not settings.EMAIL_HOST:
        raise ValueError('Configure alert SMTP, sender, and at least one recipient before enabling monitoring.')
    for address in recipients | {settings.DEFAULT_FROM_EMAIL}:
        validate_email(address)
    sent = send_mail('Echo operational alert: action required', json.dumps(report, indent=2, cls=DjangoJSONEncoder), settings.DEFAULT_FROM_EMAIL, sorted(recipients), fail_silently=False)
    if sent != 1:
        raise ValueError('Alert delivery was not accepted by the configured email backend.')
