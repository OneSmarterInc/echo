import uuid
from unittest.mock import MagicMock, patch
from urllib.parse import urlsplit
from django.test import TestCase
from rest_framework.test import APIClient
from .tests import MailroomTests
from .models import CampaignTestBatch, Suppression, Outbound, Enrollment
from .sequence_tests import send_test_message
from .services import launch
from .opt_out import preview_unsubscribe_url
from .transport import build_message


class PreviewUnsubscribeTests(TestCase):
    setUp = MailroomTests.setUp

    def batch(self):
        response = self.client.post(
            '/api/campaign-tests/',
            {
                'requestId': str(uuid.uuid4()),
                'senderId': str(self.sender.pk),
                'emails': ['recipient@example.com'],
                'steps': self.config['steps'],
            },
            format='json',
        )
        self.assertEqual(response.status_code, 202)
        return CampaignTestBatch.objects.get()

    def test_preview_link_and_headers_confirm_without_any_suppression(self):
        batch = self.batch()
        smtp = MagicMock()
        smtp.send_message.return_value = {}
        with patch('mailroom.sequence_tests.smtp', return_value=smtp):
            send_test_message(batch.pk)
        message = smtp.send_message.call_args.args[0]
        url = str(message['List-Unsubscribe']).strip('<>')
        self.assertIn('/api/unsubscribe-preview/', url)
        for kind in ['plain', 'html']:
            self.assertIn(url, message.get_body(preferencelist=(kind,)).get_content())
        public = APIClient(enforce_csrf_checks=True)
        path = urlsplit(url).path
        self.assertContains(public.get(path), 'preview only')
        self.assertContains(public.post(path), 'not been unsubscribed')
        self.assertContains(
            public.post(
                path, 'List-Unsubscribe=One-Click', content_type='application/x-www-form-urlencoded'
            ),
            'not been unsubscribed',
        )
        self.assertFalse(Suppression.objects.exists())
        self.assertFalse(Enrollment.objects.exists())
        batch.refresh_from_db()
        self.assertEqual(batch.status, 'queued')
        self.assertEqual(public.get(path[:-2] + 'x/').status_code, 404)

    def test_real_link_cannot_be_made_simulated_and_blocks_queued_tests(self):
        batch = self.batch()
        launch(self.campaign, self.admin)
        job = Outbound.objects.get()
        path = urlsplit(str(build_message(job)['List-Unsubscribe']).strip('<>')).path
        public = APIClient(enforce_csrf_checks=True)
        public.post(path + '?preview=1')
        self.assertTrue(
            Suppression.objects.filter(
                email='recipient@example.com', reason='Unsubscribed'
            ).exists()
        )
        with patch('mailroom.sequence_tests.smtp') as smtp:
            send_test_message(batch.pk)
            smtp.assert_not_called()
        self.assertEqual(CampaignTestBatch.objects.get().status, 'failed')

    def test_suppression_during_connection_prevents_test_submission(self):
        batch = self.batch()
        smtp = MagicMock()

        def connect(sender):
            Suppression.objects.create(email='recipient@example.com', reason='Unsubscribed')
            return smtp

        with patch('mailroom.sequence_tests.smtp', side_effect=connect):
            send_test_message(batch.pk)
        smtp.send_message.assert_not_called()
        self.assertEqual(CampaignTestBatch.objects.get().status, 'failed')

    def test_preview_post_does_not_remove_existing_suppression(self):
        batch = self.batch()
        Suppression.objects.create(email='recipient@example.com', reason='Unsubscribed')
        path = urlsplit(preview_unsubscribe_url(batch, 0)).path
        self.assertEqual(APIClient().post(path).status_code, 200)
        self.assertTrue(
            Suppression.objects.filter(
                email='recipient@example.com', reason='Unsubscribed'
            ).exists()
        )

    def test_preview_page_uses_saved_sender_name_and_escapes_it(self):
        batch = self.batch()
        batch.payload['fromName'] = 'One Smarter <Team>'
        batch.save(update_fields=['payload'])
        path = urlsplit(preview_unsubscribe_url(batch, 0)).path
        public = APIClient()
        for response in [public.get(path), public.post(path)]:
            self.assertContains(response, 'Sender: <strong>One Smarter &lt;Team&gt;</strong>')
        self.assertFalse(Suppression.objects.exists())

    def test_real_page_uses_enrollment_sender_name(self):
        launch(self.campaign, self.admin)
        enrollment = Enrollment.objects.get()
        enrollment.from_name = 'One Smarter'
        enrollment.save(update_fields=['from_name'])
        path = f'/api/unsubscribe/{enrollment.token}/'
        public = APIClient()
        for response in [public.get(path), public.post(path)]:
            self.assertContains(response, 'Sender: <strong>One Smarter</strong>')

    def test_preview_legacy_or_blank_name_falls_back_to_mailbox(self):
        batch = self.batch()
        path = urlsplit(preview_unsubscribe_url(batch, 0)).path
        for value in [None, '', '   ']:
            if value is None:
                batch.payload.pop('fromName', None)
            else:
                batch.payload['fromName'] = value
            batch.save(update_fields=['payload'])
            self.assertContains(
                APIClient().get(path), f'Sender: <strong>{self.sender.name}</strong>'
            )
