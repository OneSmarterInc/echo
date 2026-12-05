"""Regression coverage for bounded reads, authoritative review and mailbox isolation."""
import io
import json
import uuid
from datetime import datetime, timedelta, timezone as dt_timezone
from unittest.mock import MagicMock, patch
from django.core.management import call_command
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from .tests import MailroomTests
from .models import Contact, Enrollment, Outbound, Incoming, Campaign, MailboxQuarantine, CampaignPreparation, MailboxSyncLease
from .audience import audience_summary
from .services import launch, start_time
from .tasks import sync_sender, sync_all, dispatch
from .preparation import prepare_campaign


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class PerformanceJourneyTests(TestCase):
    setUp = MailroomTests.setUp

    def compact(self):
        return self.client.get('/api/state/', HTTP_X_ECHO_COMPACT='1')

    def test_compact_contacts_are_counts_and_detail_is_paged(self):
        Contact.objects.bulk_create([Contact(group=self.group, email=f'p{i:04}@example.com') for i in range(120)])
        with CaptureQueriesContext(connection) as queries:
            state = self.compact()
        self.assertEqual(state.status_code, 200)
        self.assertEqual(state.json()['groups'][0]['contactCount'], 121)
        self.assertEqual(state.json()['groups'][0]['contacts'], [])
        self.assertLess(len(state.content), 20000)
        self.assertLess(len(queries), 80)
        response = self.client.get(f'/api/read/groups/{self.group.pk}/contacts/?page=1')
        self.assertEqual(len(response.json()['items']), 50)
        self.assertEqual(response.json()['pagination']['total'], 121)
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get(f'/api/read/groups/{self.group.pk}/contacts/').status_code, 404)

    def test_compact_revision_roundtrip_and_group_conflict(self):
        state = self.compact().json()
        group = state['groups'][0]
        key = f'groups:{self.group.pk}'
        data = {'patch': {'groups': [{**group, 'name': 'Changed'}]}, 'ifMatch': {key: state['revisions'][key]}}
        saved = self.client.post('/api/mutate/', data, format='json', HTTP_X_ECHO_COMPACT='1')
        self.assertEqual(saved.status_code, 200, saved.content)
        self.assertNotEqual(saved.json()['revisions'][key], state['revisions'][key])
        self.assertEqual(self.client.post('/api/mutate/', data, format='json', HTTP_X_ECHO_COMPACT='1').status_code, 409)

    def test_campaign_counters_and_messages_remain_authoritative(self):
        launch(self.campaign, self.admin)
        job = Outbound.objects.get()
        job.status, job.sent_at = 'accepted', timezone.now()
        job.save()
        Incoming.objects.bulk_create([Incoming(enrollment=job.enrollment, message_id=f'<in-{i}@example.com>', body='A' * 1000) for i in range(105)])
        data = self.compact().json()
        self.assertEqual(data['metrics']['sent'], 1)
        self.assertEqual(data['campaigns'][0]['audienceCount'], 1)
        self.assertEqual(data['campaigns'][0]['audience'], [])
        self.assertEqual(data['conversations'][0]['messageCount'], 106)
        self.assertLessEqual(len(data['conversations'][0]['messages']), 2)
        messages = self.client.get(f'/api/read/conversations/{job.enrollment.pk}/messages/?page=1')
        self.assertEqual(messages.status_code, 200, messages.content)
        self.assertEqual(len(messages.json()['items']), 50)
        key = f'conversations:{job.enrollment.pk}'
        result = self.client.post('/api/mutate/', {'patch': {'conversations': [{**data['conversations'][0], 'unread': False}]}, 'ifMatch': {key: data['revisions'][key]}}, format='json', HTTP_X_ECHO_COMPACT='1')
        self.assertEqual(result.status_code, 200, result.content)

    def test_queue_is_sliced_in_database_and_pages_do_not_overlap(self):
        enrollment = Enrollment.objects.create(campaign=self.campaign, sender=self.sender, email='queue@example.com')
        Outbound.objects.bulk_create([Outbound(enrollment=enrollment, step=i, message_id=f'<q{i}@example.com>', due_at=timezone.now(), subject='Test', body='Body') for i in range(120)])
        first = self.compact().json()
        second = self.client.post('/api/view/', {'collection': 'queue', 'page': 1}, format='json', HTTP_X_ECHO_COMPACT='1').json()
        self.assertEqual(first['pagination']['queue']['total'], 120)
        self.assertEqual(len(first['queue']), 50)
        self.assertFalse({j['id'] for j in first['queue']} & {j['id'] for j in second['queue']})

    def test_recent_history_does_not_block_launch_or_disclose_history(self):
        now = datetime(2026, 12, 2, 12, tzinfo=dt_timezone.utc)
        Contact.objects.all().delete()
        for day in [0, 29, 30, 31]:
            email = f'day{day}@example.com'
            Contact.objects.create(group=self.group, email=email)
            history = Campaign.objects.create(owner=self.other, name='Private history', config=self.config)
            enrollment = Enrollment.objects.create(campaign=history, sender=self.sender, email=email)
            Outbound.objects.create(enrollment=enrollment, message_id=f'<old{day}@example.com>', due_at=now, sent_at=now-timedelta(days=day), status='accepted', subject='Private', body='Private')
        config = {**self.config, 'excludeRecent': True}
        self.campaign.config = config
        self.campaign.save()
        summary = audience_summary(config, self.admin, now)
        self.assertEqual(summary['count'], 4)
        self.assertEqual(summary['recent'], 0)
        launch(self.campaign, self.admin)
        self.assertEqual(set(self.campaign.enrollments.values_list('email', flat=True)), {f'day{day}@example.com' for day in [0, 29, 30, 31]})
        self.assertNotIn('Private', json.dumps(summary))

    def test_schedule_uses_selected_zone_and_rejects_dst_gaps_and_folds(self):
        config = {**self.config, 'timezone': 'America/New_York'}
        with patch('mailroom.scheduling.timezone.now', return_value=datetime(2026, 1, 1, tzinfo=dt_timezone.utc)):
            self.assertEqual(start_time({**config, 'start': '2026-02-01T09:00'}).hour, 14)
            for value in ['2026-03-08T02:30', '2026-11-01T01:30']:
                with self.assertRaises(ValidationError):
                    start_time({**config, 'start': value})
            self.assertEqual(start_time({**config, 'start': '2026-11-01T01:30-04:00'}).hour, 5)

    def test_large_html_preparation_releases_only_complete_batches(self):
        Contact.objects.bulk_create([Contact(group=self.group, email=f'html{i}@example.com') for i in range(101)])
        self.campaign.config['steps'][0].update(format='html', html='<p>Hello {{first_name}}</p>', css='')
        self.campaign.save()
        launch(self.campaign, self.admin)
        self.assertEqual(Outbound.objects.filter(status='preparing').count(), 102)
        prepare_campaign(self.campaign.pk)
        self.assertEqual(Outbound.objects.filter(status='queued').count(), 0)
        prepare_campaign(self.campaign.pk)
        self.assertEqual(Outbound.objects.filter(status='queued').count(), 102)
        self.assertEqual(CampaignPreparation.objects.get().status, 'complete')

    def fake_imap(self, count=2, missing_size=False, poison=False):
        client = MagicMock()
        client.select.return_value = ('OK', [])
        client.response.return_value = ('UIDVALIDITY', [b'1'])
        def uid(command, *args):
            if command == 'search':
                return 'OK', [' '.join(str(i) for i in range(1, count+1)).encode()]
            if args[1] == '(RFC822.SIZE)':
                if missing_size and args[0] == '2':
                    return 'NO', []
                return 'OK', [b'1 (RFC822.SIZE 100)']
            return 'OK', [(b'1 (BODY[] {100}', b'poison' if poison and args[0]=='1' else b'Message-ID: <ok@example.com>\r\n\r\nBody')]
        client.uid.side_effect = uid
        return client

    def test_sync_commits_good_progress_before_metadata_failure(self):
        with patch('mailroom.tasks.imap', return_value=self.fake_imap(missing_size=True)), patch('mailroom.tasks.consume_message'):
            sync_sender(self.sender.pk)
        self.sender.refresh_from_db()
        self.assertEqual(self.sender.sync_uid, 1)
        self.assertTrue(self.sender.error)

    def test_poison_is_quarantined_and_next_message_processed(self):
        with patch('mailroom.tasks.imap', return_value=self.fake_imap(poison=True)), patch('mailroom.tasks.consume_message', side_effect=[ValueError('Private body'), None]) as consume:
            sync_sender(self.sender.pk)
        self.assertEqual(consume.call_count, 2)
        self.sender.refresh_from_db()
        self.assertEqual(self.sender.sync_uid, 2)
        self.assertEqual(MailboxQuarantine.objects.count(), 1)
        self.assertNotIn('Private body', MailboxQuarantine.objects.get().reason)

    def test_sync_limit_lease_and_uidvalidity(self):
        with patch('mailroom.tasks.imap', return_value=self.fake_imap(count=105)), patch('mailroom.tasks.consume_message') as consume:
            sync_sender(self.sender.pk)
        self.assertEqual(consume.call_count, 100)
        self.sender.refresh_from_db()
        self.assertEqual(self.sender.sync_uid, 100)
        MailboxSyncLease.objects.filter(sender=self.sender).update(token=uuid.uuid4(), expires_at=timezone.now()+timedelta(minutes=3))
        with patch('mailroom.tasks.imap') as connect:
            sync_sender(self.sender.pk)
            connect.assert_not_called()

    def test_dispatch_uses_independent_tasks(self):
        with patch('mailroom.tasks.sync_sender.apply_async') as queued:
            sync_all()
            queued.assert_called_once_with(args=[str(self.sender.pk)], expires=55)
        with patch('mailroom.tasks.send_one.apply_async') as queued:
            dispatch()
            queued.assert_called_once_with(args=[str(self.sender.pk)], expires=30)

    def test_retention_is_read_only_and_preserves_suppression(self):
        launch(self.campaign, self.admin)
        output = io.StringIO()
        call_command('retention_report', stdout=output)
        self.assertFalse(json.loads(output.getvalue())['deletionEnabled'])
        self.assertEqual(Outbound.objects.count(), 1)
