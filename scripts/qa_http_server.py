"""Start a synthetic local QA API; never load a deployment .env."""
import os
import secrets
from cryptography.fernet import Fernet
os.environ['DJANGO_SECRET_KEY'] = secrets.token_urlsafe(64)
os.environ['ECHO_CREDENTIAL_KEY'] = Fernet.generate_key().decode()
os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings'
import django
django.setup()
from django.core.management import call_command
call_command('migrate', interactive=False, verbosity=0)
if os.environ.get('QA_BROWSER_FIXTURE') == '1':
    import uuid
    from django.contrib.auth import get_user_model
    from mailroom.models import Draft
    user = get_user_model().objects.create_user('browser@example.com', email='browser@example.com', password='synthetic-browser-password', is_staff=True, is_superuser=True)
    Draft.objects.create(owner=user, content={'id': str(uuid.uuid4()), 'name': 'QA saved draft', 'status': 'Draft', 'groupIds': [], 'senderIds': [], 'audience': [], 'steps': [{'subject': 'Hello', 'body': 'QA only', 'delay': 0}], 'excludeRecent': True, 'start': '', 'timezone': 'UTC', 'windowStart': '09:00', 'windowEnd': '17:00', 'weekdays': True, 'interval': 90, 'accepted': 0, 'confirmed': 0, 'bounced': 0, 'replies': 0, 'created': '2026-12-02T00:00:00Z'})
    second = get_user_model().objects.create_user('persistence@example.com', email='persistence@example.com', password='synthetic-browser-password', is_staff=True)
    Draft.objects.create(owner=second, content=Draft.objects.get(owner=user).content)
os.execvp('gunicorn', ['gunicorn', 'config.wsgi:application', '--bind', '0.0.0.0:8000', '--workers', '1', '--access-logfile', '-', '--logger-class', 'config.gunicorn_logging.SafeLogger', '--access-logformat', '%(m)s %(U)s %(s)s %(L)s'])
