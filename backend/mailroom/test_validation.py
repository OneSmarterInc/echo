"""Regression matrix for strict nested JSON contracts; no provider calls."""

import copy
import uuid
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from .models import Draft, Group, Template
from .serializers import ConfigSerializer, GroupSerializer, PatchSerializer
from .services import validate_config


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class NestedValidationTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user('validation@example.com', is_staff=True)
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.config = {
            'steps': [{'subject': 'Hello', 'body': 'Message', 'delay': 0}],
            'timezone': 'UTC',
            'windowStart': '09:00',
            'windowEnd': '17:00',
            'interval': 30,
            'start': '',
            'weekdays': True,
            'excludeRecent': True,
        }

    def invalid(self, changes):
        with patch(
            'mailroom.api.transaction.atomic',
            side_effect=AssertionError('Validation must precede transaction'),
        ):
            response = self.client.post('/api/mutate/', {'patch': changes}, format='json')
        self.assertEqual(response.status_code, 400, response.content)
        self.assertNotIn('Traceback', str(response.content))
        self.assertFalse(Draft.objects.exists())
        return response.json()

    def test_wrong_sequence_types_have_stable_field_paths(self):
        for value in [None, 123, True, [], {}]:
            with self.subTest(value=value):
                draft = {**self.config, 'steps': [{'subject': value, 'body': 'Hello'}]}
                errors = self.invalid({'draft': draft})
                self.assertIn('subject', errors['patch']['draft']['steps']['0'])

    def test_nested_design_draft_and_contact_types(self):
        cases = [
            {'draft': {'steps': {}}},
            {'draft': {'steps': [None]}},
            {'draft': {'steps': [{'subject': '', 'body': '', 'html': []}]}},
            {'draft': {'steps': [{'subject': '', 'body': '', 'radius': True}]}},
            {'draft': {'senderIds': 'not-a-list'}},
            {'draft': {'weekdays': 'false'}},
            {'draft': {'start': 123}},
            {'draft': {'timezone': []}},
            {'draft': {'interval': 30.5}},
            {'draft': {'interval': '30'}},
            {'draft': {'steps': [{'subject': 'Hello\nBad', 'body': 'Hi'}]}},
            {
                'templates': [
                    {'id': str(uuid.uuid4()), 'name': 'T', 'subject': 'S', 'body': 'B', 'css': {}}
                ]
            },
            {'groups': [{'id': str(uuid.uuid4()), 'name': 'G', 'contacts': [None]}]},
            {'groups': [{'id': str(uuid.uuid4()), 'name': 'G', 'contacts': [{'email': 42}]}]},
            {'accounts': [{'email': 'test@example.com', 'active': 1}]},
            {'conversations': [{'id': str(uuid.uuid4()), 'unread': 'false'}]},
            {'senders': [{'id': str(uuid.uuid4()), 'port': '465'}]},
            {'senders': [{'id': str(uuid.uuid4()), 'provider': 'p' * 81}]},
        ]
        for change in cases:
            with self.subTest(change=change):
                self.invalid(change)

    def test_invalid_later_record_prevents_all_writes(self):
        errors = self.invalid(
            {
                'groups': [{'id': str(uuid.uuid4()), 'name': 'Valid'}],
                'templates': [
                    {'id': str(uuid.uuid4()), 'name': 'Invalid', 'subject': 123, 'body': 'Body'}
                ],
            }
        )
        self.assertIn('subject', errors['patch']['templates']['0'])
        self.assertFalse(Group.objects.exists())
        self.assertFalse(Template.objects.exists())

    def test_incomplete_draft_is_renderable_and_nullable(self):
        response = self.client.post(
            '/api/mutate/',
            {'patch': {'draft': {'name': '', 'steps': [{'subject': '', 'body': ''}]}}},
            format='json',
        )
        self.assertEqual(response.status_code, 200)
        draft = response.json()['draft']
        self.assertEqual(draft['steps'][0]['delay'], 0)
        self.assertEqual(draft['senderIds'], [])
        self.assertEqual(draft['audience'], [])
        self.assertEqual(draft['status'], 'Draft')
        self.assertEqual(draft['timezone'], 'UTC')
        self.assertEqual(
            self.client.post('/api/mutate/', {'patch': {'draft': None}}, format='json').status_code,
            200,
        )
        self.assertIsNone(Draft.objects.get().content)

    def test_service_entry_point_uses_same_nested_schema(self):
        invalid = copy.deepcopy(self.config)
        invalid['steps'][0]['subject'] = 123
        with self.assertRaises(ValidationError) as caught:
            validate_config(invalid)
        self.assertIn('subject', caught.exception.detail['steps'][0])

    def test_sequence_and_schedule_boundaries(self):
        for field, accepted, rejected in [
            ('interval', [30, 86400], [29, 86401, True, 30.1]),
            ('timezone', ['UTC', 'Asia/Kolkata'], ['', '../UTC', 'Not/AZone']),
            ('windowStart', ['09:00'], ['9:00', '25:00', None]),
            ('start', ['', '2026-12-03T09:00', '2026-12-03T09:00:00+05:30'], ['tomorrow', []]),
        ]:
            for valid, values in [(True, accepted), (False, rejected)]:
                for value in values:
                    with self.subTest(field=field, value=value):
                        self.assertEqual(
                            ConfigSerializer(data={**self.config, field: value}).is_valid(), valid
                        )
        for length in [0, 1, 20, 21]:
            config = {**self.config, 'steps': self.config['steps'] * length}
            self.assertEqual(ConfigSerializer(data=config).is_valid(), 1 <= length <= 20)
        for delay in [-1, 0, 90, 91]:
            config = {**self.config, 'steps': [{'subject': 'S', 'body': 'B', 'delay': delay}]}
            self.assertEqual(ConfigSerializer(data=config).is_valid(), 0 <= delay <= 90)
        for subject in ['a' * 998, 'a' * 999, 'a\rb', '   ']:
            config = {**self.config, 'steps': [{'subject': subject, 'body': 'B'}]}
            self.assertEqual(ConfigSerializer(data=config).is_valid(), len(subject) == 998)

    def test_list_and_text_limits(self):
        contact = {'email': 'person@example.com', 'name': 'N' * 200}
        for count in [50000, 50001]:
            serializer = GroupSerializer(
                data={'id': str(uuid.uuid4()), 'name': 'G', 'contacts': [contact] * count}
            )
            self.assertEqual(serializer.is_valid(), count == 50000)
        row = {'id': str(uuid.uuid4()), 'name': 'G'}
        for count in [1000, 1001]:
            self.assertEqual(
                PatchSerializer(data={'groups': [row] * count}).is_valid(), count == 1000
            )

    def test_snapshot_metadata_is_ignored_and_unknown_patch_rejected(self):
        serializer = PatchSerializer(
            data={
                'campaigns': [
                    {
                        'id': str(uuid.uuid4()),
                        'status': 'Paused',
                        'accepted': 999999,
                        'audience': [],
                    }
                ]
            }
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertNotIn('accepted', serializer.validated_data['campaigns'][0])
        self.assertFalse(PatchSerializer(data={'unsupported': []}).is_valid())
