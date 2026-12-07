from copy import deepcopy
from datetime import timedelta
from time import perf_counter
from unittest.mock import patch
import uuid

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from .tests import MailroomTests
from .models import Contact, Outbound, CampaignTestBatch, CampaignPreparation
from .services import launch
from .campaign_editing import revise_campaign


class CampaignSaveSpeedTests(TestCase):
    setUp = MailroomTests.setUp

    def launched(self):
        launch(self.campaign, self.admin)
        self.campaign.status = 'Paused'
        self.campaign.save()

    def test_content_edit_keeps_slots_and_batches_large_audience(self):
        Contact.objects.bulk_create(
            [
                Contact(group=self.group, email=f'person{i}@example.com', name='Person')
                for i in range(1256)
            ]
        )
        self.launched()
        before = dict(Outbound.objects.values_list('id', 'due_at'))
        config = deepcopy(self.campaign.config)
        config['steps'][0].update(subject='Updated', format='html', html='<p>Updated</p>', css='')
        started = perf_counter()
        with (
            CaptureQueriesContext(connection) as queries,
            patch('mailroom.campaign_editing.next_slot') as next_slot,
        ):
            revise_campaign(self.campaign, config, self.campaign.name, self.admin)
        next_slot.assert_not_called()
        self.assertEqual(dict(Outbound.objects.values_list('id', 'due_at')), before)
        self.assertEqual(
            Outbound.objects.filter(subject='Updated', status='preparing').count(), 1257
        )
        self.assertEqual(CampaignPreparation.objects.get().status, 'pending')
        self.assertLess(len(queries), 35)
        print(
            f'Campaign content edit: 1257 recipients, {len(queries)} queries, {perf_counter() - started:.3f}s'
        )

    def test_name_only_save_does_not_touch_pending_jobs(self):
        self.launched()
        with (
            CaptureQueriesContext(connection) as queries,
            patch('mailroom.campaign_editing.next_slot') as next_slot,
        ):
            revise_campaign(self.campaign, deepcopy(self.campaign.config), 'Renamed', self.admin)
        next_slot.assert_not_called()
        self.assertFalse(any('UPDATE "mailroom_outbound"' in q['sql'] for q in queries))

    def test_editing_unchanged_past_start_allowed_but_new_past_start_rejected(self):
        self.launched()
        past = (timezone.now() - timedelta(days=2)).strftime('%Y-%m-%dT%H:%M')
        self.campaign.config['start'] = past
        self.campaign.save()
        data = {
            'campaignId': str(self.campaign.pk),
            'groupIds': [str(self.group.pk)],
            'start': past,
            'timezone': 'UTC',
        }
        self.assertEqual(
            self.client.post('/api/audience/preview/', data, format='json').status_code, 200
        )
        changed = {**data, 'start': (timezone.now() - timedelta(days=1)).strftime('%Y-%m-%dT%H:%M')}
        self.assertEqual(
            self.client.post('/api/audience/preview/', changed, format='json').status_code, 400
        )
        data.pop('campaignId')
        self.assertEqual(
            self.client.post('/api/audience/preview/', data, format='json').status_code, 400
        )

    def test_historical_preview_cannot_access_another_owners_campaign(self):
        self.launched()
        self.client.force_authenticate(self.other)
        data = {'campaignId': str(self.campaign.pk), 'groupIds': [], 'start': '', 'timezone': 'UTC'}
        self.assertEqual(
            self.client.post('/api/audience/preview/', data, format='json').status_code, 404
        )

    def test_single_test_step_keeps_original_label_and_recipients(self):
        data = {
            'requestId': str(uuid.uuid4()),
            'senderId': str(self.sender.pk),
            'emails': ['one@example.com', 'two@example.com'],
            'steps': self.config['steps'],
            'stepIndex': 1,
        }
        response = self.client.post('/api/campaign-tests/single/', data, format='json')
        self.assertEqual(response.status_code, 202)
        messages = CampaignTestBatch.objects.get().payload['messages']
        self.assertEqual(len(messages), 2)
        self.assertTrue(all(m['label'] == 'Follow-up 1' for m in messages))
        self.assertTrue(all(m['step']['subject'] == 'Following up' for m in messages))
        self.assertFalse(Outbound.objects.exists())
        for index in [-1, 2]:
            response = self.client.post(
                '/api/campaign-tests/single/',
                {**data, 'requestId': str(uuid.uuid4()), 'stepIndex': index},
                format='json',
            )
            self.assertEqual(response.status_code, 400)
        data['steps'][1]['disabled'] = True
        response = self.client.post(
            '/api/campaign-tests/single/', {**data, 'requestId': str(uuid.uuid4())}, format='json'
        )
        self.assertEqual(response.status_code, 400)

    def test_repair_keeps_unaffected_html_preparation_pending(self):
        Contact.objects.create(group=self.group, email='second@example.com')
        self.campaign.config['steps'][0].update(format='html', html='<p>Hello</p>', css='')
        self.campaign.save()
        self.launched()
        first = Outbound.objects.first()
        first.status, first.sent_at = 'accepted', timezone.now()
        first.save()
        revise_campaign(self.campaign, deepcopy(self.campaign.config), 'Renamed', self.admin)
        self.assertEqual(Outbound.objects.filter(step=1).count(), 1)
        self.assertEqual(Outbound.objects.filter(status='preparing').count(), 1)
        self.assertEqual(CampaignPreparation.objects.get().status, 'pending')
