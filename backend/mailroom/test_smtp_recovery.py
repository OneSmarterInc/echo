"""Provider failures are simulated; no external SMTP/IMAP traffic."""
import smtplib
from datetime import timedelta
from unittest.mock import patch, MagicMock
from django.test import TestCase
from django.utils import timezone
from . import tests as fixtures
from .models import Outbound, Sender, SendReservation, Suppression
from .operations import operations_report
from .services import launch
from .tasks import send_one


class SMTPRecoveryTests(TestCase):
    setUp = fixtures.MailroomTests.setUp

    def start(self):
        launch(self.campaign, self.admin)
        return Outbound.objects.get()

    def advance(self):
        # Accelerate both the retry clock and rolling sender budget for tests.
        Sender.objects.filter(pk=self.sender.pk).update(next_send_at=None)
        SendReservation.objects.filter(sender=self.sender).update(reserved_at=timezone.now()-timedelta(days=2))
        Outbound.objects.filter(status='queued').update(due_at=timezone.now())

    def test_authentication_preserves_recipient_and_recovers(self):
        job = self.start()
        with patch('mailroom.tasks.smtp', side_effect=smtplib.SMTPAuthenticationError(535, b'5.7.8 credentials invalid')) as connect:
            send_one(self.sender.pk)
            send_one(self.sender.pk)
            self.assertEqual(connect.call_count, 1)
        job.refresh_from_db()
        self.sender.refresh_from_db()
        self.assertEqual(job.status, 'queued')
        self.assertEqual(job.attempts, 0)
        self.assertIsNone(job.attempted_at)
        self.assertEqual(self.sender.status, 'Not connected')
        self.assertFalse(SendReservation.objects.exists())
        self.assertFalse(Suppression.objects.exists())
        Sender.objects.filter(pk=self.sender.pk).update(status='Ready')
        with patch('mailroom.tasks.smtp') as connect:
            connect.return_value.send_message.return_value = {}
            send_one(self.sender.pk)
        job.refresh_from_db()
        self.assertEqual(job.status, 'accepted')
        self.assertEqual(job.error, '')
        self.assertTrue(Outbound.objects.filter(step=1, status='queued').exists())

    def test_permanent_sender_refusal_pauses_and_keeps_job(self):
        job = self.start()
        with patch('mailroom.tasks.smtp') as connect:
            connect.return_value.send_message.side_effect = smtplib.SMTPSenderRefused(550, b'5.7.1 policy', self.sender.email)
            send_one(self.sender.pk)
            self.advance()
            send_one(self.sender.pk)
            self.assertEqual(connect.call_count, 1)
        job.refresh_from_db()
        self.sender.refresh_from_db()
        self.assertEqual(job.status, 'queued')
        self.assertEqual(self.sender.status, 'Paused')
        self.assertFalse(Suppression.objects.exists())
        self.assertIn('550', job.error)
        self.assertIn('5.7.1', job.error)
        self.assertEqual(operations_report()['blockedMailboxCount'], 1)

    def test_data_rejections_stop_after_three_attempts_without_pausing_mailbox(self):
        for code, detail in [(552, b'5.3.4 too large'), (554, b'5.7.1 content refused'), (451, b'4.3.0 temporary')]:
            with self.subTest(code=code):
                Outbound.objects.all().delete()
                self.campaign.enrollments.all().delete()
                job = self.start()
                with patch('mailroom.tasks.smtp') as connect:
                    connect.return_value.send_message.side_effect = smtplib.SMTPDataError(code, detail)
                    for attempt in range(1, 7):
                        self.advance()
                        send_one(self.sender.pk)
                        job.refresh_from_db()
                        self.sender.refresh_from_db()
                        self.assertEqual(job.status, 'queued' if attempt < 3 else 'failed')
                        self.assertEqual(self.sender.status, 'Ready')
                    self.assertEqual(connect.call_count, 3)
                self.assertEqual(job.attempts, 3)
                job.enrollment.refresh_from_db()
                self.assertTrue(job.enrollment.stopped)
                self.assertIn(str(code), job.error)
                self.assertFalse(Suppression.objects.exists())
                self.assertFalse(Outbound.objects.filter(step=1).exists())

    def test_recipient_policy_and_unknown_5xx_do_not_suppress(self):
        for detail in [b'5.7.1 relay denied', b'rejected without enhanced code', b'5.2.2 mailbox full']:
            with self.subTest(detail=detail):
                Outbound.objects.all().delete()
                self.campaign.enrollments.all().delete()
                job = self.start()
                self.advance()
                with patch('mailroom.tasks.smtp') as connect:
                    connect.return_value.send_message.side_effect = smtplib.SMTPRecipientsRefused({job.enrollment.email: (554, detail)})
                    send_one(self.sender.pk)
                job.refresh_from_db()
                job.enrollment.refresh_from_db()
                self.assertEqual(job.status, 'failed')
                self.assertTrue(job.enrollment.stopped)
                self.assertFalse(Suppression.objects.exists())
                self.assertIn('SMTP 554', job.error)

    def test_unknown_address_is_suppressed(self):
        job = self.start()
        with patch('mailroom.tasks.smtp') as connect:
            connect.return_value.send_message.side_effect = smtplib.SMTPRecipientsRefused({job.enrollment.email: (550, b'5.1.1 user unknown')})
            send_one(self.sender.pk)
        job.refresh_from_db()
        self.assertEqual(job.status, 'failed')
        self.assertTrue(Suppression.objects.filter(email=job.enrollment.email).exists())
        self.assertIn('5.1.1', job.error)

    def test_ambiguous_submission_is_not_retried(self):
        job = self.start()
        with patch('mailroom.tasks.smtp') as connect:
            connect.return_value.send_message.side_effect = OSError('Disconnected after DATA')
            send_one(self.sender.pk)
            self.advance()
            send_one(self.sender.pk)
            self.assertEqual(connect.call_count, 1)
        job.refresh_from_db()
        self.assertEqual(job.status, 'uncertain')

    def test_successful_connection_test_resets_breaker(self):
        self.sender.status = 'Paused'
        self.sender.consecutive_send_failures = 3
        self.sender.save()
        incoming = MagicMock()
        incoming.select.return_value = ('OK', [])
        with patch('mailroom.api.smtp'), patch('mailroom.api.imap', return_value=incoming):
            response = self.client.post(f'/api/senders/{self.sender.pk}/test/')
        self.assertEqual(response.status_code, 200, response.content)
        self.sender.refresh_from_db()
        self.assertEqual(self.sender.status, 'Ready')
        self.assertEqual(self.sender.consecutive_send_failures, 0)

    def test_three_connection_failures_hold_queue_without_suppression(self):
        job = self.start()
        with patch('mailroom.tasks.smtp', side_effect=OSError('Cannot connect')) as connect:
            for _ in range(3):
                self.advance()
                send_one(self.sender.pk)
            self.advance()
            send_one(self.sender.pk)
            self.assertEqual(connect.call_count, 3)
        self.sender.refresh_from_db()
        job.refresh_from_db()
        self.assertEqual(self.sender.status, 'Paused')
        self.assertEqual(job.status, 'queued')
        self.assertFalse(Suppression.objects.exists())

    def test_auth_failure_does_not_remove_older_quota_or_attempts(self):
        job = self.start()
        old_time = timezone.now()-timedelta(minutes=30)
        job.attempts, job.attempted_at = 1, old_time
        job.save()
        prior = SendReservation.objects.create(sender=self.sender, reserved_at=old_time)
        with patch('mailroom.tasks.smtp', side_effect=smtplib.SMTPAuthenticationError(535, b'5.7.8 denied')):
            send_one(self.sender.pk)
        job.refresh_from_db()
        self.assertEqual(job.attempts, 1)
        self.assertEqual(job.attempted_at, old_time)
        self.assertEqual(list(SendReservation.objects.values_list('pk', flat=True)), [prior.pk])
