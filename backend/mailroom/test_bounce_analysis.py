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


    def report_bytes(self, job, recipient='recipient@example.com'):
        report = EmailMessage()
        report.set_type('multipart/report')
        report['Message-ID'] = '<recovery@example.com>'
        status = EmailMessage()
        status.set_type('message/delivery-status')
        block = EmailMessage()
        block['Final-Recipient'] = 'rfc822; ' + recipient
        block['Action'] = 'failed'
        block['Status'] = '5.7.26'
        block['Diagnostic-Code'] = 'smtp; 550 DKIM verification failed'
        status.set_payload([block])
        original = EmailMessage()
        original.set_type('text/rfc822-headers')
        original.set_payload('Message-ID: ' + job.message_id)
        report.attach(status)
        report.attach(original)
        return report.as_bytes()

    def test_recovery_preserves_send_state_and_requires_exact_match(self):
        from unittest.mock import patch, MagicMock
        from django.core.cache import cache
        from .bounce_recovery import recover_report, recovery_key
        from .bounces import matched_evidence, explain
        job = self.job()
        job.delivery = 'bounce_reported'
        job.save()
        raw = self.report_bytes(job)
        self.assertIsNone(matched_evidence(raw, '<different@example.com>', job.enrollment.email))
        self.assertIsNone(matched_evidence(raw, job.message_id, 'other@example.com'))
        client = MagicMock()
        client.select.return_value = ('OK', [])
        client.uid.side_effect = [('OK', [b'7']), ('OK', [b'7 (RFC822.SIZE 2048)']), ('OK', [(b'7', raw)])]
        with patch('mailroom.bounce_recovery.imap', return_value=client):
            recover_report(str(job.pk))
        job.refresh_from_db()
        self.assertEqual(job.bounce_category, 'authentication')
        self.assertEqual(job.status, 'accepted')
        self.assertIsNone(job.bounce_reported_at)
        self.assertEqual(job.bounce_evidence['source'], 'Recovered from sender inbox')
        self.assertEqual(cache.get(recovery_key(job.pk))['state'], 'complete')
        self.assertEqual(explain(job.bounce_evidence, job.bounce_category)['smtpCode'], '550')
        client.select.assert_called_once_with('INBOX', readonly=True)
        self.assertEqual(client.uid.call_args.args[-1], '(BODY.PEEK[])')
        self.assertFalse(Suppression.objects.exists())

    def test_recovery_not_found_and_access_control(self):
        from unittest.mock import patch, MagicMock
        from django.core.cache import cache
        from .bounce_recovery import recover_report, recovery_key
        job = self.job()
        job.delivery = 'bounce_reported'
        job.save()
        client = MagicMock()
        client.select.return_value = ('OK', [])
        client.uid.return_value = ('OK', [b''])
        with patch('mailroom.bounce_recovery.imap', return_value=client):
            recover_report(str(job.pk))
        self.assertEqual(cache.get(recovery_key(job.pk))['state'], 'not_found')
        job.refresh_from_db()
        self.assertEqual(job.bounce_evidence, {})
        url = f'/api/campaigns/{self.campaign.pk}/bounces/{job.pk}/recover/'
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.post(url, {}, format='json').status_code, 404)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_recovery_request_deduplicates_tasks(self):
        from unittest.mock import patch
        from django.core.cache import cache
        from .bounce_recovery import recovery_key
        job = self.job()
        job.delivery = 'bounce_reported'
        job.save()
        cache.delete(recovery_key(job.pk) + ':lock')
        url = f'/api/campaigns/{self.campaign.pk}/bounces/{job.pk}/recover/'
        with patch('mailroom.bounce_recovery.recover_report.delay') as task:
            self.assertEqual(self.client.post(url, {}, format='json').status_code, 202)
            self.assertEqual(self.client.post(url, {}, format='json').status_code, 202)
            task.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.recovery_state, 'pending')


    def test_transport_rule_explanation_is_specific_and_bounded(self):
        from .bounces import explain
        value = explain({'status': '5.7.1', 'diagnostic': 'smtp;550 5.7.1 TRANSPORT.RULES.RejectMessage; rejected by organization policy'}, 'policy')
        self.assertEqual(value['title'], 'Rejected by an organization mail-flow rule')
        self.assertIn('SPF/DKIM', ' '.join(value['unknown']))
        self.assertIn('trace', ' '.join(value['nextSteps']))

    def test_bulk_is_scoped_and_does_not_change_sending(self):
        job = self.job()
        job.delivery = 'bounce_reported'
        job.recovery_state = 'not_found'
        job.save()
        url = f'/api/campaigns/{self.campaign.pk}/bounces/recover-all/'
        response = self.client.post(url, {}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['requested'], 1)
        job.refresh_from_db()
        self.assertEqual(job.recovery_state, 'pending')
        self.assertEqual(job.status, 'accepted')
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.post(url, {}, format='json').status_code, 404)

    def test_automatic_dispatch_queues_old_missing_report_once(self):
        from unittest.mock import patch
        from .bounce_recovery import dispatch_recoveries
        job = self.job()
        job.delivery = 'bounce_reported'
        job.save()
        with patch('mailroom.bounce_recovery.recover_report.delay') as task:
            with self.captureOnCommitCallbacks(execute=True):
                dispatch_recoveries()
            with self.captureOnCommitCallbacks(execute=True):
                dispatch_recoveries()
            task.assert_called_once_with(str(job.pk))
        job.refresh_from_db()
        self.assertEqual(job.recovery_state, 'queued')
        job.recovery_state = 'not_found'
        job.save()
        with patch('mailroom.bounce_recovery.recover_report.delay') as task:
            with self.captureOnCommitCallbacks(execute=True):
                dispatch_recoveries()
            task.assert_not_called()


    def test_missing_diagnostic_uses_report_body_not_returned_original(self):
        from email import policy
        from email.parser import BytesParser
        from .bounces import matched_evidence, explain
        job = self.job()
        report = BytesParser(policy=policy.default).parsebytes(self.report_bytes(job))
        block = next(p for p in report.walk() if p.get_content_type() == 'message/delivery-status').get_payload()[0]
        del block['Diagnostic-Code']
        block.replace_header('Status', '5.0.0')
        prose = EmailMessage()
        prose.set_content('Delivery failed.\n550 user unknown\nOriginal message follows\nDKIM failed in quoted marketing text')
        report.attach(prose)
        evidence = matched_evidence(report.as_bytes(), job.message_id, job.enrollment.email)
        self.assertEqual(evidence['diagnostic'], '550 user unknown')
        self.assertEqual(evidence['diagnosticSource'], 'report_body')
        self.assertNotIn('marketing', evidence['reportBody'])
        self.assertEqual(classify(evidence['status'], evidence['diagnostic']), 'recipient')
        self.assertIn('email body', explain(evidence, 'recipient')['basis'])

    def test_generic_status_does_not_claim_diagnostic_or_specific_cause(self):
        from .bounces import explain
        value = explain({'status': '5.0.0', 'diagnostic': '', 'bodyChecked': True}, 'unknown')
        self.assertEqual(value['title'], 'Permanent failure — reason not supplied')
        self.assertEqual(value['basis'], 'Provider status only')
        self.assertFalse(value['canDiagnose'])
        self.assertNotIn('diagnostic is shown below', ' '.join(value['confirmed']))

    def test_body_ignores_attached_original_and_multi_recipient_report(self):
        from .bounces import report_body_reason
        report = EmailMessage()
        report.set_type('multipart/report')
        original = EmailMessage()
        original.set_type('message/rfc822')
        inner = EmailMessage()
        inner.set_content('550 DKIM failed')
        original.set_payload([inner])
        report.attach(original)
        self.assertEqual(report_body_reason(report), ('', ''))
        prose = EmailMessage()
        prose.set_content('550 user unknown')
        report.attach(prose)
        status = EmailMessage()
        status.set_type('message/delivery-status')
        blocks = []
        for email in ['a@example.com', 'b@example.com']:
            block = EmailMessage()
            block['Final-Recipient'] = 'rfc822; ' + email
            blocks.append(block)
        status.set_payload(blocks)
        report.attach(status)
        self.assertEqual(report_body_reason(report), ('', ''))


    def test_html_body_fallback_and_one_time_upgrade(self):
        from unittest.mock import patch
        from .bounces import report_body_reason
        from .bounce_recovery import dispatch_recoveries
        report = EmailMessage()
        report.set_content('<p>550 mailbox full</p><blockquote>550 DKIM failed</blockquote><script>550 user unknown</script>', subtype='html')
        reason, body = report_body_reason(report)
        self.assertIn('550 mailbox full', reason)
        self.assertNotIn('DKIM', body)
        self.assertNotIn('user unknown', body)
        job = self.job()
        job.delivery = 'bounce_reported'
        job.recovery_state = 'complete'
        job.bounce_evidence = {'status': '5.0.0', 'diagnostic': ''}
        job.save()
        with patch('mailroom.bounce_recovery.recover_report.delay') as task:
            with self.captureOnCommitCallbacks(execute=True):
                dispatch_recoveries()
            task.assert_called_once_with(str(job.pk))
        job.refresh_from_db()
        job.recovery_state = 'complete'
        job.bounce_evidence['bodyChecked'] = True
        job.save()
        with patch('mailroom.bounce_recovery.recover_report.delay') as task:
            with self.captureOnCommitCallbacks(execute=True):
                dispatch_recoveries()
            task.assert_not_called()
