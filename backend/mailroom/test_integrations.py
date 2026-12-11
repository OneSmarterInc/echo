import hashlib
import uuid
from datetime import timedelta
from django.test import TestCase, override_settings
from django.utils import timezone
from . import tests as fixtures
from .models import APIKey, Campaign, Group, Sender, CampaignTestBatch
from .integration_api import SCOPES


class IntegrationTests(TestCase):
    setUp = fixtures.MailroomTests.setUp

    def key(self, owner=None, scopes=None):
        owner = owner or self.admin
        token = 'echo_test_' + uuid.uuid4().hex[:8] + '.secret-random-for-test'
        key = APIKey.objects.create(owner=owner, name='Integration', prefix=token.split('.')[0], digest=hashlib.sha256(token.encode()).hexdigest(), scopes=scopes if scopes is not None else SCOPES, expires_at=timezone.now()+timedelta(days=7))
        self.client.force_authenticate(None)
        self.client.credentials(HTTP_AUTHORIZATION='Bearer ' + token)
        return key

    def post(self, path, data, token=None):
        return self.client.post('/api/v1/' + path, data, format='json', HTTP_IDEMPOTENCY_KEY=token or str(uuid.uuid4()))

    def test_keys_are_expiring_revocable_and_do_not_authorize_portal(self):
        key = self.key()
        self.assertEqual(self.client.get('/api/v1/groups/').status_code, 200)
        self.assertEqual(self.client.get('/api/state/').status_code, 403)
        self.assertEqual(self.client.get('/api/integration-keys/').status_code, 403)
        key.revoked_at = timezone.now()
        key.save()
        self.assertEqual(self.client.get('/api/v1/groups/').status_code, 401)
        key.revoked_at, key.expires_at = None, timezone.now()-timedelta(seconds=1)
        key.save()
        self.assertEqual(self.client.get('/api/v1/groups/').status_code, 401)

    def test_scope_and_staff_owner_are_account_scoped(self):
        other = Group.objects.create(owner=self.other, name='Private')
        self.key(scopes=['groups:read'])
        result = self.client.get('/api/v1/groups/').json()
        self.assertEqual([row['id'] for row in result['items']], [str(self.group.pk)])
        self.assertEqual(self.client.get(f'/api/v1/groups/{other.pk}/').status_code, 404)
        self.assertEqual(self.post('groups/', {'name': 'Forbidden'}).status_code, 403)

    def test_group_create_idempotent_and_secrets_omitted(self):
        key = self.key()
        payload = {'name': 'API audience', 'contacts': [{'email': 'new@example.com', 'name': 'New'}]}
        token = str(uuid.uuid4())
        first = self.post('groups/', payload, token)
        self.assertEqual(first.status_code, 201, first.data)
        second = self.post('groups/', payload, token)
        self.assertEqual(second.data, first.data)
        self.assertEqual(second['Idempotency-Replayed'], 'true')
        self.assertEqual(Group.objects.filter(name='API audience').count(), 1)
        self.assertEqual(first.data['createdVia'], 'api')
        self.assertEqual(first.data['apiKeyId'], str(key.pk))
        self.assertEqual(self.post('groups/', {**payload, 'name': 'Changed'}, token).status_code, 409)

    def test_key_issue_shows_secret_once(self):
        response = self.client.post('/api/integration-keys/', {'name': 'Partner', 'ownerId': self.other.pk, 'scopes': ['campaigns:read'], 'expiresAt': (timezone.now()+timedelta(days=30)).isoformat()}, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        secret = response.data['key']
        row = APIKey.objects.get(pk=response.data['item']['id'])
        self.assertNotEqual(row.digest, secret)
        self.assertEqual(row.digest, hashlib.sha256(secret.encode()).hexdigest())
        listing = self.client.get('/api/integration-keys/')
        self.assertNotIn(secret, str(listing.data))
        self.assertNotIn(row.digest, str(listing.data))

    @override_settings(MAIL_HOST_ALLOWLIST=['smtp.example.com', 'imap.example.com'])
    def test_sender_creation_requires_approved_hosts_and_encrypts_secret(self):
        self.key(owner=self.other)
        payload = {'name': 'Partner', 'email': 'partner@example.com', 'host': 'smtp.example.com', 'imap': 'imap.example.com', 'password': 'private-mail-password', 'port': 465}
        response = self.post('senders/', payload)
        self.assertEqual(response.status_code, 201, response.data)
        sender = Sender.objects.get(pk=response.data['id'])
        self.assertEqual(sender.created_by_id, self.other.pk)
        self.assertEqual(list(sender.users.values_list('pk', flat=True)), [self.other.pk])
        self.assertNotIn(payload['password'], str(response.data))
        self.assertNotIn(payload['password'], sender.credential)
        self.assertEqual(sender.status, 'Not connected')
        response = self.post('senders/', {**payload, 'email': 'other2@example.com', 'host': '127.0.0.1'})
        self.assertEqual(response.status_code, 400)

    def test_assigned_mailbox_cannot_be_reconfigured_or_stolen(self):
        self.sender.users.add(self.other)
        self.key(owner=self.other)
        response = self.client.patch(f'/api/v1/senders/{self.sender.pk}/', {'password': 'changed'}, format='json', HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()))
        self.assertEqual(response.status_code, 403)

    def draft(self):
        self.sender.users.add(self.admin)
        payload = {'name': 'API campaign', 'senderIds': [str(self.sender.pk)], 'recipients': [{'email': 'controlled@example.com'}], 'steps': [{'subject': 'Hello', 'body': 'Message', 'delay': 0}], 'timezone': 'UTC', 'windowStart': '00:00', 'windowEnd': '23:59', 'weekdays': False, 'interval': 600}
        response = self.post('campaigns/', payload)
        self.assertEqual(response.status_code, 201, response.data)
        return Campaign.objects.get(pk=response.data['id'])

    def test_campaign_test_is_durable_idempotent_and_separate_from_campaign(self):
        self.key()
        campaign = self.draft()
        token = str(uuid.uuid4())
        path = f'campaigns/{campaign.pk}/tests/'
        response = self.post(path, {'emails': ['test@example.com'], 'stepIndex': 0}, token)
        self.assertEqual(response.status_code, 202, response.data)
        again = self.post(path, {'emails': ['test@example.com'], 'stepIndex': 0}, token)
        self.assertEqual(response.data, again.data)
        self.assertEqual(CampaignTestBatch.objects.count(), 1)
        self.assertEqual(campaign.enrollments.count(), 0)
        self.assertEqual(self.client.get('/api/v1/tests/' + response.data['id'] + '/').status_code, 200)

    def test_campaign_cannot_reference_other_account_group_even_with_staff_key(self):
        foreign = Group.objects.create(owner=self.other, name='Private')
        self.sender.users.add(self.admin)
        self.key()
        response = self.post('campaigns/', {'name':'Bad', 'senderIds':[str(self.sender.pk)], 'groupIds':[str(foreign.pk)], 'steps':[{'subject':'Hi','body':'Hello'}]})
        self.assertEqual(response.status_code, 403, response.data)

    def test_launch_pause_resume_preserves_sent_ledger_and_provenance(self):
        self.key()
        campaign = self.draft()
        response = self.post(f'campaigns/{campaign.pk}/actions/launch/', {})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(campaign.enrollments.count(), 1)
        for action in ['pause', 'resume']:
            response = self.post(f'campaigns/{campaign.pk}/actions/{action}/', {})
            self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(campaign.enrollments.count(), 1)
        status = self.client.get(f'/api/v1/campaigns/{campaign.pk}/status/')
        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.data['accepted'], 0)

    def test_missing_idempotency_and_unknown_fields_rejected(self):
        self.key()
        self.assertEqual(self.client.post('/api/v1/groups/', {'name':'No token'}, format='json').status_code, 400)
        self.assertEqual(self.post('groups/', {'name':'Bad', 'ownerId':str(self.other.pk)}).status_code, 400)

    def test_public_docs_and_contracts_do_not_require_key(self):
        self.client.credentials()
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get('/api/v1/docs/').status_code, 200)
        schema = self.client.get('/api/v1/schema/')
        self.assertEqual(schema.status_code, 200)
        self.assertIn('campaigns', schema.data['resources'])

    def test_shared_sender_connection_test_cannot_enable_paused_mailbox(self):
        self.sender.users.add(self.other)
        self.sender.status = 'Paused'
        self.sender.save(update_fields=['status'])
        self.key(owner=self.other)
        result = self.post(f'senders/{self.sender.pk}/test/', {})
        self.assertEqual(result.status_code, 404)
        self.sender.refresh_from_db()
        self.assertEqual(self.sender.status, 'Paused')

    def test_owned_template_resolves_step_and_foreign_template_is_rejected(self):
        from .models import Template
        self.key()
        campaign = self.draft()
        template = Template.objects.create(owner=self.admin, content={'name':'Reusable', 'subject':'Template subject', 'body':'Template body', 'format':'text'})
        result = self.client.patch(f'/api/v1/campaigns/{campaign.pk}/', {'steps':[{'templateId':str(template.pk)}]}, format='json', HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()))
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.data['steps'][0]['subject'], 'Template subject')
        template.owner = self.other
        template.save(update_fields=['owner'])
        result = self.client.patch(f'/api/v1/campaigns/{campaign.pk}/', {'steps':[{'templateId':str(template.pk)}]}, format='json', HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()))
        self.assertEqual(result.status_code, 404)

    def test_collection_and_detail_reject_unsupported_methods_cleanly(self):
        self.key()
        for method, path in [('patch', 'groups/'), ('delete', 'groups/'), ('post', f'groups/{self.group.pk}/'), ('patch', 'inbox/')]:
            response = getattr(self.client, method)('/api/v1/' + path, {}, format='json', HTTP_IDEMPOTENCY_KEY='unsupported-method')
            self.assertEqual(response.status_code, 405, response.content)
