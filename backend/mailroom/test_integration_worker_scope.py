"""Queued API test mail must retain key-owner scope at execution time."""
import uuid
from unittest.mock import patch
from django.test import TestCase, override_settings
from . import tests as fixtures
from .models import CampaignTestBatch
from .sequence_tests import send_test_message


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class IntegrationWorkerScopeTests(TestCase):
    setUp = fixtures.MailroomTests.setUp

    @patch('mailroom.sequence_tests.smtp')
    def test_staff_api_test_cannot_use_unassigned_shared_mailbox(self, smtp):
        batch = CampaignTestBatch.objects.create(owner=self.admin, sender=self.sender,
            request_id=uuid.uuid4(), payload={'createdVia': 'api', 'messages': [
                {'email': 'test@example.com', 'step': {'subject': 'Test', 'body': 'Hello'}}]})
        send_test_message(batch.pk)
        batch.refresh_from_db()
        self.assertEqual(batch.status, 'failed')
        smtp.assert_not_called()

    @patch('mailroom.sequence_tests.smtp')
    def test_assignment_removed_during_connection_prevents_submission(self, smtp):
        self.admin.senders.add(self.sender)
        batch = CampaignTestBatch.objects.create(owner=self.admin, sender=self.sender,
            request_id=uuid.uuid4(), payload={'createdVia': 'api', 'messages': [
                {'email': 'test@example.com', 'step': {'subject': 'Test', 'body': 'Hello'}}]})
        client = smtp.return_value
        def connect(sender):
            self.admin.senders.remove(sender)
            return client
        smtp.side_effect = connect
        send_test_message(batch.pk)
        batch.refresh_from_db()
        self.assertEqual(batch.status, 'failed')
        client.send_message.assert_not_called()

    @patch('mailroom.tasks.smtp')
    def test_api_campaign_staff_owner_requires_assignment_at_dispatch(self, smtp):
        from .tasks import send_one
        from .services import launch
        from .models import Outbound
        self.campaign.integration_scoped = True
        self.campaign.save(update_fields=['integration_scoped'])
        launch(self.campaign, self.admin)
        send_one(self.sender.pk)
        self.assertEqual(Outbound.objects.get(step=0).status, 'cancelled')
        smtp.assert_not_called()

    @patch('mailroom.tasks.smtp')
    def test_api_job_rechecks_assignment_after_connection(self, smtp):
        from .tasks import send_one
        from .services import launch
        from .models import Outbound
        self.admin.senders.add(self.sender)
        launch(self.campaign, self.admin)
        job = Outbound.objects.get(step=0)
        job.integration_scoped = True
        job.save(update_fields=['integration_scoped'])
        client = smtp.return_value
        def connect(sender):
            self.admin.senders.remove(sender)
            return client
        smtp.side_effect = connect
        send_one(self.sender.pk)
        job.refresh_from_db()
        self.assertEqual(job.status, 'cancelled')
        client.send_message.assert_not_called()
