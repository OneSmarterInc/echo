import uuid
from django.test import TestCase
from django.utils import timezone
from . import tests as fixtures
from .models import Campaign, Enrollment, Outbound, Incoming
from .services import launch


class CampaignReuseTests(TestCase):
    setUp = fixtures.MailroomTests.setUp

    def test_new_campaign_reuses_recipient_and_sender_after_prior_reply(self):
        launch(self.campaign, self.admin)
        old = Outbound.objects.get()
        old.status, old.sent_at = 'accepted', timezone.now()
        old.save()
        Enrollment.objects.filter(pk=old.enrollment_id).update(stopped=True)
        Incoming.objects.create(enrollment=old.enrollment, message_id='<prior-reply@example.com>',body='Received')
        identifier = str(uuid.uuid4())
        payload = {**self.config, 'id':identifier, 'name':'Second campaign', 'senderIds':[str(self.sender.pk)], 'status':'Running', 'excludeRecent':True}
        result = self.client.post('/api/mutate/', {'patch':{'campaigns':[payload]}}, format='json')
        self.assertEqual(result.status_code, 200, result.content)
        new = Campaign.objects.get(pk=identifier)
        self.assertFalse(new.config['excludeRecent'])
        recipient = new.enrollments.get()
        self.assertEqual(recipient.email, old.enrollment.email)
        self.assertEqual(recipient.sender_id, self.sender.pk)
        self.assertFalse(recipient.stopped)
        self.assertEqual(recipient.outbound.get().status, 'queued')
        old.refresh_from_db()
        old.enrollment.refresh_from_db()
        self.assertEqual(old.status, 'accepted')
        self.assertTrue(old.enrollment.stopped)
        self.assertEqual(old.enrollment.outbound.count(), 1)
        self.assertEqual(Incoming.objects.count(), 1)
