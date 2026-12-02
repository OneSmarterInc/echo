from datetime import datetime, timezone as utc
from unittest.mock import patch, MagicMock

from django.test import TestCase
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from . import tests as fixtures
from .models import Outbound
from .serializers import ConfigSerializer, DraftSerializer
from .services import allowed_time, sending_pause, launch
from .tasks import send_one


class SendingOptionsTests(TestCase):
    setUp = fixtures.MailroomTests.setUp

    def test_custom_days_follow_campaign_timezone_and_keep_legacy_semantics(self):
        config = {**self.config, 'timezone': 'Asia/Kolkata', 'weekdays': False, 'sendingDays': [0, 6]}
        # Sunday UTC is already Monday in the campaign's zone.
        self.assertTrue(allowed_time(config, datetime(2026, 12, 6, 20, 0, tzinfo=utc.utc)))
        self.assertFalse(allowed_time(config, datetime(2026, 12, 7, 20, 0, tzinfo=utc.utc)))
        saturday = datetime(2026, 12, 5, 12, 0, tzinfo=utc.utc)
        self.assertTrue(allowed_time(self.config, saturday))
        self.assertFalse(allowed_time({**self.config, 'weekdays': True}, saturday))
        self.assertFalse(allowed_time({**config, 'windowStart': '09:00', 'windowEnd': '17:00'}, datetime(2026, 12, 6, 20, 0, tzinfo=utc.utc)))

    def test_bounded_pause_is_reserved_and_prevents_another_immediate_send(self):
        self.campaign.config.update(randomizeInterval=True, interval=40, intervalMax=180)
        self.campaign.save()
        launch(self.campaign, self.admin)
        client = MagicMock()
        client.send_message.return_value = {}
        before = timezone.now()
        with patch('mailroom.services.secrets.randbelow', return_value=140) as draw, patch('mailroom.tasks.smtp', return_value=client) as connect:
            send_one(self.sender.pk)
            send_one(self.sender.pk)
        draw.assert_called_once_with(141)
        self.assertEqual(connect.call_count, 1)
        self.sender.refresh_from_db()
        self.assertGreaterEqual((self.sender.next_send_at-before).total_seconds(), 180)
        self.assertEqual(Outbound.objects.get(step=0).status, 'accepted')
        with patch('mailroom.services.secrets.randbelow', return_value=0):
            self.assertEqual(sending_pause(self.campaign.config), 40)
        self.assertEqual(sending_pause({"interval": 90}), 90)

    def test_new_settings_survive_draft_and_campaign_roundtrip(self):
        config = {**self.config, 'sendingDays': [1, 3], 'randomizeInterval': True, 'interval': 40, 'intervalMax': 180}
        draft = DraftSerializer(data=config)
        self.assertTrue(draft.is_valid(), draft.errors)
        self.assertEqual(draft.validated_data['sendingDays'], [1, 3])
        import uuid
        identifier = str(uuid.uuid4())
        response = self.client.post('/api/mutate/', {'patch': {'campaigns': [{**config, 'id': identifier, 'name': 'Custom timing', 'senderIds': [str(self.sender.pk)], 'status': 'Draft'}]}}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        from .models import Campaign
        saved = Campaign.objects.get(pk=identifier).config
        for key in ['sendingDays', 'randomizeInterval', 'interval', 'intervalMax']:
            self.assertEqual(saved[key], config[key])

    def test_invalid_days_and_pause_ranges_are_rejected(self):
        for extra in [{'sendingDays': []}, {'sendingDays': [7]}, {'sendingDays': [True]}, {'sendingDays': [1, 1]},
                      {'randomizeInterval': True, 'intervalMax': 40}, {'randomizeInterval': True}, {'intervalMax': 86401}]:
            with self.subTest(extra=extra), self.assertRaises(ValidationError):
                ConfigSerializer(data={**self.config, **extra}).is_valid(raise_exception=True)
