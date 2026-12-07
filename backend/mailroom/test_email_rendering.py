from django.test import TestCase
from lxml import html
from .tests import MailroomTests
from .transport import render_html, build_message
from .services import launch
from .models import Outbound

SOURCE = '<div class="echo-mail"><h2>Hi {{first_name}}</h2><p>First paragraph</p><p>Highlighted paragraph</p></div>'
CSS = '.echo-mail {max-width:600px;margin:0 auto;padding:28px;border:1px solid #ddd;border-top:4px solid #dc2945;border-radius:10px} .echo-mail p:nth-child(3) {padding:16px !important;background-color:#f8fafc !important;border-left:3px solid #d62945 !important;border-radius:4px !important}'


class EmailRenderingTests(TestCase):
    setUp = MailroomTests.setUp

    def test_layout_and_nth_child_are_inline_without_css_text(self):
        result = render_html(SOURCE, CSS, {'first_name': 'Alex'})
        tree = html.fragment_fromstring(result, create_parent=True)
        card = tree.xpath('.//div[h2]')[0]
        self.assertIn('max-width:600px', card.get('style'))
        self.assertIn('padding:28px', card.get('style'))
        self.assertIn('border-top:4px solid', card.get('style'))
        self.assertIn('margin:0 auto', card.get('style'))
        self.assertIn('padding:16px', card.xpath('./p')[1].get('style'))
        self.assertNotIn('nth-child', tree.text_content())
        self.assertNotIn('<style', result)
        self.assertIn('Hi Alex', tree.text_content())

    def test_active_content_and_unmatched_css_are_not_visible(self):
        result = render_html('<style>.x:hover {color:red}</style><script>alert(99)</script><p onclick="alert(1)">Safe</p>', '', {})
        self.assertNotIn('alert', result)
        self.assertNotIn(':hover', result)
        self.assertNotIn('onclick', result)
        self.assertIn('Safe', result)

    def test_preview_uses_delivery_renderer_and_requires_login(self):
        response = self.client.post('/api/email/render/', {'html': SOURCE, 'css': CSS}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['html'], render_html(SOURCE, CSS, {}))
        self.client.force_authenticate(None)
        self.assertEqual(self.client.post('/api/email/render/', {'html': SOURCE}, format='json').status_code, 403)

    def test_old_prepared_job_is_rebuilt_before_delivery(self):
        self.campaign.config['steps'][0].update(format='html', html=SOURCE, css=CSS)
        self.campaign.save()
        launch(self.campaign, self.admin)
        job = Outbound.objects.get()
        job.html = '<p>Old broken rendering</p>'
        message = build_message(job)
        content = message.get_body(preferencelist=('html',)).get_content()
        self.assertIn('max-width:600px', content)
        self.assertNotIn('Old broken rendering', content)
        self.assertNotIn('nth-child', content)
        self.assertNotIn('nth-child', message.get_body(preferencelist=('plain',)).get_content())
