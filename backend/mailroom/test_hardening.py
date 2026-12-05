import io
from unittest.mock import patch
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core import mail
from django.core.management import call_command, CommandError
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from . import tests as fixtures
from .models import AlertPreference, Audit, Contact, Sender, Campaign, Outbound
from .transport import encrypt, decrypt
from .services import launch


class HardeningTests(TestCase):
    setUp = fixtures.MailroomTests.setUp

    def test_state_defaults_to_bounded_read_and_write_responses(self):
        Contact.objects.bulk_create([Contact(group=self.group, email=f'bounded{i}@example.com') for i in range(120)])
        for headers in [{}, {'HTTP_X_ECHO_COMPACT': '0'}, {'HTTP_X_ECHO_COMPACT': '1'}]:
            response = self.client.get('/api/state/', **headers)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['groups'][0]['contacts'], [])
            self.assertEqual(response.json()['groups'][0]['contactCount'], 121)
            self.assertIn('pagination', response.json())
        response = self.client.post('/api/mutate/', {'patch': {'groups': [{'id': str(self.group.pk), 'name': 'Renamed'}]}}, format='json')
        self.assertEqual(response.json()['groups'][0]['contacts'], [])
        self.assertLess(len(response.content), 20000)

    def test_draft_typing_does_not_write_audit_rows(self):
        before = Audit.objects.count()
        for i in range(5):
            response = self.client.post('/api/mutate/', {'patch': {'draft': {**self.config, 'name': f'Draft {i}'}}}, format='json')
            self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(Audit.objects.count(), before)

    def test_rotation_preserves_credential_and_supports_new_key_only(self):
        key_a, key_b = Fernet.generate_key().decode(), Fernet.generate_key().decode()
        with override_settings(CREDENTIAL_KEY=key_a):
            self.sender.credential = encrypt('synthetic-secret')
            self.sender.save()
        with override_settings(CREDENTIAL_KEY=key_b+','+key_a):
            call_command('rotate_credentials', stdout=io.StringIO())
        self.sender.refresh_from_db()
        with override_settings(CREDENTIAL_KEY=key_b):
            self.assertEqual(decrypt(self.sender.credential), 'synthetic-secret')
        with override_settings(CREDENTIAL_KEY=key_a), self.assertRaises(InvalidToken):
            decrypt(self.sender.credential)

    def test_rotation_wrong_key_rolls_back_and_dry_run_does_not_write(self):
        original = self.sender.credential
        call_command('rotate_credentials', dry_run=True, stdout=io.StringIO())
        self.sender.refresh_from_db()
        self.assertEqual(self.sender.credential, original)
        with override_settings(CREDENTIAL_KEY=Fernet.generate_key().decode()), self.assertRaises(CommandError):
            call_command('rotate_credentials', stdout=io.StringIO())
        self.sender.refresh_from_db()
        self.assertEqual(self.sender.credential, original)

    def test_unknown_status_values_rejected_by_database(self):
        launch(self.campaign, self.admin)
        for model, field in [(Sender, 'status'), (Campaign, 'status'), (Outbound, 'status'), (Outbound, 'delivery')]:
            with self.subTest(model=model, field=field):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    model.objects.update(**{field: 'typo-invalid'})

    def test_scheduled_tasks_have_short_expiry(self):
        self.assertEqual(settings.CELERY_BEAT_SCHEDULE['dispatch']['options']['expires'], 9)
        self.assertEqual(settings.CELERY_BEAT_SCHEDULE['sync']['options']['expires'], 55)

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend', EMAIL_HOST='smtp.example.invalid', DEFAULT_FROM_EMAIL='alerts@example.com', ALERT_RECIPIENTS=['ammar@onesmarter.com'])
    def test_alert_preferences_roundtrip_and_routing(self):
        self.admin.is_superuser = True
        self.admin.save()
        response = self.client.post('/api/mutate/', {'patch': {'accounts': [{'id': str(self.admin.pk), 'email': self.admin.email, 'receiveAlerts': True}]}}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(next(row for row in response.json()['accounts'] if row['id'] == str(self.admin.pk))['receiveAlerts'])
        AlertPreference.objects.create(user=self.other, receive_alerts=True)
        with patch('mailroom.operations.operations_report', return_value={'status': 'degraded'}):
            from .alerts import send_operations_alert
            send_operations_alert({'status': 'degraded'})
        self.assertEqual(set(mail.outbox[0].to), {self.admin.email, 'ammar@onesmarter.com'})
        self.assertNotIn(self.other.email, mail.outbox[0].to)
        self.admin.is_active = False
        self.admin.save()
        send_operations_alert({'status': 'degraded'})
        self.assertEqual(mail.outbox[1].to, ['ammar@onesmarter.com'])

    def test_unsubscribe_page_has_accessible_masked_layout(self):
        launch(self.campaign, self.admin)
        enrollment = self.campaign.enrollments.get()
        url = f'/api/unsubscribe/{enrollment.token}/'
        for response in [self.client.get(url), self.client.post(url)]:
            text = response.content.decode()
            self.assertIn('lang="en"', text)
            self.assertIn('name="viewport"', text)
            self.assertIn('Sender', text)
            self.assertNotIn(enrollment.email, text)
            self.assertNotIn('<script', text)
            self.assertEqual(response['Cache-Control'], 'no-store')

    def test_optional_group_contact_and_template_fields_are_preserved(self):
        from .models import Template
        self.group.description = 'Keep description'
        self.group.save()
        contact = self.group.contacts.get()
        contact.name, contact.company = 'Keep name', 'Keep company'
        contact.save()
        template = Template.objects.create(owner=self.admin, content={'name': 'Template', 'subject': 'Hello', 'body': 'Body', 'format': 'html', 'html': '<p>Keep</p>', 'css': 'p {color: red}'})
        response = self.client.post('/api/mutate/', {'patch': {
            'groups': [{'id': str(self.group.pk), 'name': self.group.name, 'contacts': [{'email': contact.email}]}],
            'templates': [{'id': str(template.pk), 'name': 'New name', 'subject': 'New subject', 'body': 'New body'}],
        }}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.group.refresh_from_db()
        contact.refresh_from_db()
        template.refresh_from_db()
        self.assertEqual(self.group.description, 'Keep description')
        self.assertEqual(contact.name, 'Keep name')
        self.assertEqual(contact.company, 'Keep company')
        self.assertEqual(template.content['css'], 'p {color: red}')
        self.assertEqual(template.content['html'], '<p>Keep</p>')

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend', EMAIL_HOST='smtp.example.invalid', DEFAULT_FROM_EMAIL='alerts@example.com', ALERT_RECIPIENTS=['ammar@onesmarter.com'])
    def test_monitor_failure_emails_and_exits_nonzero(self):
        with patch('mailroom.management.commands.check_operations.operations_report', return_value={'status': 'ok'}):
            with self.assertRaises(CommandError):
                call_command('check_operations', notify=True, failure='beat is stopped', stdout=io.StringIO())
        self.assertEqual(mail.outbox[0].to, ['ammar@onesmarter.com'])
        self.assertIn('beat is stopped', mail.outbox[0].body)

    def test_campaign_preflight_reports_without_mutating(self):
        self.campaign.status = 'Paused'
        self.campaign.save()
        output = io.StringIO()
        with self.assertRaises(CommandError):
            call_command('check_campaign_states', stdout=output)
        self.assertIn(str(self.campaign.pk), output.getvalue())
        self.assertIn('"changed": 0', output.getvalue())
        self.campaign.refresh_from_db()
        self.assertEqual(self.campaign.status, 'Paused')
        self.campaign.status = 'Draft'
        self.campaign.save()
        output = io.StringIO()
        call_command('check_campaign_states', stdout=output)
        self.assertIn('"reviewRequired": 0', output.getvalue())

    def test_retention_reports_both_tracking_fields_without_deletion(self):
        from datetime import timedelta
        from django.utils import timezone
        import json
        launch(self.campaign, self.admin)
        old = timezone.now() - timedelta(days=400)
        Outbound.objects.update(first_image_load_at=old, read_receipt_at=old)
        output = io.StringIO()
        call_command('retention_report', older_than_days=365, stdout=output)
        report = json.loads(output.getvalue())
        self.assertEqual(report['imageLoadTimestamps'], 1)
        self.assertEqual(report['readReceiptTimestamps'], 1)
        self.assertFalse(report['deletionEnabled'])
        self.assertEqual(Outbound.objects.get().first_image_load_at, old)
