import uuid
from unittest.mock import patch
import pyotp
from django.test import TestCase, override_settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from rest_framework.test import APIClient
from .tests import MailroomTests
from .models import Authenticator, MutationReceipt
from .transport import decrypt


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class AccountSecurityTests(TestCase):
    setUp = MailroomTests.setUp

    def superadmin(self):
        self.admin.is_superuser = True
        self.admin.save()

    def test_new_uuid_account_with_precondition_and_replay(self):
        self.superadmin()
        identifier = str(uuid.uuid4())
        payload = {
            'requestId': str(uuid.uuid4()),
            'patch': {
                'accounts': [
                    {
                        'id': identifier,
                        'email': 'new@example.com',
                        'name': 'New',
                        'role': 'Admin',
                        'password': 'synthetic-long-password',
                    }
                ]
            },
            'ifMatch': {'accounts:' + identifier: None},
        }
        first = self.client.post('/api/mutate/', payload, format='json')
        self.assertEqual(first.status_code, 200, first.content)
        second = self.client.post('/api/mutate/', payload, format='json')
        self.assertEqual(second.status_code, 200, second.content)
        self.assertEqual(get_user_model().objects.filter(email='new@example.com').count(), 1)
        self.assertEqual(MutationReceipt.objects.count(), 1)
        payload['patch']['accounts'][0]['name'] = 'Different'
        self.assertEqual(self.client.post('/api/mutate/', payload, format='json').status_code, 400)

    def test_admin_cannot_edit_any_administrator_or_promote_user(self):
        for target in [self.admin, self.other]:
            if target == self.other:
                target.is_staff = target.is_superuser = True
                target.save()
            response = self.client.post(
                '/api/mutate/',
                {
                    'patch': {
                        'accounts': [{'id': str(target.pk), 'email': target.email, 'active': False}]
                    }
                },
                format='json',
            )
            self.assertEqual(response.status_code, 403)
        self.other.is_staff = self.other.is_superuser = False
        self.other.save()
        response = self.client.post(
            '/api/mutate/',
            {
                'patch': {
                    'accounts': [
                        {'id': str(self.other.pk), 'email': self.other.email, 'role': 'Admin'}
                    ]
                }
            },
            format='json',
        )
        self.assertEqual(response.status_code, 403)
        response = self.client.post(
            '/api/mutate/',
            {
                'patch': {
                    'accounts': [
                        {'id': str(self.other.pk), 'email': self.other.email, 'name': 'Updated'}
                    ]
                }
            },
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.content)

    def test_last_superadmin_protected_and_promotion_preserves_password(self):
        password = self.other.password
        call_command('promote_echo_superadmin', email=self.other.email, verbosity=0)
        self.other.refresh_from_db()
        self.assertTrue(self.other.is_superuser)
        self.assertEqual(self.other.password, password)
        self.client.force_authenticate(self.other)
        response = self.client.post(
            '/api/mutate/',
            {
                'patch': {
                    'accounts': [
                        {'id': str(self.other.pk), 'email': self.other.email, 'role': 'User'}
                    ]
                }
            },
            format='json',
        )
        self.assertEqual(response.status_code, 400)

    def test_password_errors_are_field_specific_and_atomic(self):
        self.superadmin()
        response = self.client.post(
            '/api/mutate/',
            {
                'patch': {
                    'accounts': [
                        {
                            'id': str(uuid.uuid4()),
                            'email': 'weak@example.com',
                            'role': 'User',
                            'password': '123456789012',
                        }
                    ]
                }
            },
            format='json',
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn('password', response.json())
        self.assertFalse(get_user_model().objects.filter(email='weak@example.com').exists())


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class FactorTests(TestCase):
    setUp = MailroomTests.setUp

    def begin(self):
        client = APIClient(enforce_csrf_checks=True)
        token = client.get('/api/session/').json()['csrfToken']
        response = client.post(
            '/api/login/',
            {'email': self.admin.email, 'password': 'test-password-long'},
            format='json',
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(response.status_code, 200, response.content)
        return client, response.json()

    def finish(self, client, challenge, code):
        return client.post(
            '/api/login/totp/',
            {'code': code},
            format='json',
            HTTP_X_CSRFTOKEN=challenge['csrfToken'],
        )

    def test_enrollment_blocks_workspace_until_verified_and_encrypts_secret(self):
        client, challenge = self.begin()
        self.assertTrue(challenge['setupRequired'])
        self.assertEqual(client.get('/api/state/').status_code, 403)
        self.assertFalse(client.get('/api/session/').json()['authenticated'])
        response = self.finish(client, challenge, pyotp.TOTP(challenge['secret']).now())
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(len(response.json()['recoveryCodes']), 8)
        self.assertEqual(client.get('/api/state/').status_code, 200)
        factor = Authenticator.objects.get(user=self.admin)
        self.assertNotEqual(factor.secret, challenge['secret'])
        self.assertEqual(decrypt(factor.secret), challenge['secret'])
        self.assertNotIn(response.json()['recoveryCodes'][0], factor.recovery_hashes)

    def test_replay_denied_and_recovery_code_single_use(self):
        client, challenge = self.begin()
        code = pyotp.TOTP(challenge['secret']).now()
        enrolled = self.finish(client, challenge, code).json()
        recovery = enrolled['recoveryCodes'][0]
        second, pending = self.begin()
        self.assertFalse(pending['setupRequired'])
        self.assertNotIn('secret', pending)
        self.assertEqual(self.finish(second, pending, code).status_code, 400)
        self.assertEqual(self.finish(second, pending, recovery).status_code, 200)
        third, pending = self.begin()
        self.assertEqual(self.finish(third, pending, recovery).status_code, 400)

    def test_pending_expires_and_disabled_user_is_blocked(self):
        client, challenge = self.begin()
        with patch('mailroom.mfa.time.time', return_value=9999999999):
            self.assertEqual(self.finish(client, challenge, '123456').status_code, 400)
        self.admin.is_active = False
        self.admin.save()
        self.assertEqual(
            self.finish(client, challenge, pyotp.TOTP(challenge['secret']).now()).status_code, 400
        )

    def test_reset_revokes_authenticated_session(self):
        client, challenge = self.begin()
        self.assertEqual(
            self.finish(client, challenge, pyotp.TOTP(challenge['secret']).now()).status_code, 200
        )
        call_command('reset_echo_totp', email=self.admin.email, confirm_reset=True, verbosity=0)
        self.assertEqual(client.get('/api/state/').status_code, 403)

    def test_bad_codes_throttled_and_missing_csrf_denied(self):
        client, challenge = self.begin()
        self.assertEqual(
            client.post('/api/login/totp/', {'code': '123456'}, format='json').status_code, 403
        )
        results = [self.finish(client, challenge, 'invalid').status_code for _ in range(6)]
        self.assertEqual(results, [400] * 5 + [429])

    def test_reset_invalidates_pending_enrollment(self):
        client, challenge = self.begin()
        call_command('reset_echo_totp', email=self.admin.email, confirm_reset=True, verbosity=0)
        response = self.finish(client, challenge, pyotp.TOTP(challenge['secret']).now())
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Authenticator.objects.get(user=self.admin).enabled)

    def test_enrollment_uri_matches_manual_key_and_is_not_cached(self):
        client, challenge = self.begin()
        factor = pyotp.parse_uri(challenge['uri'])
        self.assertIsInstance(factor, pyotp.TOTP)
        self.assertEqual(factor.secret, challenge['secret'])
        self.assertEqual(factor.issuer, 'OneSmarter Echo')
        self.assertEqual(factor.name, self.admin.email)
        self.assertEqual(factor.digits, 6)
        self.assertEqual(factor.interval, 30)
        response = self.finish(client, challenge, factor.now())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Cache-Control'], 'no-store')
        self.assertEqual(response['Pragma'], 'no-cache')
        _, later = self.begin()
        self.assertNotIn('uri', later)
        self.assertNotIn('secret', later)
