"""Account manual blocks cannot affect another account or bypass global blocks."""
import json
import uuid
from unittest.mock import MagicMock, patch
from django.test import TestCase, override_settings
from rest_framework.exceptions import ValidationError
from . import tests as fixtures
from .models import AccountSuppression, Suppression, Outbound, CampaignTestBatch
from .account_suppression import is_suppressed, blocked_emails
from .audience import audience_summary
from .services import launch
from .tasks import send_one
from .sequence_tests import send_test_message


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class AccountSuppressionTests(TestCase):
    setUp = fixtures.MailroomTests.setUp

    def block(self, owner=None):
        return AccountSuppression.objects.create(owner=owner or self.admin, email='recipient@example.com', reason='Manual integration block')

    def test_owner_scope_and_global_precedence(self):
        block = self.block()
        self.assertTrue(is_suppressed('Recipient@Example.com', self.admin.pk))
        self.assertFalse(is_suppressed(block.email, self.other.pk))
        self.assertEqual(blocked_emails([block.email], self.other.pk), set())
        Suppression.objects.create(email=block.email, reason='Unsubscribed')
        block.delete()
        self.assertTrue(is_suppressed('recipient@example.com', self.admin.pk))
        self.assertTrue(is_suppressed('recipient@example.com', self.other.pk))

    def test_audience_ignores_other_account_manual_block(self):
        self.block(self.other)
        self.assertEqual(audience_summary(self.config, self.admin)['count'], 1)
        self.block()
        self.assertEqual(audience_summary(self.config, self.admin)['suppressed'], 1)

    def test_new_block_cancels_queued_delivery_without_smtp(self):
        launch(self.campaign, self.admin)
        job = Outbound.objects.get()
        self.block()
        with patch('mailroom.tasks.smtp') as connect:
            send_one(self.sender.pk)
        connect.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.status, 'cancelled')

    def test_block_added_during_connection_prevents_submission(self):
        launch(self.campaign, self.admin)
        client = MagicMock()
        def connect(sender):
            self.block()
            return client
        with patch('mailroom.tasks.smtp', side_effect=connect):
            send_one(self.sender.pk)
        client.send_message.assert_not_called()
        self.assertEqual(Outbound.objects.get().status, 'cancelled')

    def test_sequence_test_rechecks_account_block(self):
        response = self.client.post('/api/campaign-tests/', {'requestId': str(uuid.uuid4()), 'senderId': str(self.sender.pk), 'emails': ['recipient@example.com'], 'steps': self.config['steps']}, format='json')
        self.assertEqual(response.status_code, 202, response.content)
        self.block()
        batch = CampaignTestBatch.objects.get()
        with patch('mailroom.sequence_tests.smtp') as connect:
            send_test_message(batch.pk)
        connect.assert_not_called()
        batch.refresh_from_db()
        self.assertEqual(batch.status, 'failed')

    def test_portal_combines_paginated_blocks_without_foreign_manual_leak(self):
        self.block()
        AccountSuppression.objects.create(owner=self.other, email='private@example.com', reason='Secret')
        Suppression.objects.create(email='global@example.com', reason='Unsubscribed')
        response = self.client.get('/api/state/', HTTP_X_ECHO_COLLECTIONS='accounts,suppression', HTTP_X_ECHO_QUERIES=json.dumps({'suppression': {'search':'', 'sort':'0'}}))
        self.assertEqual(response.status_code, 200, response.content)
        rows = response.json()['suppression']
        self.assertEqual({row['email'] for row in rows}, {'recipient@example.com', 'global@example.com'})
        self.assertEqual(response.json()['pagination']['suppression']['total'], 2)
        self.assertEqual(next(row['scope'] for row in rows if row['email']=='recipient@example.com'), 'account')

    def test_portal_account_removal_does_not_fall_back_to_global(self):
        self.block()
        Suppression.objects.create(email='recipient@example.com', reason='Unsubscribed')
        result = self.client.post('/api/suppressions/remove/', {'email':'recipient@example.com', 'reason':'Corrected account list', 'scope':'account'}, format='json')
        self.assertEqual(result.status_code, 200, result.content)
        self.assertFalse(AccountSuppression.objects.exists())
        self.assertTrue(Suppression.objects.exists())

    def test_admin_launch_applies_campaign_owner_blocks(self):
        self.campaign.owner = self.other
        self.campaign.save(update_fields=['owner'])
        self.block(self.other)
        with self.assertRaises(ValidationError) as caught:
            launch(self.campaign, self.admin)
        self.assertIn('eligible', str(caught.exception).lower())
        self.assertFalse(Outbound.objects.exists())
