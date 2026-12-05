"""Local risk-plan regressions. All transport calls are synthetic."""

import uuid
from datetime import datetime, timedelta, timezone as dt_timezone
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient
from redis.exceptions import ConnectionError as RedisConnectionError

from .models import Campaign, Contact, Enrollment, Group, Incoming, Outbound, Sender
from .services import start_time
from .tasks import send_one, sync_sender
from .transport import encrypt


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class RiskPlanTests(TestCase):
    def setUp(self):
        cache.clear()
        self.owner = get_user_model().objects.create_user(
            'qa@example.com', password='test-only-password', is_staff=True
        )
        self.client = APIClient()
        self.client.force_authenticate(self.owner)
        self.sender = Sender.objects.create(
            name='QA',
            email='sender@example.com',
            host='smtp.ionos.com',
            imap='imap.ionos.com',
            credential=encrypt('synthetic'),
            status='Ready',
        )
        self.config = {
            'groupIds': [],
            'steps': [{'subject': 'Hello', 'body': 'Body', 'delay': 0}],
            'timezone': 'UTC',
            'windowStart': '09:00',
            'windowEnd': '17:00',
            'weekdays': False,
            'interval': 30,
            'start': '',
            'excludeRecent': True,
        }
        self.campaign = Campaign.objects.create(
            owner=self.owner, name='QA', status='Running', config=self.config
        )
        self.campaign.senders.add(self.sender)
        self.enrollment = Enrollment.objects.create(
            campaign=self.campaign, sender=self.sender, email='recipient@example.com', name='Person'
        )
        self.job = Outbound.objects.create(
            enrollment=self.enrollment,
            message_id='<qa@example.com>',
            due_at=timezone.now() - timedelta(days=1),
            subject='Hello',
            body='Body',
        )

    def test_login_cache_outage_is_safe_503(self):
        self.client.force_authenticate(None)
        with patch(
            'mailroom.api.cache.add',
            side_effect=RedisConnectionError('secret infrastructure marker'),
        ):
            response = self.client.post(
                '/api/login/', {'email': 'qa@example.com', 'password': 'wrong'}, format='json'
            )
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('secret infrastructure marker', str(response.content))

    def test_reply_rejects_non_object_and_non_text(self):
        Incoming.objects.create(
            enrollment=self.enrollment, message_id='<in@example.com>', subject='Hello', body='Reply'
        )
        for payload in [[], None, {'id': str(uuid.uuid4()), 'body': {'secret': 'value'}}]:
            with self.subTest(payload=payload):
                response = self.client.post(
                    f'/api/conversations/{self.enrollment.id}/reply/', payload, format='json'
                )
                self.assertEqual(response.status_code, 400)
        self.assertEqual(Outbound.objects.count(), 1)

    def test_final_send_check_respects_window_after_connection(self):
        before = datetime(2026, 12, 2, 16, 59, tzinfo=dt_timezone.utc)
        after = before + timedelta(minutes=2)
        self.job.due_at = before - timedelta(minutes=1)
        self.job.save()
        with (
            patch('mailroom.tasks.timezone.now', return_value=before) as clock,
            patch('mailroom.tasks.smtp') as connect,
        ):
            transport = MagicMock()
            transport.send_message.return_value = {}

            def open_connection(sender):
                clock.return_value = after
                return transport

            connect.side_effect = open_connection
            send_one(self.sender.id)
            transport.send_message.assert_not_called()
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, 'queued')

    def imap_client(self, ids=b'1 2', missing_body=False, size_missing=False):
        client = MagicMock()
        client.select.return_value = ('OK', [])
        client.response.return_value = ('UIDVALIDITY', [b'42'])

        def uid(command, *args):
            if command == 'search':
                return 'OK', [ids]
            if args[-1] == '(RFC822.SIZE)':
                return 'OK', [b'1 (RFC822.SIZE 100)'] if not size_missing else [b'']
            return 'OK', [b')'] if missing_body else [
                (b'1 BODY', b'From: recipient@example.com\r\n\r\nBody')
            ]

        client.uid.side_effect = uid
        return client

    def test_imap_missing_body_does_not_advance_cursor(self):
        with patch('mailroom.tasks.imap', return_value=self.imap_client(missing_body=True)):
            sync_sender(self.sender.id)
        self.sender.refresh_from_db()
        self.assertEqual(self.sender.sync_uid, 0)
        self.assertTrue(self.sender.error)

    def test_imap_missing_size_retries_without_progress(self):
        with patch('mailroom.tasks.imap', return_value=self.imap_client(size_missing=True)):
            sync_sender(self.sender.id)
        self.sender.refresh_from_db()
        self.assertEqual(self.sender.sync_uid, 0)
        self.assertTrue(self.sender.error)

    def test_imap_poison_message_does_not_starve_later_uid(self):
        with (
            patch('mailroom.tasks.imap', return_value=self.imap_client()),
            patch(
                'mailroom.tasks.consume_message', side_effect=[ValueError('invalid MIME'), None]
            ) as consume,
        ):
            sync_sender(self.sender.id)
        self.sender.refresh_from_db()
        self.assertEqual(consume.call_count, 2)
        self.assertEqual(self.sender.sync_uid, 2)

    def test_imap_batch_progress_and_uidvalidity_reset(self):
        self.sender.uid_validity = 'old'
        self.sender.sync_uid = 500
        self.sender.save()
        client = self.imap_client(b' '.join(str(i).encode() for i in range(1, 102)))
        with (
            patch('mailroom.tasks.imap', return_value=client),
            patch('mailroom.tasks.consume_message') as consume,
        ):
            sync_sender(self.sender.id)
        self.sender.refresh_from_db()
        self.assertEqual(consume.call_count, 100)
        self.assertEqual(self.sender.sync_uid, 100)
        self.assertEqual(self.sender.uid_validity, '42')

    def test_owned_draft_without_sender_is_visible(self):
        self.owner.is_staff = False
        self.owner.save()
        self.campaign.status = 'Draft'
        self.campaign.save()
        self.campaign.senders.clear()
        response = self.client.get('/api/state/')
        self.assertIn(str(self.campaign.id), [c['id'] for c in response.json()['campaigns']])

    def test_server_preview_allows_recent_without_exposing_timestamps(self):
        group = Group.objects.create(owner=self.owner, name='QA')
        Contact.objects.create(group=group, email=self.enrollment.email)
        self.job.status = 'accepted'
        self.job.sent_at = timezone.now() - timedelta(days=29)
        self.job.save()
        response = self.client.get('/api/state/')
        preview = self.client.post(
            '/api/audience/preview/',
            {'groupIds': [str(group.id)], 'excludeRecent': True},
            format='json',
        )
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.json()['count'], 1)
        self.assertEqual(response.json()['groups'][0]['contacts'], [])
        detail = self.client.get(f'/api/read/groups/{group.pk}/contacts/').json()
        self.assertNotIn('lastContact', detail['items'][0])

    def test_ambiguous_and_nonexistent_local_start_are_rejected(self):
        from rest_framework.exceptions import ValidationError

        for start in ['2027-03-14T02:30', '2027-11-07T01:30']:
            with self.subTest(start=start), self.assertRaises(ValidationError):
                start_time({**self.config, 'timezone': 'America/New_York', 'start': start})

    def test_naive_start_uses_selected_timezone(self):
        actual = start_time(
            {**self.config, 'timezone': 'Asia/Kolkata', 'start': '2030-01-01T09:00'}
        )
        self.assertEqual(actual.astimezone(dt_timezone.utc).hour, 3)
        self.assertEqual(actual.astimezone(dt_timezone.utc).minute, 30)

    def test_reply_subject_stays_within_database_limit(self):
        Incoming.objects.create(
            enrollment=self.enrollment,
            message_id='<long@example.com>',
            subject='S' * 998,
            body='Reply',
        )
        response = self.client.post(
            f'/api/conversations/{self.enrollment.id}/reply/',
            {'id': str(uuid.uuid4()), 'body': 'Thanks'},
            format='json',
        )
        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(len(Outbound.objects.get(is_reply=True).subject), 998)
