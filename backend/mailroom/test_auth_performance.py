"""Auth hot-path regressions without weakening password or factor validation."""
from types import SimpleNamespace
from unittest.mock import patch

import pyotp
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from .authentication import VerifiedSessionAuthentication
from .models import Authenticator


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class AuthPerformanceTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(
            'performance@example.com', email='performance@example.com',
            password='correct-long-password')

    def test_session_auth_reads_version_without_secret_and_revokes_immediately(self):
        factor = Authenticator.objects.create(user=self.user, enabled=True, secret='not-needed', recovery_hashes=['not-needed'])
        request = SimpleNamespace(session={'mfa_version': factor.version})
        auth = VerifiedSessionAuthentication()
        with patch('rest_framework.authentication.SessionAuthentication.authenticate', return_value=(self.user, None)):
            with CaptureQueriesContext(connection) as queries:
                self.assertEqual(auth.authenticate(request), (self.user, None))
            self.assertEqual(len(queries), 1)
            sql = queries[0]['sql'].lower()
            self.assertNotIn('"secret"', sql)
            self.assertNotIn('"recovery_hashes"', sql)
            factor.version += 1
            factor.save(update_fields=['version'])
            self.assertIsNone(auth.authenticate(request))

    def test_password_challenge_creates_only_one_fresh_session(self):
        client = APIClient(enforce_csrf_checks=True)
        client.force_login(self.user)
        previous = client.session.session_key
        token = client.get('/api/session/').json()['csrfToken']
        with CaptureQueriesContext(connection) as queries:
            response = client.post('/api/login/', {
                'email': self.user.email, 'password': 'correct-long-password',
            }, format='json', HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 200, response.content)
        inserts = [q for q in queries if 'INSERT INTO "django_session"' in q['sql']]
        self.assertEqual(len(inserts), 1)
        self.assertNotEqual(previous, client.session.session_key)
        self.assertFalse(Session.objects.filter(session_key=previous).exists())
        self.assertFalse(client.get('/api/session/').json()['authenticated'])

    def test_factor_returns_processing_timing_without_loading_workspace(self):
        client = APIClient(enforce_csrf_checks=True)
        token = client.get('/api/session/').json()['csrfToken']
        challenge = client.post('/api/login/', {
            'email': self.user.email, 'password': 'correct-long-password',
        }, format='json', HTTP_X_CSRFTOKEN=token).json()
        with CaptureQueriesContext(connection) as queries:
            response = client.post('/api/login/totp/', {
                'code': pyotp.TOTP(challenge['secret']).now(),
            }, format='json', HTTP_X_CSRFTOKEN=challenge['csrfToken'])
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()['authenticated'])
        self.assertTrue(response['Server-Timing'].startswith('mfa;dur='))
        sql = ' '.join(q['sql'] for q in queries).lower()
        for table in ['mailroom_outbound', 'mailroom_campaign', 'mailroom_contact', 'mailroom_sender']:
            self.assertNotIn(table, sql)
        self.assertNotIn('secret', response.json())
