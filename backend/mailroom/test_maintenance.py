import json
from datetime import timedelta
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient
from . import tests as fixtures
from .models import Audit, Contact, Enrollment, Outbound, Suppression
from .services import launch


class MaintenanceTests(TestCase):
    setUp = fixtures.MailroomTests.setUp

    def uncertain(self):
        launch(self.campaign, self.admin)
        job = Outbound.objects.get()
        job.status = 'uncertain'
        job.save()
        return job

    def test_password_change_keeps_this_session_and_ends_another(self):
        current, other = APIClient(), APIClient()
        from .models import Authenticator
        Authenticator.objects.create(user=self.other, enabled=True, version=1)
        current.force_login(self.other)
        other.force_login(self.other)
        for browser in (current, other):
            session = browser.session
            session['mfa_version'] = 1
            session.save()
        payload = {'currentPassword': 'test-password-long', 'newPassword': 'new-secure-example-password-88331'}
        response = current.post('/api/account/password/', payload, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(current.get('/api/state/').status_code, 200)
        self.assertEqual(other.get('/api/state/').status_code, 403)
        self.other.refresh_from_db()
        self.assertTrue(self.other.check_password(payload['newPassword']))
        audit = Audit.objects.get(action='Changed own password')
        recorded = json.dumps({'action': audit.action, 'details': audit.details})
        for secret in payload.values():
            self.assertNotIn(secret, recorded)

    def test_wrong_password_and_weak_new_password_rejected(self):
        self.client.force_authenticate(self.other)
        for old, new in [('wrong', 'a-new-long-password-991'), ('test-password-long', '123')]:
            response = self.client.post('/api/account/password/', {'currentPassword': old, 'newPassword': new}, format='json')
            self.assertEqual(response.status_code, 400)
        self.assertFalse(Audit.objects.filter(action='Changed own password').exists())

    def test_password_requires_session_csrf_and_is_throttled(self):
        anonymous = APIClient()
        self.assertEqual(anonymous.post('/api/account/password/', {}).status_code, 403)
        browser = APIClient(enforce_csrf_checks=True)
        browser.force_login(self.other)
        self.assertEqual(browser.post('/api/account/password/', {}).status_code, 403)
        for _ in range(5):
            response = self.client.post('/api/account/password/', {'currentPassword': 'wrong', 'newPassword': 'new-password'}, format='json')
            self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.post('/api/account/password/', {}, format='json').status_code, 429)

    def test_resolve_sent_schedules_once_and_audits(self):
        job = self.uncertain()
        url = f'/api/queue/{job.pk}/resolve/'
        payload = {'outcome': 'sent', 'sentAt': (timezone.now()-timedelta(minutes=1)).isoformat(), 'note': 'Provider log confirmed submission'}
        response = self.client.post(url, payload, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        job.refresh_from_db()
        self.assertEqual(job.status, 'accepted')
        self.assertTrue(Outbound.objects.filter(step=1, status='queued').exists())
        self.assertEqual(self.client.post(url, payload, format='json').status_code, 400)
        self.assertEqual(Audit.objects.filter(action='Resolved uncertain submission').count(), 1)

    def test_resolve_not_sent_owner_can_retry(self):
        job = self.uncertain()
        self.campaign.owner = self.other
        self.campaign.save()
        self.client.force_authenticate(self.other)
        response = self.client.post(f'/api/queue/{job.pk}/resolve/', {'outcome': 'not_sent', 'note': 'Provider confirmed no submission'}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        job.refresh_from_db()
        self.assertEqual(job.status, 'queued')
        self.assertIsNone(job.sent_at)

    def test_resolution_access_and_validation(self):
        job = self.uncertain()
        url = f'/api/queue/{job.pk}/resolve/'
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.post(url, {'outcome': 'not_sent', 'note': 'Review'}, format='json').status_code, 404)
        self.client.force_authenticate(self.admin)
        for data in [{'outcome': 'sent', 'note': 'No timestamp'}, {'outcome': 'not_sent'}, {'outcome': 'sent', 'note': 'Future', 'sentAt': (timezone.now()+timedelta(days=1)).isoformat()}]:
            self.assertEqual(self.client.post(url, data, format='json').status_code, 400)
        Suppression.objects.create(email=job.enrollment.email, reason='Unsubscribed')
        self.assertEqual(self.client.post(url, {'outcome': 'not_sent', 'note': 'Review'}, format='json').status_code, 400)
        job.refresh_from_db()
        self.assertEqual(job.status, 'uncertain')

    def test_remove_contact_scope_and_preserve_enrollment(self):
        self.uncertain()
        contact = Contact.objects.get(group=self.group)
        url = f'/api/contacts/{contact.pk}/delete/'
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.post(url, {}, format='json').status_code, 404)
        self.group.owner = self.other
        self.group.save()
        revision = self.group.revision
        response = self.client.post(url, {}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(Contact.objects.filter(pk=contact.pk).exists())
        self.assertEqual(Enrollment.objects.count(), 1)
        self.group.refresh_from_db()
        self.assertEqual(self.group.revision, revision+1)
        self.assertTrue(Audit.objects.filter(action='Removed contact from group', actor=self.other).exists())

    def test_suppression_admin_removal_and_unsubscribe_protection(self):
        Suppression.objects.create(email='blocked@example.com', reason='Recipient rejected')
        url = '/api/suppressions/remove/'
        data = {'email': 'blocked@example.com', 'reason': 'Reviewed wrong policy classification'}
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.post(url, data, format='json').status_code, 403)
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.post(url, data, format='json').status_code, 200)
        self.assertFalse(Suppression.objects.exists())
        self.assertEqual(Audit.objects.get(action='Removed suppression').details['previousReason'], 'Recipient rejected')
        Suppression.objects.create(email='blocked@example.com', reason='Unsubscribed')
        self.assertEqual(self.client.post(url, data, format='json').status_code, 403)
        self.assertTrue(Suppression.objects.exists())

    def test_unsubscribe_promotes_existing_manual_block_to_protected(self):
        job = self.uncertain()
        Suppression.objects.create(email=job.enrollment.email, reason='Manual block')
        response = APIClient().post(f'/api/unsubscribe/{job.enrollment.token}/')
        self.assertEqual(response.status_code, 200)
        response = self.client.post('/api/suppressions/remove/', {'email': job.enrollment.email, 'reason': 'Attempt removal'}, format='json')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Suppression.objects.get().reason, 'Unsubscribed')
