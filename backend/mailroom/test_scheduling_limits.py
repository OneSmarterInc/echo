from datetime import datetime, timedelta, timezone

from django.test import TestCase, SimpleTestCase
from .models import Sender, SendReservation
from .scheduling import mailbox_available, followup_due, next_window, in_window
from .serializers import ConfigSerializer


class ScheduleWindowsTests(SimpleTestCase):
    def setUp(self):
        self.config = {'timezone': 'America/New_York', 'weekdays': True,
                       'windowStart': '09:00', 'windowEnd': '17:00'}

    def test_friday_followup_uses_monday_and_dst(self):
        friday = datetime(2026, 3, 6, 15, tzinfo=timezone.utc)
        self.assertEqual(followup_due(self.config, friday, 1),
                         datetime(2026, 3, 9, 14, tzinfo=timezone.utc))

    def test_split_windows_and_end_exclusive(self):
        self.config['timeBlocks'] = [{'day': 0, 'start': '09:00', 'end': '12:00'},
                                     {'day': 0, 'start': '14:00', 'end': '17:00'}]
        noon = datetime(2026, 3, 9, 16, tzinfo=timezone.utc)
        self.assertFalse(in_window(self.config, noon))
        self.assertEqual(next_window(self.config, noon), noon + timedelta(hours=2))

    def test_spring_skipped_window_moves_to_following_week(self):
        self.config['timeBlocks'] = [{'day': 6, 'start': '02:00', 'end': '02:30'}]
        instant = datetime(2026, 3, 8, 6, tzinfo=timezone.utc)
        self.assertEqual(next_window(self.config, instant),
                         datetime(2026, 3, 15, 6, tzinfo=timezone.utc))

    def test_fall_fold_returns_second_occurrence_when_first_has_ended(self):
        self.config['timeBlocks'] = [{'day': 6, 'start': '01:15', 'end': '01:30'}]
        instant = datetime(2026, 11, 1, 5, 45, tzinfo=timezone.utc)
        self.assertEqual(next_window(self.config, instant), datetime(2026, 11, 1, 6, 15, tzinfo=timezone.utc))

    def test_partial_spring_gap_starts_at_first_real_minute(self):
        self.config['timeBlocks'] = [{'day': 6, 'start': '02:15', 'end': '03:30'}]
        instant = datetime(2026, 3, 8, 6, 45, tzinfo=timezone.utc)
        self.assertEqual(next_window(self.config, instant), datetime(2026, 3, 8, 7, tzinfo=timezone.utc))

    def test_fifty_far_windows_are_bounded_and_fast(self):
        from time import perf_counter
        self.config['timezone'] = 'UTC'
        self.config['timeBlocks'] = [{'day': 0, 'start': '09:00', 'end': '10:00'}]
        instant = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
        started = perf_counter()
        for _ in range(50):
            self.assertEqual(next_window(self.config, instant), datetime(2026, 12, 7, 9, tzinfo=timezone.utc))
        elapsed = perf_counter() - started
        print(f'PERF-201: 50 far-window calculations took {elapsed:.4f}s')
        self.assertLess(elapsed, 0.2)

    def test_queue_window_cache_is_scoped_by_campaign_and_instant(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from .scheduling import queue_timing
        instant = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
        sender = SimpleNamespace(pk=1, status='Ready')
        campaign = SimpleNamespace(pk=2, status='Running', config=self.config)
        job = SimpleNamespace(status='queued', is_reply=False, due_at=instant, enrollment=SimpleNamespace(sender=sender, campaign=campaign))
        cache = {sender.pk: (instant, '')}
        with patch('mailroom.scheduling.next_window', return_value=instant) as calculate:
            for _ in range(50):
                queue_timing(job, cache)
            self.assertEqual(calculate.call_count, 1)
            job.due_at += timedelta(minutes=1)
            queue_timing(job, cache)
            self.assertEqual(calculate.call_count, 2)

    def test_overlapping_windows_rejected(self):
        config = {**self.config, 'interval': 600, 'steps': [{'subject': 'Hi', 'body': 'Hi', 'delay': 0}],
                  'timeBlocks': [{'day': 0, 'start': '09:00', 'end': '12:00'},
                                 {'day': 0, 'start': '11:00', 'end': '15:00'}]}
        serializer = ConfigSerializer(data=config)
        self.assertFalse(serializer.is_valid())
        self.assertIn('timeBlocks', serializer.errors)


class MailboxLimitsTests(TestCase):
    def setUp(self):
        self.sender = Sender.objects.create(email='limits@example.com', limit=2, hourly_limit=6)
        self.now = datetime(2026, 12, 3, 0, 1, tzinfo=timezone.utc)

    def reserve(self, when):
        SendReservation.objects.create(sender=self.sender, reserved_at=when)

    def test_midnight_does_not_reset_budget(self):
        self.reserve(self.now - timedelta(minutes=3))
        self.reserve(self.now - timedelta(minutes=2))
        due, reason = mailbox_available(self.sender, self.now)
        self.assertEqual(due, self.now + timedelta(hours=24, minutes=-3))
        self.assertEqual(reason, 'Rolling 24-hour limit')
        self.assertEqual(mailbox_available(self.sender, due)[0], due)

    def test_hourly_shared_budget_and_boundary(self):
        self.sender.limit, self.sender.hourly_limit = 50, 2
        self.reserve(self.now - timedelta(minutes=20))
        self.reserve(self.now - timedelta(minutes=10))
        due, reason = mailbox_available(self.sender, self.now)
        self.assertEqual(due, self.now + timedelta(minutes=40))
        self.assertEqual(reason, 'Hourly limit')
        self.assertEqual(mailbox_available(self.sender, due)[0], due)

    def test_reduced_limit_waits_for_enough_capacity(self):
        self.sender.limit = 1
        self.reserve(self.now - timedelta(hours=3))
        self.reserve(self.now - timedelta(hours=2))
        self.assertEqual(mailbox_available(self.sender, self.now)[0], self.now + timedelta(hours=22))

    def test_spacing_and_other_mailboxes(self):
        other = Sender.objects.create(email='other-limits@example.com')
        SendReservation.objects.create(sender=other, reserved_at=self.now)
        self.sender.next_send_at = self.now + timedelta(minutes=10)
        self.assertEqual(mailbox_available(self.sender, self.now),
                         (self.sender.next_send_at, 'Spacing between emails'))


class SharedBudgetJourneyTests(TestCase):
    from .tests import MailroomTests
    setUp = MailroomTests.setUp

    def test_campaign_and_reply_share_one_budget_and_queue_explains_wait(self):
        from unittest.mock import patch
        from .models import Campaign, Enrollment, Outbound
        from .services import launch
        from .tasks import send_one
        from django.utils import timezone as clock
        self.sender.hourly_limit = 1
        self.sender.save()
        launch(self.campaign, self.admin)
        with patch('mailroom.tasks.smtp') as smtp:
            smtp.return_value.send_message.return_value = {}
            send_one(self.sender.pk)
            self.assertEqual(smtp.call_count, 1)
            self.sender.refresh_from_db()
            self.sender.next_send_at = None
            self.sender.save()
            second = Campaign.objects.create(owner=self.admin, name='Second', status='Running', config=self.config)
            second.senders.add(self.sender)
            enrollment = Enrollment.objects.create(campaign=second, sender=self.sender, email='second@example.com')
            reply = Outbound.objects.create(enrollment=enrollment, step=-1, is_reply=True, subject='Reply', body='Hi', message_id='<budget-reply@example.com>', due_at=clock.now())
            send_one(self.sender.pk)
            self.assertEqual(smtp.call_count, 1)
            reply.refresh_from_db()
            self.assertEqual(reply.status, 'queued')
        state = self.client.get('/api/state/', HTTP_X_ECHO_COMPACT='1').json()
        queued = next(row for row in state['queue'] if row['id'] == str(reply.pk))
        self.assertEqual(queued['delayReason'], 'Hourly limit')
        self.assertIsNotNone(queued['nextEligibleAt'])
        self.assertEqual(SendReservation.objects.filter(sender=self.sender).count(), 1)
