from django.test import TestCase
from . import tests as fixtures
from .models import Outbound
from .services import launch
from .transport import build_message


class OutgoingFooterTests(TestCase):
    setUp = fixtures.MailroomTests.setUp

    def test_no_automatic_unsubscribe_footer_or_headers(self):
        launch(self.campaign, self.admin)
        job = Outbound.objects.get()
        for html in ['', '<p>Hello recipient</p>']:
            job.html = html
            for is_reply in [False, True]:
                job.is_reply = is_reply
                message = build_message(job)
                self.assertNotIn('List-Unsubscribe', message)
                self.assertNotIn('List-Unsubscribe-Post', message)
                for part in message.walk():
                    if part.get_content_type() in ['text/plain', 'text/html']:
                        self.assertNotIn('/api/unsubscribe/', part.get_content())
                        self.assertNotIn('Unsubscribe:', part.get_content())
                self.assertIn(job.body, message.get_body(preferencelist=('plain',)).get_content())
