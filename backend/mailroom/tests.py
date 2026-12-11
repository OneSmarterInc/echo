import uuid
from datetime import timedelta
from email.message import EmailMessage
from unittest.mock import patch, MagicMock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from django.core.cache import cache
from rest_framework.test import APIClient
from .models import SendReservation, Sender, Group, Contact, Campaign, Enrollment, Outbound, Incoming, Suppression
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
        SendReservation.objects.create(sender=self.sender, reserved_at=timezone.now())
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
        self.admin.is_superuser = True
        self.admin.save()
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

    def test_matching_delivery_report_is_unverified(self):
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
        self.assertEqual(job.delivery, 'reported')
        consume_message(self.sender, raw.replace(b'Action: delivered', b'Action: failed'))
        job.refresh_from_db()
        self.assertEqual(job.delivery, 'bounce_reported')
        self.assertFalse(Suppression.objects.exists())
        job.enrollment.refresh_from_db()
        self.assertTrue(job.enrollment.stopped)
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
        self.enroll()  # A running campaign must have a real launch.
        data = self.client.get('/api/state/').json()['campaigns'][0]
        data['accepted'] = 1000000
        result = self.client.post('/api/mutate/', {'patch': {'campaigns': [data]}}, format='json')
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()['campaigns'][0]['accepted'], 0)

    def test_login_limits_apply_to_authenticated_and_anonymous(self):
        from rest_framework.test import APIRequestFactory
        from rest_framework.request import Request
        from .api import LoginThrottle
        for user in [self.other, None]:
            cache.clear()
            request = Request(APIRequestFactory().post('/api/login/'))
            if user:
                request.user = user
            with patch('mailroom.api.time.time', return_value=120.0):
                self.assertTrue(all(LoginThrottle().allow_request(request, None) for _ in range(10)))
                self.assertFalse(LoginThrottle().allow_request(request, None))

    def test_suppression_disclosure_and_write_are_restricted(self):
        Suppression.objects.create(email='private@example.com', reason='Private reason')
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get('/api/state/').json()['suppression'], [])
        response = self.client.post('/api/mutate/', {'patch': {'suppression': [
            {'email': 'recipient@example.com', 'reason': 'User block'}]}}, format='json')
        self.assertEqual(response.status_code, 403)
        group = Group.objects.create(owner=self.other, name='Owned')
        Contact.objects.create(group=group, email='private@example.com')
        self.assertEqual(self.client.get('/api/state/').json()['suppression'], [
            {'email': 'private@example.com', 'reason': 'Do not send', 'scope': 'global'}])

    def test_connection_window_revocation(self):
        for change in ['deactivate', 'demote', 'unassign']:
            with self.subTest(change=change):
                self.admin.is_active = True
                self.admin.is_staff = change != 'unassign'
                self.admin.save()
                self.sender.users.add(self.admin)
                self.sender.next_send_at = None
                self.sender.save()
                SendReservation.objects.all().delete()
                Outbound.objects.all().delete()
                Enrollment.objects.all().delete()
                job = self.enroll()
                with patch('mailroom.tasks.smtp') as connect:
                    client = connect.return_value
                    def revoke(_sender):
                        if change == 'deactivate':
                            type(self.admin).objects.filter(pk=self.admin.pk).update(is_active=False)
                        else:
                            type(self.admin).objects.filter(pk=self.admin.pk).update(is_staff=False)
                            self.sender.users.clear()
                        return client
                    connect.side_effect = revoke
                    send_one(self.sender.pk)
                    client.send_message.assert_not_called()
                job.refresh_from_db()
                self.assertEqual(job.status, 'cancelled')

    def test_ineligible_backlog_does_not_starve_active_jobs(self):
        from itertools import product

        cases = product(['Paused', 'Archived', 'outside-window'], [100, 101], [False, True])
        for blocked, count, is_reply in cases:
            with self.subTest(blocked=blocked, count=count, is_reply=is_reply):
                SendReservation.objects.all().delete()
                Outbound.objects.all().delete()
                Enrollment.objects.all().delete()
                self.sender.next_send_at = None
                self.sender.save()
                self.campaign.status = 'Running' if blocked == 'outside-window' else blocked
                self.campaign.config = {**self.config, 'windowStart': '00:00', 'windowEnd': '00:01'}
                self.campaign.save()
                now = timezone.now().replace(hour=12)
                enrollments = Enrollment.objects.bulk_create([
                    Enrollment(campaign=self.campaign, sender=self.sender, email=f'paused-{i}@example.com')
                    for i in range(count)
                ])
                Outbound.objects.bulk_create([
                    Outbound(enrollment=enrollment, message_id=f'<paused-{i}@example.com>', due_at=now-timedelta(hours=1), subject='Hi', body='Hello')
                    for i, enrollment in enumerate(enrollments)])
                active = Campaign.objects.create(owner=self.admin, name='Active', status='Running', config=self.config)
                active.senders.add(self.sender)
                target = Enrollment.objects.create(
                    campaign=self.campaign if is_reply else active,
                    sender=self.sender, email='active@example.com', stopped=is_reply,
                )
                job = Outbound.objects.create(enrollment=target, message_id='<active@example.com>', due_at=now, subject='Hi', body='Hello', is_reply=is_reply, step=-1 if is_reply else 0)
                with patch('mailroom.tasks.smtp') as connect, patch('mailroom.tasks.timezone.now', return_value=now):
                    connect.return_value.send_message.return_value = {}
                    send_one(self.sender.id)
                job.refresh_from_db()
                self.assertEqual(job.status, 'accepted')
                connect.return_value.send_message.assert_called_once()
                self.assertEqual(Outbound.objects.filter(enrollment__in=enrollments, status='queued').count(), count)

    @patch('mailroom.tasks.smtp')
    def test_cancelled_prefix_advances_across_candidate_batches(self, connect):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        now = timezone.now().replace(hour=12)
        due = now - timedelta(hours=1)
        enrollments = Enrollment.objects.bulk_create([
            Enrollment(campaign=self.campaign, sender=self.sender,
                       email=f'stopped-{i}@example.com', stopped=True)
            for i in range(101)
        ])
        Outbound.objects.bulk_create([
            Outbound(id=uuid.UUID(int=i + 1), enrollment=enrollment,
                     message_id=f'<stopped-{i}@example.com>', due_at=due,
                     subject='Hi', body='Hello')
            for i, enrollment in enumerate(enrollments)
        ])
        target = Enrollment.objects.create(campaign=self.campaign, sender=self.sender,
                                            email='eligible@example.com')
        job = Outbound.objects.create(
            id=uuid.UUID(int=102), enrollment=target,
            message_id='<eligible@example.com>', due_at=due, subject='Hi', body='Hello',
        )
        connect.return_value.send_message.return_value = {}
        with patch('mailroom.tasks.timezone.now', return_value=now), CaptureQueriesContext(connection) as queries:
            send_one(self.sender.pk)
        job.refresh_from_db()
        self.assertEqual(job.status, 'accepted')
        self.assertEqual(Outbound.objects.filter(status='cancelled').count(), 101)
        pages = [q['sql'] for q in queries if 'ORDER BY "mailroom_outbound"."due_at"' in q['sql']]
        self.assertEqual(len(pages), 3)  # Reply-priority scan plus two campaign pages.
        self.assertTrue(all('LIMIT 100' in sql for sql in pages))
        connect.return_value.send_message.assert_called_once()

    def test_malformed_nested_records_return_400_without_writes(self):
        for patch_data in [
            {'campaigns': [{**self.config, 'id': str(uuid.uuid4()), 'name': 'Bad', 'status': 'Draft', 'steps': [{'subject': 123, 'body': 'Hi'}]}]},
            {'groups': [{'id': str(uuid.uuid4()), 'name': 'Bad', 'contacts': [None]}]},
            {'groups': [{'id': str(uuid.uuid4()), 'name': 'Bad', 'contacts': {}}]},
            {'accounts': [{'email': 'a@example.com', 'active': 'false'}]},
            {'templates': [{'id': str(uuid.uuid4()), 'html': []}]},
        ]:
            with self.subTest(patch=patch_data):
                result = self.client.post('/api/mutate/', {'patch': patch_data}, format='json')
                self.assertEqual(result.status_code, 400)
        self.assertEqual(Group.objects.count(), 1)

    def test_group_delete_preserves_campaign_history_and_opt_out(self):
        job = self.enroll()
        Suppression.objects.create(email='recipient@example.com', reason='Unsubscribed')
        self.client.force_authenticate(self.other)
        url = f'/api/groups/{self.group.id}/delete/'
        self.assertEqual(self.client.post(url, {}, format='json').status_code, 403)
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.post(url, {}, format='json').status_code, 200)
        self.assertFalse(Group.objects.filter(pk=self.group.pk).exists())
        self.assertTrue(Outbound.objects.filter(pk=job.pk).exists())
        self.assertTrue(Suppression.objects.exists())
        self.assertEqual(self.client.post(url, {}, format='json').status_code, 200)

    def test_bulk_import_normalizes_and_updates_duplicates(self):
        response = self.client.post('/api/mutate/', {'patch': {'groups': [{
            'id': str(self.group.id), 'name': 'People', 'contacts': [
                {'email': ' RECIPIENT@EXAMPLE.COM ', 'name': 'First'},
                {'email': 'recipient@example.com', 'name': 'Latest'},
            ]}]}}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Contact.objects.count(), 1)
        self.assertEqual(Contact.objects.get().name, 'Latest')

    @override_settings(ALLOWED_HOSTS=['echo.example.com'], CSRF_TRUSTED_ORIGINS=['https://echo.example.com'], SESSION_COOKIE_SECURE=True, CSRF_COOKIE_SECURE=True, SECURE_SSL_REDIRECT=True)
    def test_secure_cookie_login_logout_with_trusted_https_proxy(self):
        client = APIClient(enforce_csrf_checks=True)
        headers = {'HTTP_HOST': 'echo.example.com', 'HTTP_X_FORWARDED_PROTO': 'https', 'HTTP_ORIGIN': 'https://echo.example.com'}
        session = client.get('/api/session/', **headers)
        self.assertTrue(session.cookies['csrftoken']['secure'])
        login_result = client.post('/api/login/', {'email': self.admin.email, 'password': 'test-password-long'}, format='json', HTTP_X_CSRFTOKEN=session.json()['csrfToken'], **headers)
        self.assertEqual(login_result.status_code, 200)
        self.assertTrue(login_result.cookies['sessionid']['secure'])
        self.assertTrue(login_result.cookies['sessionid']['httponly'])
        import pyotp
        login_result = client.post('/api/login/totp/', {'code': pyotp.TOTP(login_result.json()['secret']).now()}, format='json', HTTP_X_CSRFTOKEN=login_result.json()['csrfToken'], **headers)
        self.assertEqual(login_result.status_code, 200, login_result.content)
        logout_result = client.post('/api/logout/', {}, format='json', HTTP_X_CSRFTOKEN=login_result.json()['csrfToken'], **headers)
        self.assertEqual(logout_result.status_code, 200)
        self.assertFalse(client.get('/api/session/', **headers).json()['authenticated'])


class OptimisticEditTests(TestCase):
    setUp = MailroomTests.setUp

    def test_stale_tab_cannot_overwrite_draft_or_partially_write(self):
        before = self.client.get('/api/state/').json()['revisions']
        payload = {'patch': {'draft': {'name': 'First tab'}}, 'ifMatch': {'draft': before['draft']}}
        first = self.client.post('/api/mutate/', payload, format='json')
        self.assertEqual(first.status_code, 200)
        payload['patch']['draft'] = {'name': 'Stale tab'}
        payload['patch']['groups'] = [{'id': str(uuid.uuid4()), 'name': 'Must roll back'}]
        payload['ifMatch'][f"groups:{payload['patch']['groups'][0]['id']}"] = None
        self.assertEqual(self.client.post('/api/mutate/', payload, format='json').status_code, 409)
        state = self.client.get('/api/state/').json()
        self.assertEqual(state['draft']['name'], 'First tab')
        self.assertEqual(Group.objects.count(), 1)

    def test_preconditions_are_per_record_and_legacy_clients_still_work(self):
        before = self.client.get('/api/state/').json()
        self.assertEqual(self.client.post('/api/mutate/', {'patch': {'draft': {'name': 'Other edit'}}}, format='json').status_code, 200)
        row = {**before['groups'][0], 'name': 'New group name'}
        key = f'groups:{self.group.pk}'
        response = self.client.post('/api/mutate/', {'patch': {'groups': [row]}, 'ifMatch': {key: before['revisions'][key]}}, format='json')
        self.assertEqual(response.status_code, 200)
        missing = self.client.post('/api/mutate/', {'patch': {'groups': [row]}, 'ifMatch': {}}, format='json')
        self.assertEqual(missing.status_code, 400)

    def test_secret_changes_invalidate_tokens_but_polling_does_not(self):
        before = self.client.get('/api/state/').json()
        key = f'senders:{self.sender.pk}'
        Sender.objects.filter(pk=self.sender.pk).update(last_sync=timezone.now(), error='Transient')
        self.assertEqual(self.client.get('/api/state/').json()['revisions'][key], before['revisions'][key])
        Sender.objects.filter(pk=self.sender.pk).update(credential=encrypt('changed-test-secret'))
        after = self.client.get('/api/state/').json()
        self.assertNotEqual(after['revisions'][key], before['revisions'][key])
        self.assertNotIn('changed-test-secret', str(after))

    def test_new_record_precondition_prevents_accidental_upsert(self):
        identifier = str(uuid.uuid4())
        payload = {'patch': {'groups': [{'id': identifier, 'name': 'First'}]}, 'ifMatch': {f'groups:{identifier}': None}}
        self.assertEqual(self.client.post('/api/mutate/', payload, format='json').status_code, 200)
        payload['patch']['groups'][0]['name'] = 'Collision'
        self.assertEqual(self.client.post('/api/mutate/', payload, format='json').status_code, 409)


from concurrent.futures import ThreadPoolExecutor
from threading import Event
from django.db import close_old_connections, connection, connections
from django.test import TransactionTestCase


class ConcurrentDeliveryTests(TransactionTestCase):
    setUp = MailroomTests.setUp

    def test_concurrent_tab_edits_only_accept_one_precondition(self):
        if connection.vendor != 'postgresql':
            self.skipTest('Requires PostgreSQL row locks')
        from threading import Barrier
        revision = self.client.get('/api/state/').json()['revisions']['draft']
        ready = Barrier(2)
        def edit(name):
            close_old_connections()
            try:
                client = APIClient()
                client.force_authenticate(self.admin)
                ready.wait(timeout=10)
                return client.post('/api/mutate/', {
                    'patch': {'draft': {'name': name}}, 'ifMatch': {'draft': revision},
                }, format='json').status_code
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(edit, ['Tab A', 'Tab B']))
        self.assertEqual(sorted(results), [200, 409])

    def test_two_workers_cannot_submit_same_mailbox_concurrently(self):
        if connection.vendor != 'postgresql':
            self.skipTest('Requires PostgreSQL row locks')
        launch(self.campaign, self.admin)
        connected, release = Event(), Event()
        transport = MagicMock()
        transport.send_message.return_value = {}
        def connect(_sender):
            connected.set()
            if not release.wait(10):
                raise RuntimeError('Test did not release SMTP')
            return transport
        def worker():
            close_old_connections()
            try:
                send_one(self.sender.pk)
            finally:
                connections.close_all()
        with patch('mailroom.tasks.smtp', side_effect=connect), ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(worker)
            try:
                self.assertTrue(connected.wait(10))
                second = executor.submit(worker)
                second.result(timeout=10)
            finally:
                release.set()
            first.result(timeout=10)
        transport.send_message.assert_called_once()
        self.assertEqual(Outbound.objects.filter(status='accepted').count(), 1)

    def test_login_counters_are_atomic_across_callers(self):
        from rest_framework.test import APIRequestFactory
        from rest_framework.request import Request
        from .api import LoginThrottle
        def attempt(_index):
            request = Request(APIRequestFactory().post('/api/login/'))
            request.user = self.other
            return LoginThrottle().allow_request(request, None)
        with patch('mailroom.api.time.time', return_value=120.0), ThreadPoolExecutor(max_workers=8) as executor:
            outcomes = list(executor.map(attempt, range(30)))
        self.assertEqual(sum(outcomes), 10)
