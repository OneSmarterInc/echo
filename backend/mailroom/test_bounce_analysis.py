import json
from email.message import EmailMessage
from django.test import TestCase
from django.utils import timezone
from . import tests as fixtures
from .models import Outbound, Audit, Suppression
from .services import launch
from .tasks import consume_message
from .bounces import classify


class BounceAnalysisTests(TestCase):
    setUp = fixtures.MailroomTests.setUp

    def job(self):
        launch(self.campaign, self.admin)
        job = Outbound.objects.get()
        job.status, job.sent_at = 'accepted', timezone.now()
        job.save()
        return job

    def test_report_retains_evidence_and_duplicate_does_not_reset_review(self):
        job = self.job()
        report = EmailMessage()
        report.set_type('multipart/report')
        report['Message-ID'] = '<report@example.com>'
        status = EmailMessage()
        status.set_type('message/delivery-status')
        block = EmailMessage()
        block['Final-Recipient'] = 'rfc822; recipient@example.com'
        block['Action'] = 'failed'
        block['Status'] = '5.1.1'
        block['Diagnostic-Code'] = 'smtp; 550 user unknown'
        status.set_payload([block])
        original = EmailMessage()
        original.set_type('text/rfc822-headers')
        original.set_payload('Message-ID: ' + job.message_id)
        report.attach(status)
        report.attach(original)
        consume_message(self.sender, report.as_bytes())
        job.refresh_from_db()
        self.assertEqual(job.bounce_category, 'recipient')
        self.assertEqual(job.bounce_evidence['diagnostic'], 'smtp; 550 user unknown')
        first = job.bounce_reported_at
        consume_message(self.sender, report.as_bytes())
        job.refresh_from_db()
        self.assertEqual(job.bounce_reported_at, first)
        self.assertFalse(Suppression.objects.exists())

    def test_legacy_reason_is_unknown_and_access_is_scoped(self):
        job = self.job()
        job.delivery = 'bounce_reported'
        job.save()
        url = f'/api/campaigns/{self.campaign.pk}/bounces/'
        result = self.client.get(url).json()
        self.assertEqual(result['items'][0]['category'], 'unknown')
        self.assertEqual(result['items'][0]['evidence'], {})
        self.assertNotIn('body', result['items'][0])
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(url + f'{job.pk}/review/', {}, format='json').status_code, 404)

    def test_review_is_idempotent_and_never_resends(self):
        job = self.job()
        job.delivery = 'bounce_reported'
        job.save()
        job.enrollment.stopped = True
        job.enrollment.save()
        url = f'/api/campaigns/{self.campaign.pk}/bounces/{job.pk}/review/'
        for _ in range(2): self.assertEqual(self.client.post(url, {}, format='json').status_code, 200)
        job.refresh_from_db()
        self.assertEqual(job.status, 'accepted')
        self.assertTrue(job.enrollment.stopped)
        self.assertEqual(Audit.objects.filter(action='Reviewed bounce evidence').count(), 1)

    def test_classification_does_not_invent_authentication_failure(self):
        self.assertEqual(classify('5.7.1', 'Rejected by policy'), 'policy')
        self.assertEqual(classify('5.7.26', 'DKIM failed'), 'authentication')
        self.assertEqual(classify('4.2.2', 'Quota exceeded'), 'mailbox_full')
        self.assertEqual(classify('', ''), 'unknown')

    def test_global_table_sort_and_search_and_invalid_fields(self):
        for collection, sort in [('campaigns','3'), ('senders','3'), ('accounts','1'), ('suppression','1')]:
            result = self.client.get('/api/state/', HTTP_X_ECHO_COMPACT='1', HTTP_X_ECHO_QUERIES=json.dumps({collection: {'sort':sort}}))
            self.assertEqual(result.status_code, 200, result.content)
        result = self.client.get('/api/state/', HTTP_X_ECHO_COMPACT='1', HTTP_X_ECHO_QUERIES=json.dumps({'campaigns': {'search':'not found'}}))
        self.assertEqual(result.json()['campaigns'], [])
        result = self.client.get('/api/state/', HTTP_X_ECHO_COMPACT='1', HTTP_X_ECHO_QUERIES=json.dumps({'campaigns': {'sort':'credential'}}))
        self.assertEqual(result.status_code, 400)

    def test_recipient_sorting(self):
        self.job()
        for sort in ['0', '-1', '2', '3', '4']:
            result = self.client.get(f'/api/read/campaigns/{self.campaign.pk}/contacts/?sort={sort}')
            self.assertEqual(result.status_code, 200, result.content)

    def test_search_finds_bounce_beyond_first_page(self):
        from .models import Enrollment
        job = self.job()
        job.delivery = 'bounce_reported'
        job.save()
        for index in range(30):
            enrollment = Enrollment.objects.create(campaign=self.campaign, sender=self.sender, email=f'person{index:02}@example.com')
            Outbound.objects.create(enrollment=enrollment, message_id=f'<extra{index}@example.com>', due_at=timezone.now(), subject='Test', status='accepted', delivery='bounce_reported')
        url = f'/api/campaigns/{self.campaign.pk}/bounces/'
        self.assertEqual(len(self.client.get(url).json()['items']), 25)
        result = self.client.get(url, {'search':'person29', 'sort':'email'}).json()
        self.assertEqual(result['total'], 1)
        self.assertEqual(result['items'][0]['email'], 'person29@example.com')
        self.assertEqual(self.client.get(url, {'sort':'credential'}).status_code, 400)
