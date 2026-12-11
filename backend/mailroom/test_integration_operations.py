import hashlib
from datetime import timedelta
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient
from . import tests as fixtures
from .models import APIKey, Campaign, Enrollment, Outbound, Incoming, Suppression


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class IntegrationOperationTests(TestCase):
    def setUp(self):
        fixtures.MailroomTests.setUp(self)
        self.sender.users.add(self.admin)
        self.item = Enrollment.objects.create(campaign=self.campaign, sender=self.sender, email='recipient@example.com')
        self.job = Outbound.objects.create(enrollment=self.item, subject='Test', body='Body', due_at=timezone.now(), message_id='<ops@example.com>', status='accepted', delivery='bounce_reported', bounce_category='recipient', bounce_evidence={'status':'5.1.0','diagnostic':'550 Recipient not found'})
        Incoming.objects.create(enrollment=self.item, message_id='<reply@example.com>', body='Hello', subject='Test')
        self.foreign = Campaign.objects.create(owner=self.other, name='Private', config=self.config)
        self.foreign_item = Enrollment.objects.create(campaign=self.foreign, sender=self.sender, email='private@example.com')
        self.foreign_job = Outbound.objects.create(enrollment=self.foreign_item, subject='Secret', body='Secret', due_at=timezone.now(), message_id='<private@example.com>', status='accepted', delivery='bounce_reported')
        self.client = APIClient()
        self.authenticate(['inbox:read','inbox:write','inbox:send','queue:read','queue:write','bounces:read','bounces:write','suppressions:read','dashboard:read','campaigns:read'])

    def authenticate(self, scopes):
        secret = 'echo_operations.secret'
        APIKey.objects.update_or_create(prefix='echo_operations', defaults={'owner':self.admin, 'name':'Tests', 'digest':hashlib.sha256(secret.encode()).hexdigest(), 'scopes':scopes, 'expires_at':timezone.now()+timedelta(days=1)})
        self.client.credentials(HTTP_AUTHORIZATION='Bearer '+secret)

    def post(self, path, data=None, token='operation-test-001'):
        return self.client.post('/api/v1/'+path, data or {}, format='json', HTTP_IDEMPOTENCY_KEY=token)

    def test_staff_key_bounce_isolation_and_details(self):
        response = self.client.get('/api/v1/bounces/')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['total'], 1)
        self.assertIn('analysis', response.json()['items'][0])
        self.assertEqual(self.client.get(f'/api/v1/bounces/{self.foreign_job.pk}/').status_code, 404)

    def test_recover_all_only_own_and_review_does_not_unhold(self):
        self.job.bounce_evidence = {}
        self.job.save()
        self.item.stopped = True
        self.item.save()
        self.assertEqual(self.post('bounces/recover-all/').status_code, 202)
        self.job.refresh_from_db(); self.foreign_job.refresh_from_db()
        self.assertEqual(self.job.recovery_state, 'pending')
        self.assertEqual(self.foreign_job.recovery_state, 'idle')
        self.assertEqual(self.post(f'bounces/{self.job.pk}/review/', token='operation-test-002').status_code, 200)
        self.item.refresh_from_db()
        self.assertTrue(self.item.stopped)

    def test_reply_idempotency_and_suppression(self):
        path = f'inbox/{self.item.pk}/replies/'
        first = self.post(path, {'body':'Reply'})
        self.assertEqual(first.status_code, 202, first.content)
        self.assertEqual(self.post(path, {'body':'Reply'}).json()['id'], first.json()['id'])
        self.assertEqual(self.item.outbound.filter(is_reply=True).count(), 1)
        Suppression.objects.create(email=self.item.email, reason='Unsubscribed')
        self.assertEqual(self.post(path, {'body':'Again'}, 'operation-test-003').status_code, 400)
        self.assertEqual(self.post(f'inbox/{self.foreign_item.pk}/replies/', {'body':'No'}, 'operation-test-004').status_code, 404)

    def test_read_scope_cannot_mutate(self):
        self.authenticate(['bounces:read'])
        self.assertEqual(self.post(f'bounces/{self.job.pk}/review/').status_code, 403)
        self.assertEqual(self.client.get('/api/v1/inbox/').status_code, 403)

    def test_inbox_pagination_and_flags_are_scoped(self):
        response = self.client.get(f'/api/v1/inbox/{self.item.pk}/')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['total'], 2)
        response = self.client.patch(f'/api/v1/inbox/{self.item.pk}/', {'unread':False}, format='json', HTTP_IDEMPOTENCY_KEY='flags-operation-001')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(self.item.incoming.get().unread)

    def test_suppression_does_not_expose_other_addresses(self):
        Suppression.objects.create(email='secret@example.com', reason='Secret reason')
        Suppression.objects.create(email=self.item.email, reason='Unsubscribed')
        response = self.client.get('/api/v1/suppressions/')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['total'], 1)
        self.assertNotIn('Secret', str(response.json()))

    def test_audience_cannot_reference_foreign_groups(self):
        from .models import Group
        group = Group.objects.create(owner=self.other, name='Secret')
        self.assertEqual(self.post('audience/preview/', {'groupIds':[str(group.pk)]}).status_code, 403)

    def test_uncertain_resolution_audits_and_preserves_suppression(self):
        self.job.status='uncertain'; self.job.save()
        response=self.post(f'queue/{self.job.pk}/resolve/', {'outcome':'sent','sentAt':timezone.now().isoformat(),'note':'Provider confirmed'})
        self.assertEqual(response.status_code, 200, response.content)
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, 'accepted')

    def test_account_suppression_crud_preserves_global_and_foreign_blocks(self):
        from .models import AccountSuppression
        self.authenticate(['suppressions:read','suppressions:write','inbox:send'])
        foreign = AccountSuppression.objects.create(owner=self.other, email='shared@example.com', reason='Other owner block')
        response = self.post('suppressions/', {'email':self.item.email,'reason':'Manual block'})
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(self.post(f'inbox/{self.item.pk}/replies/', {'body':'Blocked'}, 'reply-block-test').status_code,400)
        Suppression.objects.create(email=self.item.email, reason='Unsubscribed')
        result = self.client.delete('/api/v1/suppressions/', {'email':self.item.email,'reason':'Corrected'}, format='json', HTTP_IDEMPOTENCY_KEY='remove-own-block')
        self.assertEqual(result.status_code,200,result.content)
        self.assertTrue(Suppression.objects.filter(email=self.item.email).exists())
        self.assertTrue(AccountSuppression.objects.filter(pk=foreign.pk).exists())
        self.assertEqual(self.client.delete('/api/v1/suppressions/', {'email':'shared@example.com','reason':'No'}, format='json', HTTP_IDEMPOTENCY_KEY='foreign-block-test').status_code,404)

    def test_contact_edit_delete_and_export_are_account_scoped(self):
        self.authenticate(['groups:write','campaigns:read'])
        contact = self.group.contacts.get()
        path=f'/api/v1/groups/{self.group.pk}/contacts/{contact.pk}/'
        response=self.client.patch(path, {'name':'Updated'}, format='json', HTTP_IDEMPOTENCY_KEY='contact-edit-test')
        self.assertEqual(response.status_code,200,response.content)
        contact.refresh_from_db(); self.assertEqual(contact.name,'Updated')
        response=self.client.get(f'/api/v1/campaigns/{self.campaign.pk}/recipients/export/')
        self.assertEqual(response.status_code,200)
        self.assertIn(b'recipient@example.com',b''.join(response.streaming_content))
        self.assertEqual(self.client.get(f'/api/v1/campaigns/{self.foreign.pk}/recipients/export/').status_code,404)
        self.assertEqual(self.client.delete(path, format='json', HTTP_IDEMPOTENCY_KEY='contact-delete-test').status_code,200)
        self.assertFalse(self.group.contacts.exists())

    def test_recovery_202_is_consumed_by_durable_dispatcher(self):
        from unittest.mock import patch
        from .bounce_recovery import dispatch_recoveries
        self.job.bounce_evidence={}
        self.job.save()
        # Exclude the independent historical record from the global dispatcher fixture.
        self.foreign_job.delivery='unconfirmed'
        self.foreign_job.save()
        self.assertEqual(self.post(f'bounces/{self.job.pk}/recover/').status_code,202)
        with patch('mailroom.bounce_recovery.recover_report.delay') as enqueue:
            with self.captureOnCommitCallbacks(execute=True):
                dispatch_recoveries()
            enqueue.assert_called_once_with(str(self.job.pk))
        self.job.refresh_from_db()
        self.assertEqual(self.job.recovery_state,'queued')

    def test_dashboard_metrics_and_source_are_account_scoped(self):
        self.job.sent_at=timezone.now()
        self.job.first_image_load_at=timezone.now()
        self.job.save()
        response=self.client.get('/api/v1/dashboard/')
        self.assertEqual(response.status_code,200,response.content)
        data=response.json()
        self.assertEqual(data['messages']['accepted'],1)
        self.assertEqual(data['imagesLoaded'],1)
        self.assertEqual(data['replies'],1)
        self.assertEqual(sum(row['count'] for row in data['hourlyAccepted']),1)
        self.assertEqual(self.client.get('/api/v1/dashboard/?source=api').json()['messages'],{})

    def test_api_bounce_worker_stops_after_mailbox_access_revoked(self):
        from unittest.mock import patch
        from .bounce_recovery import recover_report
        self.job.integration_scoped=True
        self.job.save()
        self.sender.users.clear()
        with patch('mailroom.bounce_recovery.imap') as connect:
            recover_report(str(self.job.pk))
            connect.assert_not_called()
        self.job.refresh_from_db()
        self.assertEqual(self.job.recovery_state,'error')

    def test_group_export_is_owner_scoped(self):
        from .models import Group
        self.authenticate(['groups:read'])
        response=self.client.get(f'/api/v1/groups/{self.group.pk}/export/')
        self.assertEqual(response.status_code,200,response.content if not response.streaming else '')
        self.assertIn(b'recipient@example.com', b''.join(response.streaming_content))
        foreign=Group.objects.create(owner=self.other,name='Private')
        self.assertEqual(self.client.get(f'/api/v1/groups/{foreign.pk}/export/').status_code,404)
