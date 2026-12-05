from unittest.mock import patch
from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIRequestFactory, APIClient
from . import tests as fixtures
from .api import LoginThrottle


class ProxyLoginTests(TestCase):
    setUp = fixtures.MailroomTests.setUp

    @override_settings(TRUSTED_PROXIES=['172.29.52.0/24', 'fd00::/64'])
    def test_sr01_trusted_proxy_uses_last_valid_address(self):
        factory = APIRequestFactory()
        for peer, header, expected in [
            ('172.29.52.2', '203.0.113.9, 198.51.100.7', '198.51.100.7'),
            ('fd00::2', '2001:db8::7', '2001:db8::7'),
            ('172.29.52.2', '198.51.100.7, invalid', '172.29.52.2'),
            ('172.29.52.2', '', '172.29.52.2'),
            ('172.29.52.2', '198.51.100.7:443', '172.29.52.2'),
            ('198.51.100.2', '203.0.113.7', '198.51.100.2'),
        ]:
            with self.subTest(peer=peer, header=header):
                request = factory.post('/api/login/', REMOTE_ADDR=peer, HTTP_X_FORWARDED_FOR=header)
                self.assertEqual(LoginThrottle().identity(request), expected)

    @override_settings(TRUSTED_PROXIES=[])
    def test_sr02_untrusted_forwarded_header_cannot_change_budget(self):
        request = APIRequestFactory().post('/api/login/', REMOTE_ADDR='172.29.52.2', HTTP_X_FORWARDED_FOR='198.51.100.7')
        self.assertEqual(LoginThrottle().identity(request), '172.29.52.2')

    @override_settings(TRUSTED_PROXIES=['172.29.52.0/24'])
    def test_clients_have_separate_peer_budgets(self):
        client = APIClient()
        with patch('mailroom.api.time.time', return_value=120.0):
            for i in range(10):
                response = client.post('/api/login/', {'email': f'bad{i}@example.com', 'password': 'wrong'}, format='json', REMOTE_ADDR='172.29.52.2', HTTP_X_FORWARDED_FOR='198.51.100.1')
                self.assertEqual(response.status_code, 400)
            for address, expected in [('198.51.100.1', 429), ('198.51.100.2', 400)]:
                response = client.post('/api/login/', {'email': 'another@example.com', 'password': 'wrong'}, format='json', REMOTE_ADDR='172.29.52.2', HTTP_X_FORWARDED_FOR=address)
                self.assertEqual(response.status_code, expected)

    def test_sr03_success_resets_account_but_not_peer_budget(self):
        client = APIClient()
        with patch('mailroom.api.time.time', return_value=120.0):
            for i in range(15):
                response = client.post('/api/login/', {'email': self.admin.email, 'password': 'test-password-long'}, format='json', REMOTE_ADDR=f'198.51.100.{i+1}')
                self.assertEqual(response.status_code, 200)
            cache.clear()
            for i in range(10):
                response = client.post('/api/login/', {'email': self.admin.email, 'password': 'test-password-long'}, format='json', REMOTE_ADDR='203.0.113.1')
                self.assertEqual(response.status_code, 200)
            response = client.post('/api/login/', {'email': self.admin.email, 'password': 'test-password-long'}, format='json', REMOTE_ADDR='203.0.113.1')
            self.assertEqual(response.status_code, 429)
