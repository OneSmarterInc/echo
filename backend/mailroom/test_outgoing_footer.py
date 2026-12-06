from urllib.parse import urlsplit
from django.test import TestCase, override_settings
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient
from . import tests as fixtures
from .models import Outbound, Suppression
from .services import launch
from .transport import build_message


@override_settings(DEBUG=False, PUBLIC_URL='https://echo.example.com')
class OutgoingFooterTests(TestCase):
    setUp = fixtures.MailroomTests.setUp

    def test_campaign_footer_and_one_click_headers_in_both_formats(self):
        launch(self.campaign, self.admin)
        job = Outbound.objects.get()
        for html in ['', '<p>Hello recipient</p>']:
            with self.subTest(html=html):
                job.html = html
                message = build_message(job)
                url = f'https://echo.example.com/api/unsubscribe/{job.enrollment.token}/'
                self.assertEqual(message['List-Unsubscribe'], f'<{url}>')
                self.assertEqual(message['List-Unsubscribe-Post'], 'List-Unsubscribe=One-Click')
                self.assertIn(url, message.get_body(preferencelist=('plain',)).get_content())
                body = message.get_body(preferencelist=('html',)).get_content()
                self.assertIn(url, body)
                self.assertIn('>Unsubscribe.</a>', body)
                self.assertIn('font-size:11px', body)
                self.assertIn('Hello recipient' if html else job.body, message.get_body(preferencelist=('plain',)).get_content())

    def test_reply_has_no_automatic_footer_or_headers(self):
        launch(self.campaign, self.admin)
        job = Outbound.objects.get()
        job.is_reply = True
        for html in ['', '<p>Reply</p>']:
            job.html = html
            message = build_message(job)
            self.assertNotIn('List-Unsubscribe', message)
            self.assertNotIn('List-Unsubscribe-Post', message)
            for part in message.walk():
                if part.get_content_type() in ['text/plain', 'text/html']:
                    self.assertNotIn('/api/unsubscribe/', part.get_content())

    @override_settings(DEBUG=True)
    def test_one_click_without_login_cookies_or_csrf_and_get_safe(self):
        launch(self.campaign, self.admin)
        job = Outbound.objects.get()
        url = urlsplit(str(build_message(job)['List-Unsubscribe']).strip('<>')).path
        provider = APIClient(enforce_csrf_checks=True)
        self.assertEqual(provider.get(url).status_code, 200)
        self.assertFalse(Suppression.objects.exists())
        for _ in range(2):
            response = provider.post(url, 'List-Unsubscribe=One-Click', content_type='application/x-www-form-urlencoded')
            self.assertEqual(response.status_code, 200)
        self.assertEqual(Suppression.objects.filter(email=job.enrollment.email).count(), 1)
        job.refresh_from_db()
        self.assertEqual(job.status, 'cancelled')

    def test_production_rejects_invalid_public_origin(self):
        launch(self.campaign, self.admin)
        job = Outbound.objects.get()
        for origin in ['http://echo.example.com', 'https://localhost', 'https://echo.example.com/path', 'https://user:secret@echo.example.com']:
            with self.subTest(origin=origin), override_settings(PUBLIC_URL=origin), self.assertRaises(ValidationError):
                build_message(job)

    def test_html_plain_alternative_ignores_stale_body_and_styles(self):
        launch(self.campaign, self.admin)
        job = Outbound.objects.get()
        job.body = 'Old hidden draft'
        job.html = '<style>p {color:red}</style><p>Hello &amp; welcome</p><p>New message</p>'
        plain = build_message(job).get_body(preferencelist=('plain',)).get_content()
        self.assertIn('Hello & welcome\nNew message', plain)
        self.assertNotIn('Old hidden draft', plain)
        self.assertNotIn('color:red', plain)
