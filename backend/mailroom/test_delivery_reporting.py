from django.test import TestCase
from django.utils import timezone
from . import tests as fixtures
from .models import Incoming
from .services import launch
from .models import Outbound


class DeliveryReportingTests(TestCase):
    setUp = fixtures.MailroomTests.setUp

    def test_report_counts_are_separate_from_verified_delivery(self):
        launch(self.campaign, self.admin)
        job = Outbound.objects.get()
        job.status, job.sent_at, job.delivery = 'accepted', timezone.now(), 'reported'
        job.save()
        for compact in ['0', '1']:
            state = self.client.get('/api/state/', HTTP_X_ECHO_COMPACT=compact).json()
            campaign = state['campaigns'][0]
            self.assertEqual(campaign['estimatedDelivered'], 1)
            self.assertEqual(campaign['deliveryReported'], 1)
            self.assertEqual(campaign['confirmed'], 0)
            self.assertEqual(campaign['bounceReported'], 0)
            if compact == '1':
                self.assertEqual(state['metrics']['deliveryReported'], 1)
        job.delivery = 'bounce_reported'
        job.save()
        state = self.client.get('/api/state/', HTTP_X_ECHO_COMPACT='1').json()
        self.assertEqual(state['metrics']['estimatedDelivered'], 0)
        self.assertEqual(state['metrics']['bounceReported'], 1)
        self.assertEqual(state['metrics']['deliveryReported'], 0)
        self.assertEqual(state['metrics']['bounced'], 0)

    def test_recipient_shows_per_message_evidence_and_reply_separately(self):
        launch(self.campaign, self.admin)
        job = Outbound.objects.get()
        job.status, job.sent_at = 'accepted', timezone.now()
        job.save()
        url = f'/api/read/campaigns/{self.campaign.pk}/contacts/'
        item = self.client.get(url).json()['items'][0]
        self.assertEqual(item['deliveries'][0]['status'], 'Delivered — estimated')
        self.assertFalse(item['replied'])
        Incoming.objects.create(enrollment=job.enrollment, message_id='<reply@example.com>', body='Received')
        job.delivery = 'reported'
        job.save()
        item = self.client.get(url).json()['items'][0]
        self.assertTrue(item['replied'])
        self.assertEqual(item['deliveries'][0]['status'], 'Delivery reported')
        self.assertNotIn('body', item['deliveries'][0])
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get(url).status_code, 404)
