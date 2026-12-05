from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.test import TestCase
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from . import tests as fixtures
from .campaign_editing import revise_campaign
from .models import SendReservation, Campaign, Enrollment, Outbound, Sender
from .services import launch
from .tasks import dispatch, send_one


class CampaignEditingTests(TestCase):
    setUp = fixtures.MailroomTests.setUp

    def deliver(self):
        Sender.objects.filter(pk=self.sender.pk).update(next_send_at=None)
        # Fast-forward mailbox capacity along with this accelerated send fixture.
        SendReservation.objects.filter(sender=self.sender).update(reserved_at=timezone.now()-timedelta(days=2))
        Outbound.objects.filter(status='queued').update(due_at=timezone.now())
        client = MagicMock()
        client.send_message.return_value = {}
        with patch('mailroom.tasks.smtp', return_value=client):
            send_one(self.sender.pk)
        return client

    def pause(self):
        self.campaign.status = 'Paused'
        self.campaign.save(update_fields=['status'])

    def resume(self):
        Campaign.objects.filter(pk=self.campaign.pk).update(status='Running')
        self.campaign.refresh_from_db()

    def test_two_copies_then_followup_and_completion(self):
        self.campaign.config['steps'][0].update(sendCount=2, repeatDelay=1)
        self.campaign.save()
        launch(self.campaign, self.admin)
        for _ in range(3):
            self.assertEqual(self.deliver().send_message.call_count, 1)
        self.assertEqual(list(Outbound.objects.order_by('step', 'occurrence').values_list('step', 'occurrence', 'status')),
                         [(0, 1, 'accepted'), (0, 2, 'accepted'), (1, 1, 'accepted')])
        self.assertEqual(self.deliver().send_message.call_count, 0)
        with patch('mailroom.tasks.send_one.apply_async'):
            dispatch()
        self.campaign.refresh_from_db()
        self.assertEqual(self.campaign.status, 'Completed')

    def test_repeated_edits_preserve_sent_content_and_update_remaining_followup(self):
        launch(self.campaign, self.admin)
        self.deliver()
        first = Outbound.objects.get(step=0)
        old_subject, old_id = first.subject, first.message_id
        self.pause()
        config = {**self.campaign.config, 'steps': [dict(s) for s in self.campaign.config['steps']]}
        config['steps'][0]['subject'] = 'Changed first email'
        config['steps'][1]['subject'] = 'Changed followup'
        for _ in range(3):
            revise_campaign(self.campaign, config, 'Edited')
        first.refresh_from_db()
        self.assertEqual((first.subject, first.message_id, first.status), (old_subject, old_id, 'accepted'))
        self.assertEqual(Outbound.objects.count(), 2)
        self.assertEqual(Outbound.objects.get(step=1).subject, 'Changed followup')
        self.resume()
        self.deliver()
        self.assertEqual(Outbound.objects.filter(status='accepted').count(), 2)

    def test_reduce_count_cancels_only_unsent_repeat_and_increase_schedules_remaining(self):
        self.campaign.config['steps'] = [self.campaign.config['steps'][0]]
        self.campaign.config['steps'][0]['sendCount'] = 2
        self.campaign.save()
        launch(self.campaign, self.admin)
        self.deliver()
        self.pause()
        config = {**self.campaign.config, 'steps': [{**self.campaign.config['steps'][0], 'sendCount': 1}]}
        revise_campaign(self.campaign, config, 'Reduced')
        self.assertEqual(Outbound.objects.get(occurrence=2).status, 'cancelled')
        self.assertFalse(Outbound.objects.filter(status='queued').exists())
        config['steps'][0]['sendCount'] = 2
        revise_campaign(self.campaign, config, 'Increased')
        self.assertEqual(Outbound.objects.filter(status='queued').count(), 1)
        self.assertEqual(Outbound.objects.count(), 2)
        self.resume()
        self.deliver()
        self.assertEqual(Outbound.objects.filter(status='accepted').count(), 2)

    def test_completed_single_email_can_add_followup_without_resending_first(self):
        self.campaign.config['steps'] = [self.campaign.config['steps'][0]]
        self.campaign.save()
        launch(self.campaign, self.admin)
        self.deliver()
        self.assertFalse(Outbound.objects.filter(status='queued').exists())
        self.pause()
        config = {**self.campaign.config, 'steps': [*self.campaign.config['steps'], {'subject': 'New followup', 'body': 'Only once', 'delay': 1}]}
        revise_campaign(self.campaign, config, 'Followup added')
        self.assertEqual(Outbound.objects.get(step=0).status, 'accepted')
        self.assertEqual(Outbound.objects.get(step=1).status, 'queued')
        self.assertEqual(Enrollment.objects.count(), 1)

    def test_edit_refuses_inflight_and_keeps_uncertain_submission_held(self):
        launch(self.campaign, self.admin)
        self.pause()
        Outbound.objects.update(status='sending')
        with self.assertRaises(ValidationError):
            revise_campaign(self.campaign, self.campaign.config, 'Blocked')
        Outbound.objects.update(status='uncertain')
        revise_campaign(self.campaign, self.campaign.config, 'Uncertain remains')
        self.assertEqual(Outbound.objects.get().status, 'uncertain')

    def test_api_edit_requires_pause_and_retains_audience(self):
        launch(self.campaign, self.admin)
        changed = [{**s, 'subject': 'Edited subject'} for s in self.config['steps']]
        payload = {'patch': {'campaigns': [{'id': str(self.campaign.pk), 'status': 'Running', 'steps': changed}]}}
        self.assertEqual(self.client.post('/api/mutate/', payload, format='json').status_code, 400)
        self.pause()
        payload['patch']['campaigns'][0]['status'] = 'Paused'
        response = self.client.post('/api/mutate/', payload, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(Outbound.objects.get(step=0).subject, 'Edited subject')
        payload['patch']['campaigns'][0]['groupIds'] = []
        self.assertEqual(self.client.post('/api/mutate/', payload, format='json').status_code, 400)

    def test_revived_later_slot_uses_latest_content(self):
        launch(self.campaign, self.admin)
        self.deliver()
        self.pause()
        config = {**self.campaign.config, 'steps': [dict(s) for s in self.campaign.config['steps']]}
        config['steps'][0]['sendCount'] = 2
        config['steps'][1]['subject'] = 'Latest followup'
        revise_campaign(self.campaign, config, 'Revised')
        self.assertEqual(Outbound.objects.get(step=1).status, 'cancelled')
        self.resume()
        self.deliver()
        self.assertEqual(Outbound.objects.get(step=1).subject, 'Latest followup')
        self.assertEqual(Outbound.objects.get(step=1).status, 'queued')
        self.deliver()
        self.assertEqual(Outbound.objects.filter(status='accepted').count(), 3)

    def test_edit_draft_preserves_concurrency_revision(self):
        from .serializers import DraftSerializer
        serializer = DraftSerializer(data={'editingRevision': 'a' * 64})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data['editingRevision'], 'a' * 64)

    def test_edited_html_followup_prepares_the_correct_step(self):
        from .preparation import prepare_campaign
        launch(self.campaign, self.admin)
        self.deliver()
        self.pause()
        config = {**self.campaign.config, 'steps': [dict(s) for s in self.campaign.config['steps']]}
        config['steps'][1].update(format='html', html='<p>New followup content</p>', css='p {color: red;}')
        revise_campaign(self.campaign, config, 'HTML edit')
        prepare_campaign(self.campaign.pk)
        followup = Outbound.objects.get(step=1)
        self.assertEqual(followup.status, 'queued')
        self.assertIn('New followup content', followup.html)
        self.assertEqual(Outbound.objects.get(step=0).status, 'accepted')

    def test_stopped_recipient_is_not_restarted_by_edit(self):
        launch(self.campaign, self.admin)
        Enrollment.objects.update(stopped=True)
        self.pause()
        revise_campaign(self.campaign, self.campaign.config, 'Edited')
        self.assertFalse(Outbound.objects.filter(status='queued').exists())
