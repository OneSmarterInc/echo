from datetime import timedelta
from unittest.mock import patch
from django.test import TestCase
from django.utils import timezone
from .tests import MailroomTests
from .services import launch, allowed_time
from .models import Contact, Enrollment, Outbound


class CampaignManagementTests(TestCase):
    setUp = MailroomTests.setUp

    def action(self, action, data=None):
        return self.client.post(f'/api/campaigns/{self.campaign.pk}/{action}/', data or {}, format='json')

    def test_add_contact_then_edit_paused_campaign_enrolls_only_new_email(self):
        launch(self.campaign, self.admin)
        initial = Enrollment.objects.filter(campaign=self.campaign).count()
        self.campaign.status = 'Paused'
        self.campaign.save()
        response = self.client.post(f'/api/groups/{self.group.pk}/contacts/', {'email': 'added@example.com', 'name': 'Added'}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(Enrollment.objects.filter(campaign=self.campaign).count(), initial)
        payload = {'patch': {'campaigns': [{'id': str(self.campaign.pk), 'status': 'Paused', 'groupIds': [str(self.group.pk)]}]}}
        for _ in range(2):
            response = self.client.post('/api/mutate/', payload, format='json')
            self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(Enrollment.objects.filter(campaign=self.campaign).count(), initial + 1)
        self.assertEqual(Outbound.objects.filter(enrollment__campaign=self.campaign, enrollment__email='added@example.com', step=0).count(), 1)

    def test_archive_restore_delete_retains_ledger(self):
        launch(self.campaign, self.admin)
        count = self.campaign.enrollments.count()
        self.campaign.status = 'Archived'
        self.campaign.save()
        self.assertEqual(self.action('restore').status_code, 200)
        self.campaign.refresh_from_db()
        self.assertEqual(self.campaign.status, 'Paused')
        self.assertEqual(self.action('delete').status_code, 200)
        self.campaign.refresh_from_db()
        self.assertIsNotNone(self.campaign.deleted_at)
        self.assertEqual(self.campaign.enrollments.count(), count)
        self.assertFalse(self.campaign.enrollments.filter(outbound__status='queued').exists())
        self.assertEqual(self.action('restore').status_code, 404)
        state = self.client.get('/api/state/').json()
        self.assertNotIn(str(self.campaign.pk), [row['id'] for row in state['campaigns']])

    def test_resume_date_blocks_existing_due_jobs_until_that_time(self):
        launch(self.campaign, self.admin)
        self.campaign.status = 'Paused'
        self.campaign.save()
        later = timezone.now() + timedelta(days=2)
        response = self.action('resume', {'start': later.isoformat()})
        self.assertEqual(response.status_code, 200, response.content)
        self.campaign.refresh_from_db()
        self.assertEqual(self.campaign.status, 'Scheduled')
        self.assertFalse(allowed_time(self.campaign.config, timezone.now()))
        from .tasks import send_one
        with patch('mailroom.tasks.smtp') as smtp:
            send_one(self.sender.pk)
            smtp.assert_not_called()

    def test_nonowner_cannot_delete_or_add_contacts(self):
        self.client.force_authenticate(self.other)
        self.assertEqual(self.action('delete').status_code, 403)
        response = self.client.post(f'/api/groups/{self.group.pk}/contacts/', {'email':'denied@example.com'}, format='json')
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Contact.objects.filter(email='denied@example.com').exists())
