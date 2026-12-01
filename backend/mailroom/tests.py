import uuid
from datetime import timedelta
from email.message import EmailMessage
from unittest.mock import patch, MagicMock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from django.core.cache import cache
from rest_framework.test import APIClient
from .models import Sender, Group, Contact, Campaign, Enrollment, Outbound, Incoming, Suppression
from .services import launch, allowed_time
from .tasks import send_one, consume_message
from .transport import encrypt, decrypt, render_html, validate_host


class MailroomTests(TestCase):
    def setUp(self):
        cache.clear()
        self.admin = get_user_model().objects.create_user('admin@example.com', email='admin@example.com', password='test-password-long', is_staff=True)
        self.other = get_user_model().objects.create_user('other@example.com', email='other@example.com', password='test-password-long')
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.sender = Sender.objects.create(name='Sender', email='sender@example.com', host='smtp.ionos.com', imap='imap.ionos.com', credential=encrypt('mailbox-secret'), status='Ready')
        self.group = Group.objects.create(owner=self.admin, name='People')
        Contact.objects.create(group=self.group, email='recipient@example.com', name='Alex')
        self.config = {'groupIds': [str(self.group.id)], 'steps': [{'subject': 'Hi {{first_name}}', 'body': 'Hello {{first_name}}', 'delay': 0}, {'subject': 'Following up', 'body': 'Hello again', 'delay': 3}], 'timezone': 'UTC', 'windowStart': '00:00', 'windowEnd': '23:59', 'weekdays': False, 'interval': 90, 'excludeRecent': False, 'start': ''}
        self.campaign = Campaign.objects.create(owner=self.admin, name='Campaign', status='Running', config=self.config)
        self.campaign.senders.add(self.sender)

    def enroll(self):
        launch(self.campaign, self.admin)
        return Outbound.objects.get()

    def test_credentials_encrypted_and_omitted(self):
        self.assertNotIn('mailbox-secret', self.sender.credential)
        self.assertEqual(decrypt(self.sender.credential), 'mailbox-secret')
        result = self.client.get('/api/state/')
        self.assertEqual(result.status_code, 200)
        self.assertNotIn('credential', result.json()['senders'][0])
        self.assertNotIn('mailbox-secret', str(result.json()))

    def test_unauthenticated_denied(self):
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get('/api/state/').status_code, 403)

    def test_user_scope_and_admin_denial(self):
        self.client.force_authenticate(self.other)
        state = self.client.get('/api/state/').json()
        self.assertEqual(state['campaigns'], [])
        self.assertEqual(state['groups'], [])
        result = self.client.post('/api/mutate/', {'patch': {'senders': [{'id': str(self.sender.id)}]}}, format='json')
        self.assertEqual(result.status_code, 403)

    def test_cannot_forge_connection_status(self):
        data = self.client.get('/api/state/').json()['senders'][0]
        self.sender.status = 'Not connected'
        self.sender.save()
        result = self.client.post('/api/mutate/', {'patch': {'senders': [data]}}, format='json')
        self.assertEqual(result.status_code, 400)

    def test_launch_suppression_and_deduplication(self):
        group = Group.objects.create(owner=self.admin, name='Duplicate')
        Contact.objects.create(group=group, email='recipient@example.com')
        Contact.objects.create(group=group, email='blocked@example.com')
        Suppression.objects.create(email='blocked@example.com', reason='Unsubscribed')
        self.campaign.config['groupIds'].append(str(group.id))
        self.campaign.save()
        self.enroll()
        self.assertEqual(Enrollment.objects.count(), 1)
        self.assertEqual(Outbound.objects.get().subject, 'Hi Alex')

    @patch('mailroom.tasks.smtp')
    def test_sending_accepts_and_schedules_followup(self, connect):
        connect.return_value.send_message.return_value = {}
        job = self.enroll()
        send_one(self.sender.id)
        job.refresh_from_db()
        self.assertEqual(job.status, 'accepted')
        followup = Outbound.objects.get(step=1)
        self.assertGreater(followup.due_at, timezone.now()+timedelta(days=2))
        send_one(self.sender.id)
        self.assertEqual(connect.call_count, 1)

    @patch('mailroom.tasks.smtp')
    def test_uncertain_submission_never_retried(self, connect):
        connect.return_value.send_message.side_effect = OSError('Dropped after DATA')
        job = self.enroll()
        send_one(self.sender.id)
        job.refresh_from_db()
        self.assertEqual(job.status, 'uncertain')
        Sender.objects.filter(id=self.sender.id).update(next_send_at=None)
        send_one(self.sender.id)
        self.assertEqual(connect.call_count, 1)

    @patch('mailroom.tasks.smtp')
    def test_daily_cap_prevents_dispatch(self, connect):
        job = self.enroll()
        self.sender.limit = 1
        self.sender.save()
        Outbound.objects.create(enrollment=job.enrollment, step=-1, message_id='<previous@example.com>', due_at=timezone.now(), attempted_at=timezone.now(), status='accepted', subject='Previous', body='Previous')
        send_one(self.sender.id)
        connect.assert_not_called()

    @patch('mailroom.tasks.smtp')
    def test_paused_campaign_prevents_dispatch(self, connect):
        self.enroll()
        self.campaign.status = 'Paused'
        self.campaign.save()
        send_one(self.sender.id)
        connect.assert_not_called()

    def test_reply_matching_and_deduplication(self):
        job = self.enroll()
        job.status = 'accepted'
        job.sent_at = timezone.now()
        job.save()
        message = EmailMessage()
        message['From'] = 'recipient@example.com'
        message['Message-ID'] = '<incoming@example.com>'
        message['In-Reply-To'] = job.message_id
        message['Subject'] = 'Re: Hello'
        message.set_content('Please send more details.')
        consume_message(self.sender, message.as_bytes())
        consume_message(self.sender, message.as_bytes())
        self.assertEqual(Incoming.objects.count(), 1)
        job.enrollment.refresh_from_db()
        self.assertTrue(job.enrollment.stopped)
        state = self.client.get('/api/state/').json()
        self.assertEqual(len(state['conversations']), 1)

    def test_unrelated_message_not_imported(self):
        self.enroll()
        message = EmailMessage()
        message['From'] = 'random@example.com'
        message['Message-ID'] = '<unrelated@example.com>'
        message.set_content('Private unrelated email.')
        consume_message(self.sender, message.as_bytes())
        self.assertEqual(Incoming.objects.count(), 0)

    def test_unsubscribe_get_safe_post_suppresses(self):
        job = self.enroll()
        self.client.force_authenticate(None)
        url = f'/api/unsubscribe/{job.enrollment.token}/'
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertFalse(Suppression.objects.exists())
        self.assertEqual(self.client.post(url).status_code, 200)
        self.assertTrue(Suppression.objects.filter(email=job.enrollment.email).exists())
        job.refresh_from_db()
        self.assertEqual(job.status, 'cancelled')

    def test_last_admin_protected(self):
        account = self.client.get('/api/state/').json()['accounts'][0]
        account['role'] = 'User'
        response = self.client.post('/api/mutate/', {'patch': {'accounts': [account]}}, format='json')
        self.assertEqual(response.status_code, 400)

    def test_html_sanitized_and_inlined(self):
        result = render_html('<p>Hello {{first_name}}</p><script>alert(1)</script><a href="javascript:alert(1)">x</a>', 'p {color: red}', '<Alex>')
        self.assertIn('color:red', result.replace(' ', ''))
        self.assertNotIn('<script', result)
        self.assertNotIn('javascript:', result)
        self.assertIn('&lt;Alex&gt;', result)

    def test_private_host_rejected(self):
        with override_settings(MAIL_HOST_ALLOWLIST=['internal.example']), patch('socket.getaddrinfo', return_value=[(2, 1, 6, '', ('127.0.0.1', 465))]):
            with self.assertRaises(ValueError):
                validate_host('internal.example')

    def test_timezone_window(self):
        self.assertFalse(allowed_time({**self.config, 'windowStart': '23:58', 'windowEnd': '23:59'}, timezone.now().replace(hour=12)))

    def test_reply_endpoint_is_idempotent(self):
        job = self.enroll()
        Incoming.objects.create(enrollment=job.enrollment, message_id='<reply@example.com>', body='Hello')
        key = str(uuid.uuid4())
        url = f'/api/conversations/{job.enrollment_id}/reply/'
        for _ in range(2):
            self.assertEqual(self.client.post(url, {'id': key, 'body': 'Thanks'}, format='json').status_code, 200)
        self.assertEqual(Outbound.objects.filter(is_reply=True).count(), 1)

    def test_login_requires_csrf(self):
        client = APIClient(enforce_csrf_checks=True)
        result = client.post('/api/login/', {'email': 'admin@example.com', 'password': 'test-password-long'}, format='json')
        self.assertEqual(result.status_code, 403)
        token = client.get('/api/session/').json()['csrfToken']
        result = client.post('/api/login/', {'email': 'admin@example.com', 'password': 'test-password-long'}, format='json', HTTP_X_CSRFTOKEN=token)
        self.assertEqual(result.status_code, 200)

    def test_matching_delivery_report_confirms_only_known_recipient(self):
        job = self.enroll()
        job.status = 'accepted'
        job.save()
        raw = f'''From: mailer-daemon@example.com
MIME-Version: 1.0
Content-Type: multipart/report; report-type=delivery-status; boundary="report"

--report
Content-Type: text/plain

Delivered
--report
Content-Type: message/delivery-status

Reporting-MTA: dns; example.com

Final-Recipient: rfc822; recipient@example.com
Action: delivered
Status: 2.0.0

--report
Content-Type: text/rfc822-headers

Message-ID: {job.message_id}
To: recipient@example.com

--report--
'''.encode()
        consume_message(self.sender, raw)
        job.refresh_from_db()
        self.assertEqual(job.delivery, 'confirmed')
        self.assertFalse(Incoming.objects.exists())

    @patch('mailroom.tasks.smtp')
    def test_inflight_mailbox_prevents_second_submission(self, connect):
        job = self.enroll()
        job.status = 'sending'
        job.attempted_at = timezone.now()
        job.save()
        send_one(self.sender.id)
        connect.assert_not_called()

    @patch('mailroom.tasks.smtp')
    def test_inactive_owner_blocks_sending(self, connect):
        job = self.enroll()
        self.admin.is_active = False
        self.admin.save()
        send_one(self.sender.id)
        job.refresh_from_db()
        self.assertEqual(job.status, 'cancelled')
        connect.assert_not_called()

    def test_forged_counts_are_not_saved(self):
        data = self.client.get('/api/state/').json()['campaigns'][0]
        data['accepted'] = 1000000
        result = self.client.post('/api/mutate/', {'patch': {'campaigns': [data]}}, format='json')
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()['campaigns'][0]['accepted'], 0)
