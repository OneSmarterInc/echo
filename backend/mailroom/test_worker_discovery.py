"""Exercise worker discovery in a fresh process, without test-module imports."""
import os
import subprocess
import sys

from django.conf import settings
from django.test import SimpleTestCase


class WorkerDiscoveryTests(SimpleTestCase):
    def test_html_preparation_registered_at_worker_startup(self):
        result = subprocess.run(
            [sys.executable, '-c',
             'import django; django.setup(); '
             'from config.celery import app; '
             'app.loader.import_default_modules(); '
             'assert "mailroom.preparation.prepare_campaign" in app.tasks; '+
             'assert "mailroom.sequence_tests.send_test_message" in app.tasks'],
            cwd=settings.BASE_DIR,
            env={**os.environ, 'DJANGO_SETTINGS_MODULE': 'config.settings'},
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
