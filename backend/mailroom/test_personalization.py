from django.test import TestCase
from .tests import MailroomTests
from .models import Contact, Enrollment
from .services import launch, make_outbound
from .personalization import personalize, values_for
from .transport import render_html
from django.utils import timezone


class PersonalizationTests(TestCase):
    setUp = MailroomTests.setUp

    def test_csv_values_snapshot_and_followup(self):
        contact = self.group.contacts.first()
        contact.name = ''
        contact.attributes = {'first_name': 'Alex', 'last_name': '', 'address': '<Main Street>'}
        contact.save()
        self.campaign.config['steps'][0].update(subject='Hi {{first_name}}', body='{{last_name}} {{address}} {{missing}}')
        self.campaign.config['steps'][1]['body'] = '{{address}}'
        self.campaign.save()
        launch(self.campaign, self.admin)
        enrollment = Enrollment.objects.get(campaign=self.campaign, email=contact.email)
        first = enrollment.outbound.get(step=0)
        self.assertEqual(first.subject, 'Hi Alex')
        self.assertEqual(first.body, ' <Main Street> ')
        contact.attributes = {'address': 'Changed later'}
        contact.save()
        followup = make_outbound(enrollment, 1, timezone.now())
        self.assertEqual(followup.body, '<Main Street>')
        html = render_html('<p>{{address}}</p>', '', values_for(enrollment))
        self.assertIn('&lt;Main Street&gt;', html)
        self.assertEqual(personalize('Hi {{first_name}}', {'first_name': ''}), 'Hi ')

    def test_group_import_preserves_columns_and_values(self):
        import uuid
        payload = {'patch': {'groups': [{'id': str(uuid.uuid4()), 'name': 'CSV', 'columns': ['email', 'first_name', 'address'], 'contacts': [{'email': 'csv@example.com', 'attributes': {'first_name': '', 'address': 'Main'}}]}]}}
        response = self.client.post('/api/mutate/', payload, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        contact = Contact.objects.get(email='csv@example.com')
        self.assertEqual(contact.attributes['address'], 'Main')
        self.assertEqual(contact.group.columns, ['email', 'first_name', 'address'])
        response = self.client.post('/api/audience/preview/', {'groupIds': [str(contact.group_id)]}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertIn('address', response.json()['columns'])
        self.assertNotIn('company', response.json()['columns'])
