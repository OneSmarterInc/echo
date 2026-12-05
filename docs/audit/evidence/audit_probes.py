"""Run maintained regressions. Historical defect assertions are in Git history.

Uses isolated Django test databases. Never reads production credentials.
"""
import os
import sys
from pathlib import Path
from cryptography.fernet import Fernet

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'backend'))
os.environ.update(DJANGO_SETTINGS_MODULE='config.settings', ECHO_TESTING='1',
                  ALLOWED_HOSTS='testserver', PUBLIC_URL='https://echo.example.com',
                  DJANGO_SECRET_KEY=Fernet.generate_key().decode(),
                  ECHO_CREDENTIAL_KEY=Fernet.generate_key().decode())

REGRESSIONS = [
    'mailroom.tests.MailroomTests.test_ineligible_backlog_does_not_starve_active_jobs',
    'mailroom.tests.MailroomTests.test_malformed_nested_records_return_400_without_writes',
    'mailroom.tests.MailroomTests.test_suppression_disclosure_and_write_are_restricted',
    'mailroom.test_security.SecurityBoundaryTests.test_login_limit_applies_through_endpoint_in_both_session_states',
    'mailroom.tests.MailroomTests.test_connection_window_revocation',
    'mailroom.test_plan.RiskPlanTests.test_server_preview_allows_recent_without_exposing_timestamps',
]

if __name__ == '__main__':
    import django
    django.setup()
    from django.core.management import call_command
    call_command('test', *REGRESSIONS, verbosity=2, interactive=False)
