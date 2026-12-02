"""Synthetic fixture for qa_recovery.sh; never read deployment configuration."""
import os
from pathlib import Path
import sys

from cryptography.fernet import Fernet, InvalidToken

keyfile = Path('/tmp/echo-qa-recovery-key')
if sys.argv[1] == 'seed':
    keyfile.write_bytes(Fernet.generate_key())
    keyfile.chmod(0o600)
os.environ['ECHO_CREDENTIAL_KEY'] = keyfile.read_text()
os.environ['DJANGO_SECRET_KEY'] = 'synthetic-recovery-session-key-not-for-deployment'
os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings'
import django
django.setup()
from django.contrib.auth import get_user_model
from django.core.management import call_command
from rest_framework.test import APIClient
from mailroom.models import Sender, Group, Contact, Campaign, Enrollment, Outbound, Incoming, Suppression
from mailroom.transport import encrypt, decrypt

mode = sys.argv[1]
if mode == 'seed':
    call_command('migrate', interactive=False, verbosity=0)
    user = get_user_model().objects.create_user('recovery@example.com', password='synthetic-recovery-password', is_staff=True)
    sender = Sender.objects.create(name='Recovery fixture', email='sender@example.invalid', credential=encrypt('synthetic-mail-secret'), host='smtp.ionos.com', imap='imap.ionos.com')
    group = Group.objects.create(owner=user, name='Retained contacts')
    Contact.objects.create(group=group, email='person@example.invalid')
    campaign = Campaign.objects.create(owner=user, name='Paused recovery fixture', status='Paused')
    campaign.senders.add(sender)
    enrollment = Enrollment.objects.create(campaign=campaign, sender=sender, email='person@example.invalid', stopped=True)
    from django.utils import timezone
    Outbound.objects.create(enrollment=enrollment, message_id='<recovery@example.invalid>', subject='History', body='Retained outgoing', status='accepted', due_at=timezone.now(), sent_at=timezone.now())
    Incoming.objects.create(enrollment=enrollment, message_id='<reply@example.invalid>', body='Retained incoming')
    Suppression.objects.create(email=enrollment.email, reason='Unsubscribed')
    print('PASS: synthetic recovery fixture created; no mail workers or provider connections.')
elif mode == 'verify':
    assert os.environ['POSTGRES_DB'] == 'qa_restored'
    for model in [Sender, Group, Contact, Campaign, Enrollment, Outbound, Incoming, Suppression]:
        assert model.objects.count() == 1, model.__name__
    assert decrypt(Sender.objects.get().credential) == 'synthetic-mail-secret'
    try:
        Fernet(Fernet.generate_key()).decrypt(Sender.objects.get().credential.encode())
    except InvalidToken:
        pass
    else:
        raise AssertionError('A wrong encryption key unexpectedly worked')
    assert Campaign.objects.get().status == 'Paused'
    assert Enrollment.objects.get().stopped
    assert Outbound.objects.get().status == 'accepted'
    assert Incoming.objects.get().body == 'Retained incoming'
    assert not Outbound.objects.filter(status__in=['queued', 'sending']).exists()
    user = get_user_model().objects.get(username='recovery@example.com')
    assert user.check_password('synthetic-recovery-password')
    client = APIClient()
    client.force_authenticate(user)
    response = client.get('/api/state/', HTTP_X_ECHO_COMPACT='1')
    assert response.status_code == 200, response.status_code
    assert response.json()['metrics']['sent'] == 1
    assert len(response.json()['conversations']) == 1
    assert b'synthetic-mail-secret' not in response.content
    print('PASS: pg_dump/restore retained ownership, history, opt-out, password and encrypted mailbox credential; wrong key rejected.')
else:
    client = APIClient()
    response = client.post('/api/login/', {'email': 'recovery@example.com', 'password': 'synthetic-recovery-password'}, format='json')
    expected = 503 if mode == 'outage' else 200
    assert response.status_code == expected, (mode, response.status_code)
    assert b'synthetic-recovery-password' not in response.content
    print(f'PASS: real Redis {mode} login returned {expected}.')
