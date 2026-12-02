from email import policy
from email.parser import BytesParser
from django.test import TestCase
from django.utils import timezone
from . import tests as fixtures
from .models import Outbound, Incoming
from .services import launch
from .transport import build_message
from .tasks import consume_message


class ReadReceiptTests(TestCase):
    setUp = fixtures.MailroomTests.setUp

    def receipt(self, job, recipient='recipient@example.com', disposition='displayed'):
        return f'''MIME-Version: 1.0
Content-Type: multipart/report; report-type=disposition-notification; boundary="receipt"

--receipt
Content-Type: text/plain

Read receipt
--receipt
Content-Type: message/disposition-notification

Final-Recipient: rfc822; {recipient}
Original-Message-ID: {job.message_id}
Disposition: manual-action/MDN-sent-manually; {disposition}

--receipt--
'''.encode()

    def job(self):
        launch(self.campaign, self.admin)
        job = Outbound.objects.get()
        job.status, job.sent_at = 'accepted', timezone.now()
        job.read_receipt_requested = True
        job.save()
        return job

    def test_header_is_opt_in_and_not_added_to_portal_replies(self):
        job = self.job()
        self.assertEqual(build_message(job)['Disposition-Notification-To'], self.sender.email)
        job.read_receipt_requested = False
        self.assertNotIn('Disposition-Notification-To', build_message(job))
        job.read_receipt_requested, job.is_reply = True, True
        self.assertNotIn('Disposition-Notification-To', build_message(job))

    def test_matched_receipt_is_idempotent_and_does_not_stop_followups(self):
        job = self.job()
        raw = self.receipt(job)
        parsed = BytesParser(policy=policy.default).parsebytes(raw)
        self.assertEqual(parsed.get_param('report-type'), 'disposition-notification')
        consume_message(self.sender, raw)
        job.refresh_from_db()
        first = job.read_receipt_at
        self.assertIsNotNone(first)
        consume_message(self.sender, raw)
        job.refresh_from_db()
        job.enrollment.refresh_from_db()
        self.assertEqual(job.read_receipt_at, first)
        self.assertEqual(job.delivery, 'unconfirmed')
        self.assertFalse(job.enrollment.stopped)
        self.assertFalse(Incoming.objects.exists())
        state = self.client.get('/api/state/', HTTP_X_ECHO_COMPACT='1').json()
        self.assertEqual(state['campaigns'][0]['readReceipts'], 1)
        self.assertEqual(state['campaigns'][0]['confirmed'], 0)
        row = self.client.get(f'/api/read/campaigns/{self.campaign.pk}/contacts/').json()['items'][0]
        self.assertIsNotNone(row['deliveries'][0]['readReceiptAt'])

    def test_unmatched_declined_and_unrequested_receipts_are_ignored(self):
        job = self.job()
        consume_message(self.sender, self.receipt(job, recipient='other@example.com'))
        consume_message(self.sender, self.receipt(job, disposition='deleted'))
        consume_message(self.sender, self.receipt(job).replace(job.message_id.encode(), b'<unknown@example.com>'))
        job.refresh_from_db()
        self.assertIsNone(job.read_receipt_at)
        job.read_receipt_requested = False
        job.save()
        consume_message(self.sender, self.receipt(job))
        job.refresh_from_db()
        self.assertIsNone(job.read_receipt_at)

    def test_receipt_option_persists_in_draft_and_campaign(self):
        from .serializers import DraftSerializer, ConfigSerializer
        draft = DraftSerializer(data={'requestReadReceipt': True})
        self.assertTrue(draft.is_valid(), draft.errors)
        self.assertTrue(draft.validated_data['requestReadReceipt'])
        config = ConfigSerializer(data={**self.config, 'requestReadReceipt': True})
        self.assertTrue(config.is_valid(), config.errors)
        self.assertTrue(config.validated_data['requestReadReceipt'])

    def test_worker_records_opt_in_and_sends_receipt_header(self):
        from unittest.mock import MagicMock, patch
        from .tasks import send_one
        self.campaign.config['requestReadReceipt'] = True
        self.campaign.save()
        launch(self.campaign, self.admin)
        client = MagicMock()
        client.send_message.return_value = {}
        with patch('mailroom.tasks.smtp', return_value=client):
            send_one(self.sender.pk)
        sent = client.send_message.call_args.args[0]
        self.assertEqual(sent['Disposition-Notification-To'], self.sender.email)
        job = Outbound.objects.get(step=0)
        self.assertTrue(job.read_receipt_requested)
        self.assertEqual(job.status, 'accepted')
