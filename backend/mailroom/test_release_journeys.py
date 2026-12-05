"""Complete local journeys; external mail boundaries are explicitly simulated."""
import smtplib
import uuid
from datetime import timedelta
from email.message import EmailMessage
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from .models import SendReservation, Campaign, Contact, Enrollment, Incoming, Outbound, Sender, Suppression
from .tasks import consume_message, dispatch, send_one
from .transport import decrypt


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class ReleaseJourneys(TestCase):
    def setUp(self):
        cache.clear()
        self.admin = get_user_model().objects.create_user('release@example.com', is_staff=True)
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.smtp = MagicMock()
        self.smtp.send_message.return_value = {}
        self.smtp.has_extn.return_value = True

    def mutate(self, patch_data):
        response = self.client.post('/api/mutate/', {'patch': patch_data}, format='json', HTTP_X_ECHO_COMPACT='1')
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def setup_campaign(self):
        sender_id, group_id, campaign_id = [str(uuid.uuid4()) for _ in range(3)]
        self.mutate({'senders': [{'id': sender_id, 'name': 'Release sender', 'email': 'sender@example.com',
                                 'provider': 'Namecheap', 'host': 'mail.privateemail.com', 'imap': 'mail.privateemail.com',
                                 'port': 465, 'password': 'synthetic-mail-password', 'limit': 10,
                                 'signatureHtml': '<p>Release signature</p>'}]})
        self.sender = Sender.objects.get(pk=sender_id)
        self.assertEqual(decrypt(self.sender.credential), 'synthetic-mail-password')
        inbox = MagicMock()
        inbox.select.return_value = ('OK', [])
        with patch('mailroom.api.smtp', return_value=self.smtp), patch('mailroom.api.imap', return_value=inbox):
            response = self.client.post(f'/api/senders/{sender_id}/test/')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertNotIn('synthetic-mail-password', response.content.decode())
        self.mutate({'groups': [{'id': group_id, 'name': 'Release audience', 'contacts': [
            {'email': 'Person@Example.com', 'name': 'Alex'}, {'email': 'person@example.com', 'name': 'Alex'}]}]})
        self.assertEqual(Contact.objects.count(), 1)
        template = {'id': str(uuid.uuid4()), 'name': 'Release template', 'subject': 'Hello {{first_name}}',
                    'body': 'Plain hello', 'format': 'html', 'html': '<p>Hello {{first_name}}</p>', 'css': 'p { color: red; }'}
        self.mutate({'templates': [template]})
        self.payload = {'id': campaign_id, 'name': 'Release campaign', 'status': 'Running',
                        'groupIds': [group_id], 'senderIds': [sender_id], 'steps': [
                            {k: v for k, v in template.items() if k not in ['id', 'name']},
                            {'subject': 'Follow up', 'body': 'Checking in', 'delay': 1}],
                        'excludeRecent': False, 'timezone': 'UTC', 'start': '',
                        'windowStart': '00:00', 'windowEnd': '23:59', 'weekdays': False, 'interval': 30}
        self.payload['steps'][0]['delay'] = 0
        preview = self.client.post('/api/audience/preview/', self.payload, format='json').json()
        self.assertEqual(preview['count'], 1)
        self.assertEqual(preview['senders'][0]['id'], sender_id)
        self.mutate({'campaigns': [self.payload]})
        self.campaign = Campaign.objects.get(pk=campaign_id)
        from .preparation import prepare_campaign
        prepare_campaign(campaign_id)
        self.assertEqual(Outbound.objects.get().status, 'queued')

    def test_complete_campaign_reply_unsubscribe_and_archive_journey(self):
        self.setup_campaign()
        self.mutate({'campaigns': [{'id': str(self.campaign.pk), 'status': 'Paused'}]})
        with patch('mailroom.tasks.smtp', return_value=self.smtp) as connect:
            send_one(self.sender.pk)
            connect.assert_not_called()
            self.mutate({'campaigns': [{'id': str(self.campaign.pk), 'status': 'Running'}]})
            send_one(self.sender.pk)
        first = Outbound.objects.get(step=0)
        self.assertEqual(first.status, 'accepted')
        self.assertEqual(first.delivery, 'unconfirmed')
        self.assertEqual(Outbound.objects.get(step=1).status, 'queued')
        sent = self.smtp.send_message.call_args.args[0]
        self.assertIn('Release signature', sent.get_body(('html',)).get_content())
        self.assertIn('Alex', sent['Subject'])
        # Template edits cannot change the already launched step content.
        self.assertEqual(first.subject, 'Hello Alex')
        reply = EmailMessage()
        reply['From'], reply['To'] = 'person@example.com', self.sender.email
        reply['Message-ID'], reply['In-Reply-To'] = '<release-reply@example.com>', first.message_id
        reply['Subject'] = 'Re: Hello Alex'
        reply.set_content('Please tell me more')
        consume_message(self.sender, reply.as_bytes())
        consume_message(self.sender, reply.as_bytes())
        self.assertEqual(Incoming.objects.count(), 1)
        self.assertEqual(Outbound.objects.get(step=1).status, 'cancelled')
        state = self.client.get('/api/state/', HTTP_X_ECHO_COMPACT='1').json()
        self.assertEqual(len(state['conversations']), 1)
        enrollment = Enrollment.objects.get()
        reply_id = str(uuid.uuid4())
        url = f'/api/conversations/{enrollment.pk}/reply/'
        for _ in range(2):
            self.assertEqual(self.client.post(url, {'id': reply_id, 'body': 'Here are the details'}, format='json').status_code, 200)
        self.assertEqual(Outbound.objects.filter(is_reply=True).count(), 1)
        Sender.objects.filter(pk=self.sender.pk).update(next_send_at=None)
        # Fast-forward mailbox capacity along with this accelerated send fixture.
        SendReservation.objects.filter(sender=self.sender).update(reserved_at=timezone.now()-timedelta(days=2))
        with patch('mailroom.tasks.smtp', return_value=self.smtp):
            send_one(self.sender.pk)
        self.assertEqual(Outbound.objects.get(pk=reply_id).status, 'accepted')
        self.assertEqual(self.smtp.send_message.call_args.args[0]['In-Reply-To'], reply['Message-ID'])
        export = self.client.get(f'/api/read/campaigns/{self.campaign.pk}/export/')
        self.assertIn(b'person@example.com', b''.join(export.streaming_content))
        optout = f'/api/unsubscribe/{enrollment.token}/'
        self.assertEqual(self.client.get(optout).status_code, 200)
        self.assertFalse(Suppression.objects.exists())
        self.assertEqual(self.client.post(optout).status_code, 200)
        self.assertTrue(Suppression.objects.filter(email=enrollment.email).exists())
        self.assertEqual(self.client.post(url, {'id': str(uuid.uuid4()), 'body': 'Must not send'}, format='json').status_code, 400)
        self.mutate({'campaigns': [{'id': str(self.campaign.pk), 'status': 'Archived'}]})
        self.assertEqual(Enrollment.objects.count(), 1)

    def test_interrupted_submission_is_held_and_never_automatically_retried(self):
        self.setup_campaign()
        Outbound.objects.update(status='sending', attempted_at=timezone.now()-timedelta(minutes=6))
        with patch('mailroom.tasks.send_one.apply_async'), patch('mailroom.preparation.prepare_campaign.apply_async'):
            dispatch()
        self.assertEqual(Outbound.objects.get().status, 'uncertain')
        with patch('mailroom.tasks.smtp') as connect:
            send_one(self.sender.pk)
            connect.assert_not_called()

    def test_smtp_temporary_failure_retries_but_permanent_rejection_suppresses(self):
        self.setup_campaign()
        for code, expected in [(450, 'queued'), (550, 'failed')]:
            with patch('mailroom.tasks.smtp', return_value=self.smtp):
                self.smtp.send_message.side_effect = smtplib.SMTPRecipientsRefused({'person@example.com': (code, b'4.2.0 temporary' if code == 450 else b'5.1.1 unknown user')})
                send_one(self.sender.pk)
            job = Outbound.objects.get()
            self.assertEqual(job.status, expected)
            Outbound.objects.filter(pk=job.pk).update(due_at=timezone.now())
            Sender.objects.filter(pk=self.sender.pk).update(next_send_at=None)
            # Fast-forward mailbox capacity along with this accelerated send fixture.
            SendReservation.objects.filter(sender=self.sender).update(reserved_at=timezone.now()-timedelta(days=2))
        self.assertTrue(Suppression.objects.filter(email='person@example.com').exists())
