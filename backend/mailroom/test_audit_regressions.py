"""OPS-101 and QA-101 through QA-104 regression coverage; no external mail."""
import uuid
from unittest.mock import patch

from django.test import TestCase, SimpleTestCase
from rest_framework.exceptions import ValidationError
from . import tests as fixtures
from .campaign_states import validate_transition
from .models import Campaign, Contact, Outbound
from .services import launch
from .tasks import send_one


class TransitionMatrixTests(SimpleTestCase):
    def test_every_transition(self):
        states = ['Draft', 'Running', 'Scheduled', 'Paused', 'Completed', 'Archived']
        expected = {
            'Draft': set(),
            'Running': {'Running', 'Scheduled', 'Paused', 'Archived'},
            'Scheduled': {'Running', 'Scheduled', 'Paused', 'Archived'},
            'Paused': {'Running', 'Scheduled', 'Paused', 'Archived'},
            'Completed': {'Completed', 'Archived'},
            'Archived': {'Archived'},
        }
        for launched in [False, True]:
            for previous in states:
                for target in states:
                    with self.subTest(launched=launched, previous=previous, target=target):
                        allowed = expected[previous] if launched else ({'Draft', 'Running', 'Scheduled'} if previous == 'Draft' else set())
                        if target in allowed:
                            validate_transition(previous, target, launched)
                        else:
                            with self.assertRaises(ValidationError):
                                validate_transition(previous, target, launched)


class AuditRegressions(TestCase):
    setUp = fixtures.MailroomTests.setUp

    def mutate(self, collection, row):
        return self.client.post('/api/mutate/', {'patch': {collection: [row]}}, format='json')

    def test_new_paused_or_archived_campaign_rejected_without_persistence(self):
        for status in ['Paused', 'Archived', 'Completed']:
            identifier = str(uuid.uuid4())
            response = self.mutate('campaigns', {**self.config, 'id': identifier, 'name': 'Invalid', 'status': status, 'senderIds': [str(self.sender.pk)]})
            self.assertEqual(response.status_code, 400, response.content)
            self.assertFalse(Campaign.objects.filter(pk=identifier).exists())

    def test_legacy_paused_without_enrollment_requires_review(self):
        self.campaign.status = 'Paused'
        self.campaign.save()
        response = self.mutate('campaigns', {'id': str(self.campaign.pk), 'status': 'Running'})
        self.assertEqual(response.status_code, 400, response.content)
        self.assertFalse(self.campaign.enrollments.exists())
        self.assertFalse(Outbound.objects.filter(enrollment__campaign=self.campaign).exists())

    def test_unlaunched_status_cannot_skip_sender_checks(self):
        self.campaign.status = 'Draft'
        self.campaign.save()
        self.sender.status = 'Paused'
        self.sender.save()
        response = self.mutate('campaigns', {'id': str(self.campaign.pk), 'status': 'Running'})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self.campaign.enrollments.exists())

    def test_partial_account_preserves_role_active_and_assignments(self):
        self.admin.is_superuser = True
        self.admin.save()
        self.other.is_staff = True
        self.other.is_active = False
        self.other.save()
        self.other.senders.add(self.sender)
        response = self.mutate('accounts', {'id': str(self.other.pk), 'email': self.other.email, 'name': 'Updated'})
        self.assertEqual(response.status_code, 200, response.content)
        self.other.refresh_from_db()
        self.assertTrue(self.other.is_staff)
        self.assertFalse(self.other.is_active)
        self.assertTrue(self.other.senders.filter(pk=self.sender.pk).exists())
        response = self.mutate('accounts', {'id': str(self.other.pk), 'email': self.other.email, 'role': 'User', 'active': True, 'senderIds': []})
        self.assertEqual(response.status_code, 200, response.content)
        self.other.refresh_from_db()
        self.assertFalse(self.other.is_staff)
        self.assertTrue(self.other.is_active)
        self.assertFalse(self.other.senders.exists())

    def test_new_account_requires_role(self):
        response = self.mutate('accounts', {'email': 'new@example.com', 'password': 'a-good-test-password-654321'})
        self.assertEqual(response.status_code, 400)

    def test_partial_sender_keeps_signature_connection_and_port(self):
        self.sender.signature_html, self.sender.signature_css = '<p>Signature</p>', 'p {color: red}'
        self.sender.port = 587
        self.sender.save()
        response = self.mutate('senders', {'id': str(self.sender.pk), 'limit': 12})
        self.assertEqual(response.status_code, 200, response.content)
        self.sender.refresh_from_db()
        self.assertEqual(self.sender.signature_html, '<p>Signature</p>')
        self.assertEqual(self.sender.signature_css, 'p {color: red}')
        self.assertEqual(self.sender.port, 587)
        self.assertEqual(self.sender.status, 'Ready')
        response = self.mutate('senders', {'id': str(self.sender.pk), 'signatureHtml': '', 'signatureCss': ''})
        self.assertEqual(response.status_code, 200, response.content)
        self.sender.refresh_from_db()
        self.assertEqual(self.sender.signature_html, '')
        self.assertEqual(self.sender.signature_css, '')

    def test_import_cleans_controls_and_legacy_merge_is_safe(self):
        response = self.mutate('groups', {'id': str(self.group.pk), 'name': self.group.name, 'contacts': [{'email': 'recipient@example.com', 'name': 'Alex\nSmith', 'company': 'One\r\nSmarter\x01'}]})
        self.assertEqual(response.status_code, 200, response.content)
        contact = Contact.objects.get(group=self.group)
        self.assertEqual(contact.name, 'Alex Smith')
        self.assertEqual(contact.company, 'One Smarter')
        contact.name = 'Alex\nSmith'
        contact.save()
        launch(self.campaign, self.admin)
        self.assertEqual(Outbound.objects.get().subject, 'Hi Alex')

    def test_build_failure_is_permanent_without_smtp_or_retry(self):
        launch(self.campaign, self.admin)
        with patch('mailroom.tasks.build_message', side_effect=ValueError('invalid header')), patch('mailroom.tasks.smtp') as smtp:
            send_one(self.sender.pk)
            send_one(self.sender.pk)
            smtp.assert_not_called()
        job = Outbound.objects.get()
        self.assertEqual(job.status, 'failed')
        self.assertEqual(job.attempts, 1)
        self.assertIn('Message build failed', job.error)
        self.assertNotIn('Connection failed', job.error)

    def test_account_name_and_sender_assignment_explicit_values(self):
        self.other.first_name = 'Keep me'
        self.other.save()
        base = {'id': str(self.other.pk), 'email': self.other.email}
        self.assertEqual(self.mutate('accounts', base).status_code, 200)
        self.other.refresh_from_db()
        self.assertEqual(self.other.first_name, 'Keep me')
        self.assertEqual(self.mutate('accounts', {**base, 'name': '', 'senderIds': [str(self.sender.pk)]}).status_code, 200)
        self.other.refresh_from_db()
        self.assertEqual(self.other.first_name, '')
        self.assertTrue(self.other.senders.filter(pk=self.sender.pk).exists())

    def test_partial_account_cannot_remove_last_admin(self):
        self.admin.is_superuser = True
        self.admin.save()
        base = {'id': str(self.admin.pk), 'email': self.admin.email}
        for patch in [{'role': 'User'}, {'active': False}]:
            self.assertEqual(self.mutate('accounts', {**base, **patch}).status_code, 400)
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active and self.admin.is_staff)

    def test_completed_campaign_cannot_resume_or_pause(self):
        launch(self.campaign, self.admin)
        self.campaign.status = 'Completed'
        self.campaign.save()
        for status in ['Running', 'Scheduled', 'Paused']:
            response = self.mutate('campaigns', {'id': str(self.campaign.pk), 'status': status})
            self.assertEqual(response.status_code, 400)
        self.assertEqual(self.mutate('campaigns', {'id': str(self.campaign.pk), 'status': 'Archived'}).status_code, 200)
