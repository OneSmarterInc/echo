"""Page projections must stay bounded and enforce deep-link ownership."""
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext

from . import tests as fixtures
from .models import Campaign, Group


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class PageProjectionTests(TestCase):
    setUp = fixtures.MailroomTests.setUp

    def page(self, collections, **headers):
        return self.client.get('/api/state/', HTTP_X_ECHO_PROJECTION='workspace',
                               HTTP_X_ECHO_COLLECTIONS=collections, **headers)

    def test_accounts_bootstrap_does_not_query_unrelated_collections(self):
        with CaptureQueriesContext(connection) as queries:
            response = self.page('accounts')
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertEqual(data['loadedCollections'], ['accounts'])
        self.assertEqual(set(data['pagination']), {'accounts'})
        for collection in ['campaigns', 'groups', 'templates', 'conversations', 'queue', 'suppression', 'activity']:
            self.assertEqual(data[collection], [])
        self.assertIsNone(data['draft'])
        sql = ' '.join(query['sql'].lower() for query in queries)
        for table in ['mailroom_outbound', 'mailroom_enrollment', 'mailroom_campaign',
                      'mailroom_group', 'mailroom_contact', 'mailroom_template',
                      'mailroom_incoming', 'mailroom_audit', 'mailroom_draft',
                      'mailroom_suppression', 'mailroom_sendreservation']:
            self.assertNotIn('"' + table + '"', sql)

    def test_campaign_deep_link_adds_owned_record_outside_first_page(self):
        from datetime import timedelta
        from django.utils import timezone
        Campaign.objects.filter(pk=self.campaign.pk).update(created=timezone.now() - timedelta(days=1))
        Campaign.objects.bulk_create([
            Campaign(owner=self.admin, name=f'New campaign {index}', config=self.config)
            for index in range(55)
        ])
        response = self.page('campaigns', HTTP_X_ECHO_CAMPAIGN=str(self.campaign.pk))
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertEqual(len(data['campaigns']), 51)
        self.assertIn(str(self.campaign.pk), [row['id'] for row in data['campaigns']])
        self.assertEqual(data['pagination']['campaigns']['total'], 56)
        self.assertEqual(set(data['loadedCollections']), {'accounts', 'campaigns'})

    def test_campaign_and_group_deep_links_cannot_cross_account_scope(self):
        self.client.force_authenticate(self.other)
        for collection, header, identifier in [
            ('campaigns', 'HTTP_X_ECHO_CAMPAIGN', self.campaign.pk),
            ('groups', 'HTTP_X_ECHO_GROUP', self.group.pk),
        ]:
            self.assertEqual(self.page(collection, **{header: str(identifier)}).status_code, 404)

    def test_group_deep_link_is_loaded_without_contact_payload(self):
        Group.objects.bulk_create([Group(owner=self.admin, name=f'A group {index:03}') for index in range(55)])
        response = self.page('groups', HTTP_X_ECHO_GROUP=str(self.group.pk))
        self.assertEqual(response.status_code, 200, response.content)
        target = next(item for item in response.json()['groups'] if item['id'] == str(self.group.pk))
        self.assertEqual(target['contactCount'], 1)
        self.assertEqual(target['contacts'], [])
        self.assertEqual(len(response.json()['groups']), 51)

    def test_invalid_selection_and_identifier_fail_without_broadening_scope(self):
        self.assertEqual(self.page('campaigns,secrets').status_code, 400)
        self.assertEqual(self.page('campaigns', HTTP_X_ECHO_CAMPAIGN='not-a-uuid').status_code, 400)

    def test_deleted_campaign_cannot_be_loaded_by_deep_link(self):
        from django.utils import timezone
        self.campaign.deleted_at = timezone.now()
        self.campaign.save(update_fields=['deleted_at'])
        self.assertEqual(self.page('campaigns', HTTP_X_ECHO_CAMPAIGN=str(self.campaign.pk)).status_code, 404)

    def test_conversation_deep_link_loads_off_page_and_enforces_owner(self):
        from datetime import timedelta
        from django.utils import timezone
        from .models import Enrollment, Incoming
        target = Enrollment.objects.create(campaign=self.campaign, sender=self.sender, email='old@example.com')
        incoming = Incoming.objects.create(enrollment=target, message_id='<old@example.com>', body='Old reply')
        Incoming.objects.filter(pk=incoming.pk).update(received_at=timezone.now()-timedelta(days=1))
        for index in range(51):
            enrollment = Enrollment.objects.create(campaign=self.campaign, sender=self.sender, email=f'new{index}@example.com')
            Incoming.objects.create(enrollment=enrollment, message_id=f'<new{index}@example.com>', body='New reply')
        result = self.page('conversations', HTTP_X_ECHO_CONVERSATION=str(target.pk))
        self.assertEqual(result.status_code, 200, result.content)
        self.assertEqual(len(result.json()['conversations']), 51)
        self.assertIn(str(target.pk), [row['id'] for row in result.json()['conversations']])
        self.client.force_authenticate(self.other)
        self.assertEqual(self.page('conversations', HTTP_X_ECHO_CONVERSATION=str(target.pk)).status_code, 404)
