import hashlib
import uuid
from datetime import timedelta
from unittest.mock import patch
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from .tests import MailroomTests
from .models import APIKey, Outbound, CampaignTestBatch
from .sender_identity import apply_sender_identity, from_address, from_name
from .services import launch
from .transport import build_message
from .sequence_tests import send_test_message


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class SenderDefaultsTests(TestCase):
    setUp = MailroomTests.setUp

    def configure(self):
        apply_sender_identity(self.sender, {'fromEmail': 'sales@example.com', 'fromName': 'Pete Hager', 'replyTo': 'care@other.example'})
        self.sender.save()

    def test_portal_save_roundtrip_and_clear(self):
        values = {'id': str(self.sender.pk), 'fromEmail': 'sales@example.com', 'fromName': 'Pete Hager', 'replyTo': 'care@other.example'}
        response = self.client.post('/api/mutate/', {'patch': {'senders': [values]}}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        row = response.json()['senders'][0]
        for field in values:
            self.assertEqual(row[field], values[field])
        response = self.client.post('/api/mutate/', {'patch': {'senders': [{'id': str(self.sender.pk), 'fromEmail': '', 'fromName': '', 'replyTo': ''}]}}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.sender.refresh_from_db()
        self.assertEqual(from_address(self.sender), self.sender.email)
        self.assertEqual(from_name(self.sender), self.sender.name)

    def test_headers_use_defaults_and_campaign_overrides(self):
        self.configure()
        launch(self.campaign, self.admin)
        job = Outbound.objects.get()
        msg = build_message(job)
        self.assertEqual(str(msg['From']), 'Pete Hager <sales@example.com>')
        self.assertEqual(str(msg['Reply-To']), 'care@other.example')
        job.enrollment.from_email = 'campaign@example.com'
        job.enrollment.from_name = 'Campaign Team'
        self.assertEqual(str(build_message(job)['From']), 'Campaign Team <campaign@example.com>')
        self.assertEqual(self.sender.email, 'sender@example.com')

    @patch('mailroom.sequence_tests.smtp')
    def test_test_mail_uses_defaults_without_changing_envelope(self, connect):
        self.configure()
        response = self.client.post('/api/campaign-tests/', {'requestId': str(uuid.uuid4()), 'senderId': str(self.sender.pk), 'emails': ['test@example.com'], 'steps': self.config['steps']}, format='json')
        self.assertEqual(response.status_code, 202, response.content)
        connect.return_value.send_message.return_value = {}
        send_test_message(CampaignTestBatch.objects.get().pk)
        message = connect.return_value.send_message.call_args.args[0]
        self.assertEqual(str(message['Reply-To']), 'care@other.example')
        self.assertIn('Pete Hager', str(message['From']))
        self.assertEqual(connect.return_value.send_message.call_args.kwargs['from_addr'], self.sender.email)

    def test_reject_invalid_alias_and_header_injection(self):
        for values in [{'fromEmail': 'wrong@foreign.example'}, {'fromName': 'Pete\r\nBcc: bad@example.com'}, {'replyTo': 'care@example.com\r\nBcc: bad@example.com'}]:
            self.sender.refresh_from_db()
            with self.assertRaises(ValidationError):
                apply_sender_identity(self.sender, values)
        self.configure()
        response = self.client.post('/api/mutate/', {'patch': {'senders': [{'id': str(self.sender.pk), 'email': 'new@foreign.example'}]}}, format='json')
        self.assertEqual(response.status_code, 400)

    def test_api_save_read_and_identity_is_part_of_edit_token(self):
        before = self.client.get('/api/state/').json()['revisions']['senders:' + str(self.sender.pk)]
        self.sender.created_by = self.admin
        self.sender.save(update_fields=['created_by'])
        secret = 'echo_test_sender_defaults.secret'
        APIKey.objects.create(owner=self.admin, name='Test', prefix=secret.split('.')[0], digest=hashlib.sha256(secret.encode()).hexdigest(), scopes=['senders:write', 'senders:read'], expires_at=timezone.now()+timedelta(days=1))
        self.client.force_authenticate(None)
        self.client.credentials(HTTP_AUTHORIZATION='Bearer ' + secret)
        with override_settings(MAIL_HOST_ALLOWLIST=['smtp.ionos.com', 'imap.ionos.com']):
            response = self.client.patch(f'/api/v1/senders/{self.sender.pk}/', {'fromEmail': 'sales@example.com', 'fromName': 'Pete Hager', 'replyTo': 'care@other.example'}, format='json', HTTP_IDEMPOTENCY_KEY='sender-defaults-001')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['replyTo'], 'care@other.example')
        self.assertEqual(response.json()['fromName'], 'Pete Hager')
        self.client.credentials()
        self.client.force_authenticate(self.admin)
        after = self.client.get('/api/state/').json()['revisions']['senders:' + str(self.sender.pk)]
        self.assertNotEqual(before, after)
