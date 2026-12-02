from unittest.mock import MagicMock, patch
from urllib.parse import urlsplit
from django.test import TestCase, Client, override_settings
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from . import tests as fixtures
from .models import Outbound
from .services import launch
from .transport import build_message
from .tracking import pixel_url, PIXEL, validate_tracking_origin
from .tasks import send_one
from config.safe_logging import redact


@override_settings(TRACKING_PUBLIC_URL='https://echo.example.com')
class ImageTrackingTests(TestCase):
    setUp = fixtures.MailroomTests.setUp

    def job(self):
        launch(self.campaign, self.admin)
        job = Outbound.objects.get()
        job.status, job.sent_at, job.image_tracking = 'accepted', timezone.now(), True
        job.save()
        return job

    def test_transparent_one_pixel_is_opt_in_and_has_no_plaintext_url(self):
        job = self.job()
        msg = build_message(job)
        self.assertEqual(list(msg.iter_attachments()), [])
        self.assertFalse(any(part.get_filename() for part in msg.walk()))
        self.assertFalse(any(part.get_content_maintype() == 'image' for part in msg.walk()))
        content = msg.get_body(preferencelist=('html',)).get_content()
        self.assertIn('width="1" height="1" alt=""', content)
        self.assertIn('/api/tracking/pixel/', content)
        self.assertNotIn('/api/tracking/pixel/', msg.get_body(preferencelist=('plain',)).get_content())
        self.assertEqual(PIXEL[:6], b'GIF89a')
        self.assertEqual(PIXEL[6:10], b'\x01\x00\x01\x00')
        self.assertIn(b'\x21\xf9\x04\x01', PIXEL)
        job.image_tracking = False
        self.assertNotIn('/api/tracking/pixel/', build_message(job).as_string())
        job.image_tracking, job.is_reply = True, True
        self.assertNotIn('/api/tracking/pixel/', build_message(job).as_string())

    def test_public_get_records_once_without_confirming_delivery(self):
        job = self.job()
        path = urlsplit(pixel_url(job.pk)).path
        client = Client()
        response = client.get(path)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, PIXEL)
        self.assertEqual(response['Content-Type'], 'image/gif')
        self.assertIn('no-store', response['Cache-Control'])
        self.assertFalse(response.cookies)
        job.refresh_from_db()
        first = job.first_image_load_at
        self.assertIsNotNone(first)
        client.get(path)
        job.refresh_from_db()
        job.enrollment.refresh_from_db()
        self.assertEqual(job.first_image_load_at, first)
        self.assertEqual(job.delivery, 'unconfirmed')
        self.assertFalse(job.enrollment.stopped)
        state = self.client.get('/api/state/', HTTP_X_ECHO_COMPACT='1').json()
        self.assertEqual(state['metrics']['imageLoads'], 1)
        self.assertEqual(state['campaigns'][0]['imageLoads'], 1)
        self.assertEqual(state['campaigns'][0]['confirmed'], 0)
        item = self.client.get(f'/api/read/campaigns/{self.campaign.pk}/contacts/').json()['items'][0]
        self.assertIsNotNone(item['deliveries'][0]['firstImageLoadAt'])
        self.assertNotIn(str(job.pk), redact(path))

    def test_head_tampering_and_disabled_messages_do_not_record(self):
        job = self.job()
        path = urlsplit(pixel_url(job.pk)).path
        client = Client()
        self.assertEqual(client.head(path).status_code, 200)
        self.assertEqual(client.get(path.replace('.gif', 'tampered.gif')).content, PIXEL)
        self.assertEqual(client.post(path).status_code, 405)
        job.refresh_from_db()
        self.assertIsNone(job.first_image_load_at)
        job.image_tracking = False
        job.save()
        self.assertEqual(client.get(path).content, PIXEL)
        job.refresh_from_db()
        self.assertIsNone(job.first_image_load_at)

    def test_preview_before_submission_is_not_counted(self):
        job = self.job()
        job.status = 'queued'
        job.save()
        Client().get(urlsplit(pixel_url(job.pk)).path)
        job.refresh_from_db()
        self.assertIsNone(job.first_image_load_at)

    def test_image_load_during_smtp_is_not_lost_by_final_save(self):
        self.campaign.config['imageTracking'] = True
        self.campaign.save()
        launch(self.campaign, self.admin)
        job = Outbound.objects.get()
        client = MagicMock()
        def accept(*args, **kwargs):
            Client().get(urlsplit(pixel_url(job.pk)).path)
            return {}
        client.send_message.side_effect = accept
        with patch('mailroom.tasks.smtp', return_value=client):
            send_one(self.sender.pk)
        job.refresh_from_db()
        self.assertTrue(job.image_tracking)
        self.assertIsNotNone(job.first_image_load_at)
        self.assertEqual(job.status, 'accepted')

    def test_local_http_allowed_only_in_development(self):
        with override_settings(DEBUG=True, TRACKING_PUBLIC_URL='http://localhost:8088'):
            validate_tracking_origin()
        with override_settings(DEBUG=False, TRACKING_PUBLIC_URL='http://localhost:8088'):
            with self.assertRaises(ValidationError):
                validate_tracking_origin()
        with override_settings(DEBUG=False, TRACKING_PUBLIC_URL='https://echo.example.com'):
            validate_tracking_origin()
