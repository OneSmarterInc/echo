from django.test import TestCase


class IntegrationDocumentationTests(TestCase):
    def test_markdown_download_is_public_attachment_with_full_usage_guide(self):
        response = self.client.get('/api/v1/docs/download/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'text/markdown; charset=utf-8')
        self.assertEqual(response['Content-Disposition'], 'attachment; filename="echo-api-v1-guide.md"')
        content = response.content.decode('utf-8')
        for text in ['Authorization: Bearer', 'Idempotency-Key', 'Campaign body', 'suppressions/', 'inbox/', 'Python quick start']:
            self.assertIn(text, content)
        self.assertNotIn('<html', content)
