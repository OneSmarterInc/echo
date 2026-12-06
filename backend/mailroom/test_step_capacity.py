from copy import deepcopy
from datetime import timedelta
from unittest.mock import patch
from django.test import TestCase
from django.utils import timezone
from .tests import MailroomTests
from .models import Campaign, Enrollment, Outbound, SendReservation
from .scheduling import mailbox_available, queue_timing
from .tasks import send_one


class StepCapacityTests(TestCase):
    setUp = MailroomTests.setUp

    def reserve(self, campaign, step, when=None):
        return SendReservation.objects.create(
            sender=self.sender,
            campaign=campaign,
            step=step,
            reserved_at=when or timezone.now() - timedelta(minutes=20),
        )

    def job(self, campaign, step=0, email='capacity@example.com'):
        enrollment, _ = Enrollment.objects.get_or_create(
            campaign=campaign, email=email, defaults={'sender': self.sender}
        )
        return Outbound.objects.create(
            enrollment=enrollment,
            step=step,
            due_at=timezone.now() - timedelta(minutes=5),
            message_id=f'<{campaign.pk}-{step}-{email}>',
            subject='Capacity test',
            body='Hello',
        )

    def test_allowances_are_independent_per_campaign_and_step(self):
        now = timezone.now()
        self.campaign.config.update(stepDailyLimit=1, stepHourlyLimit=1)
        self.reserve(self.campaign, 0)
        self.assertGreater(mailbox_available(self.sender, now, self.campaign, 0)[0], now)
        self.assertEqual(mailbox_available(self.sender, now, self.campaign, 1)[0], now)
        other = Campaign.objects.create(
            owner=self.admin, name='Other', config=deepcopy(self.campaign.config)
        )
        self.assertEqual(mailbox_available(self.sender, now, other, 0)[0], now)
        self.assertIn('Campaign step', queue_timing(self.job(self.campaign), {})['delayReason'])

    def test_mailbox_spacing_still_applies_to_fresh_step(self):
        self.reserve(self.campaign, 0, timezone.now())
        self.assertGreater(
            mailbox_available(self.sender, timezone.now(), self.campaign, 1)[0], timezone.now()
        )

    def test_exhausted_first_step_does_not_block_followup_worker(self):
        self.campaign.config.update(stepDailyLimit=1, stepHourlyLimit=1)
        self.campaign.save()
        self.reserve(self.campaign, 0)
        first = self.job(self.campaign, 0)
        followup = self.job(self.campaign, 1)
        with patch('mailroom.tasks.smtp') as smtp:
            smtp.return_value.send_message.return_value = {}
            send_one(self.sender.pk)
            self.assertEqual(smtp.call_count, 1)
        first.refresh_from_db()
        followup.refresh_from_db()
        self.assertEqual(first.status, 'queued')
        self.assertEqual(followup.status, 'accepted')
        self.assertEqual(SendReservation.objects.filter(campaign=self.campaign, step=1).count(), 1)

    def test_exhausted_campaign_does_not_block_another_campaign(self):
        self.sender.limit = 1
        self.sender.save()
        self.reserve(self.campaign, 0)
        first = self.job(self.campaign)
        other = Campaign.objects.create(
            owner=self.admin, name='Other', status='Running', config=deepcopy(self.config)
        )
        other.senders.add(self.sender)
        second = self.job(other)
        with patch('mailroom.tasks.smtp') as smtp:
            smtp.return_value.send_message.return_value = {}
            send_one(self.sender.pk)
            self.assertEqual(smtp.call_count, 1)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.status, 'queued')
        self.assertEqual(second.status, 'accepted')

    def test_legacy_reservations_age_out_without_reset(self):
        now = timezone.now()
        self.sender.limit = 1
        SendReservation.objects.create(sender=self.sender, reserved_at=now - timedelta(hours=2))
        self.assertGreater(mailbox_available(self.sender, now, self.campaign, 1)[0], now)
        self.assertEqual(
            mailbox_available(self.sender, now + timedelta(hours=23), self.campaign, 1)[0],
            now + timedelta(hours=23),
        )

    def test_campaign_capacity_roundtrip_and_validation(self):
        self.campaign.status = 'Draft'
        self.campaign.save()
        for value in [0, -1, 10001, 1.5]:
            response = self.client.post(
                '/api/mutate/',
                {'patch': {'campaigns': [{'id': str(self.campaign.pk), 'stepDailyLimit': value}]}},
                format='json',
            )
            self.assertEqual(response.status_code, 400)
        from .serializers import ConfigSerializer

        serializer = ConfigSerializer(
            data={**self.config, 'stepDailyLimit': 20, 'stepHourlyLimit': 3}
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data['stepDailyLimit'], 20)
