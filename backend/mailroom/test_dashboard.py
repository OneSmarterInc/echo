from datetime import datetime, timezone
from django.test import TestCase, override_settings
from .tests import MailroomTests
from .models import Group, Outbound
from .services import launch


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class DashboardTests(TestCase):
    setUp = MailroomTests.setUp

    def test_buckets_and_inclusive_end_date(self):
        launch(self.campaign, self.admin)
        Outbound.objects.update(status="accepted", sent_at=datetime(2026, 12, 5, 23, 59, tzinfo=timezone.utc))
        result = self.client.get("/api/dashboard/?from=2026-12-05&to=2026-12-05").json()
        self.assertEqual(result["grain"], "hour")
        self.assertEqual(len(result["buckets"]), 24)
        self.assertEqual(result["metrics"]["sent"], 1)
        self.assertEqual(result["buckets"][23]["sent"], 1)
        self.assertEqual(self.client.get("/api/dashboard/?from=2026-12-04&to=2026-12-04").json()["metrics"]["sent"], 0)
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get("/api/dashboard/?from=2026-12-05&to=2026-12-05").json()["metrics"]["sent"], 0)

    def test_day_and_month_aggregation_and_invalid_ranges(self):
        daily = self.client.get("/api/dashboard/?from=2026-12-01&to=2026-12-31").json()
        self.assertEqual(daily["grain"], "day")
        self.assertEqual(len(daily["buckets"]), 31)
        monthly = self.client.get("/api/dashboard/?from=2026-01-01&to=2026-05-10").json()
        self.assertEqual(monthly["grain"], "month")
        self.assertEqual(len(monthly["buckets"]), 5)
        for query in ["", "from=bad&to=bad", "from=2026-12-31&to=2026-12-01", "from=2000-01-01&to=2026-01-01"]:
            self.assertEqual(self.client.get("/api/dashboard/?" + query).status_code, 400)

    def test_groups_search_sort_pagination_and_scope(self):
        Group.objects.bulk_create([Group(owner=self.admin, name=f"Search {i:02}", description="Imported") for i in range(25)])
        data = self.client.get("/api/recipient-groups/?search=Search&sort=-name&page=1").json()
        self.assertEqual(data["total"], 25)
        self.assertEqual(len(data["items"]), 5)
        self.assertEqual(data["items"][0]["name"], "Search 04")
        self.assertEqual(self.client.get("/api/recipient-groups/?sort=password").status_code, 400)
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get("/api/recipient-groups/?search=Search").json()["total"], 0)

    def test_inbox_outbound_is_separate_from_campaign_volume(self):
        launch(self.campaign, self.admin)
        job = Outbound.objects.get()
        job.status = 'accepted'
        job.sent_at = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)
        job.save()
        Outbound.objects.create(enrollment=job.enrollment, is_reply=True, step=-1, due_at=job.sent_at, status='accepted', sent_at=job.sent_at, message_id='<manual-reply@example.com>')
        data = self.client.get('/api/dashboard/?from=2026-12-05&to=2026-12-05').json()
        self.assertEqual(data['metrics']['sent'], 1)
        self.assertEqual(data['metrics']['repliedBack'], 1)
        self.assertEqual(sum(bucket['sent'] for bucket in data['buckets']), 1)
        self.assertEqual(data['metrics']['estimatedDelivered'], 1)
        self.assertEqual(self.client.get('/api/dashboard/?from=2026-12-04&to=2026-12-04').json()['metrics']['repliedBack'], 0)
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get('/api/dashboard/?from=2026-12-05&to=2026-12-05').json()['metrics']['repliedBack'], 0)
