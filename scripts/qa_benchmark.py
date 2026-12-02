"""Disposable database only: snapshot baseline, not a production load test."""
import json
import resource
import statistics
import time
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from mailroom.api import snapshot
from mailroom.read_api import compact_state
from mailroom.models import Contact, Group

user = get_user_model().objects.create_user('benchmark@example.com', is_staff=True)
group = Group.objects.create(owner=user, name='Synthetic benchmark')
for size in (1000, 10000, 50000):
    group.contacts.all().delete()
    Contact.objects.bulk_create((Contact(group=group, email=f'person{i}@example.com', name='QA') for i in range(size)), batch_size=1000)
    for label, projection in [('legacy_snapshot', lambda: snapshot(user)), ('compact_state', lambda: compact_state(SimpleNamespace(user=user, headers={})) )]:
        durations = []
        for repeat in range(3):
            with CaptureQueriesContext(connection) as queries:
                start = time.perf_counter()
                body = json.dumps(projection(), separators=(',', ':')).encode()
                durations.append((time.perf_counter() - start) * 1000)
        print(json.dumps({'case': label, 'contacts': size, 'samples': 3,
                          'p50_ms': round(statistics.median(durations), 2),
                          'p95_nearest_rank_ms': round(max(durations), 2),
                          'bytes': len(body), 'queries': len(queries),
                          'process_peak_rss_kib': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}), flush=True)
