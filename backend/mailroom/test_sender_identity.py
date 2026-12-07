from copy import deepcopy
from datetime import timedelta
from email.message import EmailMessage
from unittest.mock import MagicMock, patch
import uuid
from django.test import TestCase
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from .tests import MailroomTests
from .models import Outbound, Enrollment, Incoming, CampaignTestBatch, SendReservation
from .services import launch
from .tasks import send_one, dispatch, consume_message
from .transport import build_message
from .campaign_editing import revise_campaign
from .sequence_tests import send_test_message
from .sender_identity import from_address


class SenderIdentityTests(TestCase):
    setUp = MailroomTests.setUp

    def launch_alias(self):
        self.campaign.config['fromEmails'] = {str(self.sender.pk): 'alex@example.com'}
        self.campaign.save()
        launch(self.campaign, self.admin)
        return Outbound.objects.get()

    def test_header_alias_keeps_smtp_envelope_and_reply_route(self):
        job = self.launch_alias()
        client = MagicMock()
        client.send_message.return_value = {}
        with patch('mailroom.tasks.smtp', return_value=client):
            send_one(self.sender.pk)
        message = client.send_message.call_args.args[0]
        self.assertIn('alex@example.com', message['From'])
        self.assertIn(self.sender.email, message['Reply-To'])
        self.assertEqual(client.send_message.call_args.kwargs['from_addr'], self.sender.email)
        reply = EmailMessage()
        reply['From'] = job.enrollment.email
        reply['To'] = self.sender.email
        reply['Message-ID'] = '<alias-reply@example.com>'
        reply['In-Reply-To'] = job.message_id
        reply.set_content('Thanks')
        consume_message(self.sender, reply.as_bytes())
        self.assertEqual(Incoming.objects.count(), 1)
        job.is_reply = True
        self.assertIn('alex@example.com', build_message(job)['From'])

    def test_edit_changes_unsent_identity_but_preserves_started_conversations(self):
        job = self.launch_alias()
        self.campaign.status = 'Paused'
        self.campaign.save()
        config = deepcopy(self.campaign.config)
        config['fromEmails'][str(self.sender.pk)] = 'jane@example.com'
        revise_campaign(self.campaign, config, self.campaign.name)
        self.assertEqual(Enrollment.objects.get().from_email, 'jane@example.com')
        Outbound.objects.filter(pk=job.pk).update(status='accepted', sent_at=timezone.now())
        config = deepcopy(config)
        config['fromEmails'][str(self.sender.pk)] = 'new@example.com'
        revise_campaign(self.campaign, config, self.campaign.name)
        self.assertEqual(Enrollment.objects.get().from_email, 'jane@example.com')
        self.assertEqual(Outbound.objects.get(step=1).enrollment.from_email, 'jane@example.com')

    def test_reject_foreign_domain_and_header_injection(self):
        for address in ['alex@other.com', 'alex@example.com\r\nBcc: x@example.com']:
            with self.assertRaises(ValidationError):
                from_address(self.sender, address)
        data = {**self.config, 'id': str(uuid.uuid4()), 'name': 'Alias', 'status': 'Draft', 'senderIds': [str(self.sender.pk)], 'fromEmails': {str(self.sender.pk): 'alex@other.com'}}
        response = self.client.post('/api/mutate/', {'patch': {'campaigns': [data]}}, format='json')
        self.assertEqual(response.status_code, 400)

    def test_default_and_test_sequence_identity(self):
        self.assertEqual(from_address(self.sender), self.sender.email)
        response = self.client.post('/api/campaign-tests/', {'requestId': str(uuid.uuid4()), 'senderId': str(self.sender.pk), 'fromEmail': 'alex@example.com', 'emails': ['test@example.com'], 'steps': self.config['steps']}, format='json')
        self.assertEqual(response.status_code, 202)
        client = MagicMock()
        client.send_message.return_value = {}
        with patch('mailroom.sequence_tests.smtp', return_value=client):
            send_test_message(CampaignTestBatch.objects.get().pk)
        self.assertIn('alex@example.com', client.send_message.call_args.args[0]['From'])
        self.assertEqual(client.send_message.call_args.kwargs['from_addr'], self.sender.email)

    def test_restart_dispatch_resumes_remaining_job_without_replaying_first(self):
        self.launch_alias()
        client = MagicMock()
        client.send_message.return_value = {}
        with patch('mailroom.tasks.smtp', return_value=client):
            send_one(self.sender.pk)
        original = Outbound.objects.get(step=0)
        Outbound.objects.filter(step=1).update(due_at=timezone.now())
        SendReservation.objects.update(reserved_at=timezone.now()-timedelta(days=2))
        type(self.sender).objects.filter(pk=self.sender.pk).update(next_send_at=None)
        # A fresh dispatcher discovers the durable queue without old broker tasks.
        with patch('mailroom.tasks.send_one.apply_async') as enqueue:
            dispatch()
            enqueue.assert_any_call(args=[str(self.sender.pk)], expires=30)
        with patch('mailroom.tasks.smtp', return_value=client):
            send_one(self.sender.pk)
        self.assertEqual(client.send_message.call_count, 2)
        original.refresh_from_db()
        self.assertEqual(original.status, 'accepted')
        self.assertEqual(Outbound.objects.filter(status='accepted').count(), 2)

    def test_restart_preserves_pause_and_holds_ambiguous_submission(self):
        job = self.launch_alias()
        Outbound.objects.filter(pk=job.pk).update(status='sending', attempted_at=timezone.now()-timedelta(minutes=6))
        with patch('mailroom.tasks.send_one.apply_async'):
            dispatch()
        job.refresh_from_db()
        self.assertEqual(job.status, 'uncertain')
        with patch('mailroom.tasks.smtp') as connect:
            send_one(self.sender.pk)
            connect.assert_not_called()
        self.campaign.status = 'Paused'
        self.campaign.save()
        Outbound.objects.filter(pk=job.pk).update(status='queued')
        with patch('mailroom.tasks.send_one.apply_async'):
            dispatch()
        with patch('mailroom.tasks.smtp') as connect:
            send_one(self.sender.pk)
            connect.assert_not_called()
        self.campaign.refresh_from_db()
        self.assertEqual(self.campaign.status, 'Paused')

    def test_display_name_overrides_and_blank_defaults(self):
        from .sender_identity import from_name
        self.campaign.config['fromNames'] = {str(self.sender.pk): 'Akshay Kumar'}
        job = self.launch_alias()
        self.assertEqual(build_message(job)['From'], 'Akshay Kumar <alex@example.com>')
        job.is_reply = True
        self.assertEqual(build_message(job)['From'], 'Akshay Kumar <alex@example.com>')
        self.assertEqual(from_name(self.sender, '   '), self.sender.name)
        self.assertEqual(from_address(self.sender, '   '), self.sender.email)
        job.enrollment.from_name = ''
        job.enrollment.from_email = ''
        self.assertEqual(build_message(job)['From'], 'Sender <sender@example.com>')
        with self.assertRaises(ValidationError):
            from_name(self.sender, 'Akshay\r\nBcc: other@example.com')

    def test_sender_name_snapshot_survives_campaign_edit(self):
        self.campaign.config['fromNames'] = {str(self.sender.pk): 'Akshay Kumar'}
        job = self.launch_alias()
        Outbound.objects.filter(pk=job.pk).update(status='accepted', sent_at=timezone.now())
        self.campaign.status = 'Paused'
        self.campaign.save()
        config = deepcopy(self.campaign.config)
        config['fromNames'][str(self.sender.pk)] = 'Different name'
        revise_campaign(self.campaign, config, self.campaign.name)
        self.assertEqual(Enrollment.objects.get().from_name, 'Akshay Kumar')
        self.assertEqual(build_message(Outbound.objects.get(step=1))['From'], 'Akshay Kumar <alex@example.com>')

    def test_test_send_uses_name_and_email_defaults_independently(self):
        response = self.client.post('/api/campaign-tests/', {'requestId': str(uuid.uuid4()), 'senderId': str(self.sender.pk), 'fromEmail': '', 'fromName': 'Akshay Kumar', 'emails': ['test@example.com'], 'steps': self.config['steps']}, format='json')
        self.assertEqual(response.status_code, 202)
        client = MagicMock()
        client.send_message.return_value = {}
        with patch('mailroom.sequence_tests.smtp', return_value=client):
            send_test_message(CampaignTestBatch.objects.get().pk)
        self.assertEqual(client.send_message.call_args.args[0]['From'], 'Akshay Kumar <sender@example.com>')
