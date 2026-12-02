import io
import logging
from urllib.parse import quote
from django.test import SimpleTestCase
from config.safe_logging import RedactingFormatter
from config.safe_logging import redact
from config.gunicorn_logging import RedactedOutput

TOKEN = '12345678-1234-4234-8234-123456789abc'
URL = f'/api/unsubscribe/{TOKEN}/'

class LoggingPrivacyTests(SimpleTestCase):
    def test_encoded_control_characters_cannot_inject_log_lines(self):
        self.assertEqual(redact('GET /other/%0aForged'), r'GET /other/\x0aForged')

    def test_paths_and_encoded_referers_are_redacted(self):
        for formatter in [RedactingFormatter(), RedactedOutput(logging.Formatter('%(message)s'))]:
            for path in [URL, quote(URL, safe=''), quote(quote(URL, safe=''), safe='')]:
                record = logging.LogRecord('test', logging.ERROR, '', 0, 'GET %s 404 Referer: %s', (path, path), None)
                output = formatter.format(record)
                self.assertNotIn(TOKEN, output)
                self.assertIn('[redacted]', output)
                self.assertIn('404', output)

    def test_exception_text_is_redacted_after_formatting(self):
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setFormatter(RedactingFormatter())
        logger = logging.getLogger('echo.privacy.test')
        logger.addHandler(handler)
        logger.propagate = False
        try:
            try:
                raise ValueError(URL)
            except ValueError:
                logger.exception('Synthetic failure')
            self.assertNotIn(TOKEN, stream.getvalue())
            self.assertIn('ValueError', stream.getvalue())
        finally:
            logger.removeHandler(handler)
            logger.propagate = True

    def test_normal_job_identifiers_remain_useful(self):
        record = logging.LogRecord('test', logging.INFO, '', 0, 'Outbound %s accepted', (TOKEN,), None)
        self.assertIn(TOKEN, RedactingFormatter().format(record))
