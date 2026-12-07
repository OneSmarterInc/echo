from copy import deepcopy
from datetime import timedelta
from unittest.mock import patch, MagicMock
import uuid
from django.test import TestCase
from django.utils import timezone
from .tests import MailroomTests
from .models import Enrollment, Outbound, SendReservation, CampaignTestBatch
from .campaign_editing import revise_campaign
from .scheduling import mailbox_available, automatic_step_pause
from .sequence_tests import send_test_message


class PortalImprovementsTests(TestCase):
    setUp = MailroomTests.setUp

    def job(self, email, status='queued', step=0):
        enrollment = Enrollment.objects.create(
            campaign=self.campaign, sender=self.sender, email=email
        )
        return Outbound.objects.create(
            enrollment=enrollment,
            step=step,
            due_at=timezone.now(),
            message_id=f'<{uuid.uuid4()}>',
            subject='Hello',
            body='Content',
            status=status,
        )

    def test_queue_search_across_pages_and_scope(self):
        for i in range(30):
            self.job(f'person{i:02}@example.com')
        result = self.client.get('/api/sending-queue/', {'size': 25}).json()
        self.assertEqual(result['total'], 30)
        self.assertEqual(len(result['items']), 25)
        result = self.client.get('/api/sending-queue/', {'search': 'person29'}).json()
        self.assertEqual(result['total'], 1)
        self.assertEqual(result['items'][0]['email'], 'person29@example.com')
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get('/api/sending-queue/').json()['total'], 0)

    def test_queue_sort_filter_validation(self):
        self.job('z@example.com', 'failed')
        self.job('a@example.com', 'prepared')
        self.assertEqual(
            self.client.get('/api/sending-queue/', {'sort': 'email'}).json()['items'][0]['email'],
            'a@example.com',
        )
        self.assertEqual(
            self.client.get('/api/sending-queue/', {'status': 'failed'}).json()['total'], 1
        )
        self.assertEqual(self.client.get('/api/sending-queue/', {'sort': '--due'}).status_code, 400)
        self.assertEqual(
            self.client.get('/api/sending-queue/', {'size': '100000'}).status_code, 400
        )

    def test_workspace_projection_omits_unused_queue_and_analytics(self):
        self.job('queued@example.com')
        result = self.client.get('/api/state/', HTTP_X_ECHO_PROJECTION='workspace').json()
        self.assertEqual(result['queue'], [])
        self.assertEqual(result['hourly'], [])
        self.assertEqual(result['metrics'], {'activeCampaigns': 1})
        self.assertEqual(len(self.client.get('/api/state/').json()['queue']), 1)

    def test_automatic_step_pacing_and_separate_followup(self):
        now = timezone.now().replace(hour=10, minute=0, second=0, microsecond=0)
        self.campaign.config.update(
            autoSpacing=True, stepDailyLimit=100, windowStart='09:00', windowEnd='17:00',
            interval=600, minInterval=600, maxInterval=900, randomizeInterval=True
        )
        self.assertEqual(automatic_step_pause(self.campaign.config, 100, now), 288)
        SendReservation.objects.create(
            sender=self.sender,
            campaign=self.campaign,
            step=0,
            reserved_at=now - timedelta(seconds=60),
        )
        self.assertEqual(
            mailbox_available(self.sender, now, self.campaign, 0)[0], now + timedelta(seconds=228)
        )
        self.assertEqual(mailbox_available(self.sender, now, self.campaign, 1)[0], now)

    def test_removed_followup_keeps_sent_history_and_cancels_pending(self):
        first = self.job('recipient@example.com', 'accepted')
        first.sent_at = timezone.now()
        first.save()
        follow = Outbound.objects.create(
            enrollment=first.enrollment,
            step=1,
            due_at=timezone.now(),
            message_id='<follow>',
            subject='Follow',
            body='Body',
        )
        self.campaign.status = 'Paused'
        self.campaign.save()
        config = deepcopy(self.campaign.config)
        config['steps'][1]['disabled'] = True
        revise_campaign(self.campaign, config, self.campaign.name, user=self.admin)
        first.refresh_from_db()
        follow.refresh_from_db()
        self.assertEqual(first.status, 'accepted')
        self.assertEqual(follow.status, 'cancelled')
        self.assertEqual(Outbound.objects.count(), 2)

    def test_status_only_pause_does_not_rebuild_recipients(self):
        self.job('recipient@example.com')
        self.campaign.status = 'Paused'
        self.campaign.save()
        with patch('mailroom.campaign_editing.revise_campaign') as revise:
            response = self.client.post(
                '/api/mutate/',
                {'patch': {'campaigns': [{'id': str(self.campaign.pk), 'status': 'Paused'}]}},
                format='json',
            )
        self.assertEqual(response.status_code, 200)
        revise.assert_not_called()

    def test_capacity_edit_does_not_rebuild_outbound_content(self):
        self.job('recipient@example.com')
        self.campaign.status = 'Paused'
        self.campaign.save()
        config = {**self.campaign.config, 'autoSpacing': True, 'stepDailyLimit': 100}
        with patch('mailroom.campaign_editing.next_slot') as slot:
            revise_campaign(self.campaign, config, self.campaign.name, user=self.admin)
        slot.assert_not_called()

    def create_batch(self):
        return self.client.post(
            '/api/campaign-tests/',
            {
                'requestId': str(uuid.uuid4()),
                'senderId': str(self.sender.pk),
                'emails': ['test@example.com'],
                'steps': self.config['steps'],
            },
            format='json',
        )

    def test_tests_are_ordered_durable_and_outside_quotas(self):
        response = self.create_batch()
        self.assertEqual(response.status_code, 202, response.content)
        batch = CampaignTestBatch.objects.get()
        client = MagicMock()
        client.send_message.return_value = {}
        with patch('mailroom.sequence_tests.smtp', return_value=client):
            send_test_message(batch.pk)
            send_test_message(batch.pk)
            send_test_message(batch.pk)
        batch.refresh_from_db()
        self.assertEqual(batch.status, 'complete')
        self.assertEqual(client.send_message.call_count, 2)
        subjects = [str(call.args[0]['Subject']) for call in client.send_message.call_args_list]
        self.assertEqual(subjects[0], 'Hi ')
        self.assertEqual(subjects[1], 'Following up')
        self.assertEqual(Outbound.objects.count(), 0)
        self.assertEqual(SendReservation.objects.count(), 0)
        self.assertEqual(
            [
                m['status']
                for m in self.client.get(f'/api/campaign-tests/{batch.pk}/').json()['messages']
            ],
            ['sent', 'sent'],
        )

    def test_test_send_ambiguity_is_not_automatically_retried(self):
        self.create_batch()
        batch = CampaignTestBatch.objects.get()
        client = MagicMock()
        client.send_message.side_effect = OSError('lost')
        with patch('mailroom.sequence_tests.smtp', return_value=client):
            send_test_message(batch.pk)
            send_test_message(batch.pk)
        batch.refresh_from_db()
        self.assertEqual(batch.status, 'uncertain')
        self.assertEqual(client.send_message.call_count, 1)

    def test_test_permissions_and_idempotency(self):
        self.create_batch()
        batch = CampaignTestBatch.objects.get()
        payload = {
            'requestId': str(batch.request_id),
            'senderId': str(self.sender.pk),
            'emails': ['test@example.com'],
            'steps': self.config['steps'],
        }
        self.assertEqual(
            self.client.post('/api/campaign-tests/', payload, format='json').status_code, 202
        )
        self.assertEqual(CampaignTestBatch.objects.count(), 1)
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get(f'/api/campaign-tests/{batch.pk}/').status_code, 404)
        self.assertEqual(
            self.client.post('/api/campaign-tests/', payload, format='json').status_code, 403
        )

    def test_removed_middle_followup_does_not_renumber_later_history(self):
        first = self.job('recipient@example.com', 'accepted')
        first.sent_at = timezone.now()
        first.save()
        self.campaign.status = 'Paused'
        self.campaign.config['steps'].append({'subject': 'Last', 'body': 'Last', 'delay': 2})
        self.campaign.save()
        config = deepcopy(self.campaign.config)
        config['steps'][1]['disabled'] = True
        revise_campaign(self.campaign, config, self.campaign.name, user=self.admin)
        self.assertEqual(
            list(Outbound.objects.order_by('step').values_list('step', 'status')),
            [(0, 'accepted'), (2, 'queued')],
        )
