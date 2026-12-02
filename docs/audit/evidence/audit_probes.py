"""Isolated audit reproductions. Never connects to mail providers or existing DBs.

Run from repository root: .venv/Scripts/python docs/audit/evidence/audit_probes.py
These tests assert the observed defects, not the desired fixed behavior.
"""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from datetime import timedelta
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'backend'))
from cryptography.fernet import Fernet
os.environ.update(DJANGO_SETTINGS_MODULE='config.settings', ECHO_TESTING='1', ALLOWED_HOSTS='testserver',
                  DJANGO_SECRET_KEY=Fernet.generate_key().decode(),
                  ECHO_CREDENTIAL_KEY=Fernet.generate_key().decode())
import django
django.setup()
from django.test.utils import setup_databases, teardown_databases
from django.utils import timezone
from django.core.cache import cache
from mailroom.tests import MailroomTests
from mailroom.models import Campaign, Enrollment, Outbound, Sender, Suppression
from mailroom.tasks import send_one
from mailroom.api import LoginThrottle
from rest_framework.test import APIRequestFactory
from rest_framework.request import Request


class AuditProbes(MailroomTests):
    def test_probe_starvation(self):
        self.campaign.status = 'Paused'
        self.campaign.save()
        enrollment = Enrollment.objects.create(campaign=self.campaign, sender=self.sender,
                                                email='paused@example.com')
        now = timezone.now()
        Outbound.objects.bulk_create([
            Outbound(enrollment=enrollment, step=i, message_id=f'<paused-{i}@example.com>',
                     due_at=now-timedelta(hours=1), subject='Paused', body='Paused')
            for i in range(100)
        ])
        active = Campaign.objects.create(owner=self.admin, name='Active', status='Running', config=self.config)
        target = Enrollment.objects.create(campaign=active, sender=self.sender, email='active@example.com')
        job = Outbound.objects.create(enrollment=target, message_id='<active@example.com>',
                                      due_at=now, subject='Active', body='Active')
        with patch('mailroom.tasks.smtp') as connect:
            send_one(self.sender.id)
            connect.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.status, 'queued')

    def test_probe_nested_input_raises_attribute_error(self):
        data = {**self.config, 'id': str(uuid.uuid4()), 'name': 'Invalid',
                'status': 'Draft', 'senderIds': [str(self.sender.id)],
                'steps': [{'subject': 123, 'body': 'Hello'}]}
        with self.assertRaises(AttributeError):
            self.client.post('/api/mutate/', {'patch': {'campaigns': [data]}}, format='json')

    def test_probe_global_suppression_visible_and_writable(self):
        Suppression.objects.create(email='private-contact@example.com', reason='Internal reason')
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get('/api/state/').json()['suppression'][0]['email'],
                         'private-contact@example.com')
        response = self.client.post('/api/mutate/', {'patch': {'suppression': [
            {'email': 'recipient@example.com', 'reason': 'User block'}]}}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(Suppression.objects.filter(email='recipient@example.com').exists())

    def test_probe_authenticated_login_not_throttled(self):
        request = Request(APIRequestFactory().post('/api/login/'))
        request.user = self.other
        for _ in range(15):
            self.assertTrue(LoginThrottle().allow_request(request, None))

    def test_probe_owner_revoked_during_connect_still_sends(self):
        job = self.enroll()
        with patch('mailroom.tasks.smtp') as connect:
            client = connect.return_value
            client.send_message.return_value = {}
            def revoke(_sender):
                type(self.admin).objects.filter(pk=self.admin.pk).update(is_active=False)
                return client
            connect.side_effect = revoke
            send_one(self.sender.id)
            client.send_message.assert_called_once()
        job.refresh_from_db()
        self.assertEqual(job.status, 'accepted')

    def test_probe_recent_history_absent_from_snapshot(self):
        job = self.enroll()
        job.status = 'accepted'
        job.sent_at = timezone.now()
        job.save()
        contact = self.client.get('/api/state/').json()['groups'][0]['contacts'][0]
        self.assertNotIn('lastContact', contact)


if __name__ == '__main__':
    old = setup_databases(verbosity=0, interactive=False)
    try:
        names = [name for name in dir(AuditProbes) if name.startswith('test_probe_')]
        result = unittest.TextTestRunner(verbosity=2).run(
            unittest.TestSuite(AuditProbes(name) for name in names))
    finally:
        teardown_databases(old, verbosity=0)
    sys.exit(not result.wasSuccessful())
