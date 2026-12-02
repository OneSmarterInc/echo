"""Security boundary regressions using only synthetic identities and transports."""

import uuid
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from . import test_plan
from .models import Group, Incoming, Outbound, Suppression, Template
from .tasks import send_one


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class SecurityBoundaryTests(TestCase):
    setUp = test_plan.RiskPlanTests.setUp

    def attacker(self):
        user = get_user_model().objects.create_user(
            'outsider@example.com', password='synthetic-long-password'
        )
        self.sender.users.add(user)
        self.client.force_authenticate(user)
        return user

    def test_login_limit_applies_through_endpoint_in_both_session_states(self):
        for authenticated in (False, True):
            cache.clear()
            client = APIClient()
            if authenticated:
                client.force_authenticate(self.owner)
            with patch('mailroom.api.time.time', return_value=120.0):
                statuses = [
                    client.post(
                        '/api/login/',
                        {'email': 'qa@example.com', 'password': 'wrong'},
                        format='json',
                    ).status_code
                    for _ in range(11)
                ]
            self.assertEqual(statuses, [400] * 10 + [429])

    def test_account_budget_normalizes_email_and_survives_ip_changes(self):
        client = APIClient()
        with patch('mailroom.api.time.time', return_value=120.0):
            statuses = [
                client.post(
                    '/api/login/',
                    {
                        'email': ' QA@EXAMPLE.COM ' if i % 2 else 'qa@example.com',
                        'password': 'wrong',
                    },
                    format='json',
                    REMOTE_ADDR=f'198.51.100.{i + 1}',
                ).status_code
                for i in range(11)
            ]
        self.assertEqual(statuses, [400] * 10 + [429])

    def test_forwarded_headers_do_not_reset_peer_budget(self):
        client = APIClient()
        with patch('mailroom.api.time.time', return_value=120.0):
            statuses = [
                client.post(
                    '/api/login/',
                    {'email': f'unknown{i}@example.com', 'password': 'wrong'},
                    format='json',
                    REMOTE_ADDR='198.51.100.9',
                    HTTP_X_FORWARDED_FOR=f'203.0.113.{i + 1}',
                ).status_code
                for i in range(11)
            ]
        self.assertEqual(statuses, [400] * 10 + [429])

    def test_cross_owner_read_and_export_endpoints_hide_content(self):
        group = Group.objects.create(owner=self.owner, name='Private group')
        Incoming.objects.create(
            enrollment=self.enrollment,
            message_id='<private@example.com>',
            subject='private',
            body='private-correspondence-marker',
        )
        self.attacker()
        paths = [
            f'/api/read/groups/{group.id}/contacts/',
            f'/api/read/groups/{group.id}/export/',
            f'/api/read/campaigns/{self.campaign.id}/contacts/',
            f'/api/read/campaigns/{self.campaign.id}/export/',
            f'/api/read/conversations/{self.enrollment.id}/messages/',
        ]
        for path in paths:
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 404)
                self.assertNotIn('private-correspondence-marker', str(response.content))
        response = self.client.get('/api/state/', HTTP_X_ECHO_COMPACT='1')
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(str(group.id), str(response.content))
        self.assertNotIn(self.enrollment.email, str(response.content))
        self.assertEqual(self.client.get('/api/operations/health/').status_code, 403)

    def test_all_privileged_or_cross_owner_patch_branches_are_denied(self):
        group = Group.objects.create(owner=self.owner, name='Private')
        template = Template.objects.create(
            owner=self.owner, content={'name': 'Private', 'subject': 'S', 'body': 'B'}
        )
        self.attacker()
        variants = [
            {'groups': [{'id': str(group.id), 'name': 'Forged'}]},
            {
                'templates': [
                    {'id': str(template.id), 'name': 'Forged', 'subject': 'S', 'body': 'B'}
                ]
            },
            {'campaigns': [{'id': str(self.campaign.id), 'status': 'Paused'}]},
            {'conversations': [{'id': str(self.enrollment.id), 'unread': False}]},
            {'senders': [{'id': str(self.sender.id), 'name': 'Forged'}]},
            {'accounts': [{'email': 'qa@example.com', 'active': False}]},
            {'suppression': [{'email': 'unrelated@example.com', 'reason': 'Forged'}]},
        ]
        for changes in variants:
            with self.subTest(changes=changes):
                self.assertEqual(
                    self.client.post('/api/mutate/', {'patch': changes}, format='json').status_code,
                    403,
                )
        self.campaign.refresh_from_db()
        self.assertEqual(self.campaign.status, 'Running')
        self.assertFalse(Suppression.objects.exists())
        self.assertEqual(
            self.client.post(f'/api/senders/{self.sender.id}/test/', {}, format='json').status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                f'/api/conversations/{self.enrollment.id}/reply/',
                {'id': str(uuid.uuid4()), 'body': 'Forged'},
                format='json',
            ).status_code,
            403,
        )

    def test_forbidden_late_patch_rolls_back_earlier_owned_write(self):
        self.attacker()
        response = self.client.post(
            '/api/mutate/',
            {
                'patch': {
                    'groups': [{'id': str(uuid.uuid4()), 'name': 'Attempt'}],
                    'accounts': [{'email': 'qa@example.com', 'active': False}],
                }
            },
            format='json',
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Group.objects.filter(name='Attempt').exists())
        self.owner.refresh_from_db()
        self.assertTrue(self.owner.is_active)

    def test_sender_pause_during_connection_blocks_submission(self):
        transport = MagicMock()
        transport.send_message.return_value = {}

        def pause(sender):
            type(sender).objects.filter(pk=sender.pk).update(status='Paused')
            return transport

        now = timezone.now().replace(hour=12, minute=0)
        with (
            patch('mailroom.tasks.timezone.now', return_value=now),
            patch('mailroom.tasks.smtp', side_effect=pause),
        ):
            send_one(self.sender.id)
        transport.send_message.assert_not_called()
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, 'cancelled')
        self.assertEqual(Outbound.objects.count(), 1)

    def test_recipient_capability_is_idempotent_and_get_is_read_only(self):
        client = APIClient()
        path = f'/api/unsubscribe/{self.enrollment.token}/'
        self.assertEqual(client.get(path).status_code, 200)
        self.assertFalse(Suppression.objects.exists())
        for _ in range(2):
            self.assertEqual(client.post(path).status_code, 200)
        self.assertEqual(Suppression.objects.filter(email=self.enrollment.email).count(), 1)
        invalid = client.get(f'/api/unsubscribe/{uuid.uuid4()}/')
        self.assertEqual(invalid.status_code, 404)
        self.assertNotIn(self.enrollment.email, str(invalid.content))
