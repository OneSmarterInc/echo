from django.test import TestCase, override_settings
from . import tests as fixtures
from .models import Campaign


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class SourceDashboardTests(TestCase):
    setUp = fixtures.MailroomTests.setUp

    def test_source_filters_metrics_and_preserves_account_scope(self):
        self.campaign.status = 'Running'
        self.campaign.save()
        Campaign.objects.create(owner=self.admin, name='API owned', status='Running', created_via='api')
        Campaign.objects.create(owner=self.other, name='Other API', status='Running', created_via='api')
        base = '/api/dashboard/?from=2026-12-01&to=2026-12-11&source='
        self.assertEqual(self.client.get(base + 'all').json()['metrics']['activeCampaigns'], 3)
        self.assertEqual(self.client.get(base + 'api').json()['metrics']['activeCampaigns'], 2)
        self.assertEqual(self.client.get(base + 'portal').json()['metrics']['activeCampaigns'], 1)
        self.assertEqual(self.client.get(base + 'anything').status_code, 400)
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get(base + 'api').json()['metrics']['activeCampaigns'], 1)
        self.assertEqual(self.client.get(base + 'portal').json()['metrics']['activeCampaigns'], 0)

    def test_api_campaign_capacity_includes_its_portal_created_sender_once(self):
        for index in range(2):
            campaign = Campaign.objects.create(owner=self.admin, name=f'API {index}', status='Running', created_via='api')
            campaign.senders.add(self.sender)
        response = self.client.get('/api/dashboard/?from=2026-12-01&to=2026-12-11&source=api')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['metrics']['capacity'], self.sender.limit)
