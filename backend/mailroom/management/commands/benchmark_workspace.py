"""Synthetic measurements in a disposable Django test database, never live records."""
import json
import math
import time
import tracemalloc
from django.core.management.base import BaseCommand, CommandError
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.runner import DiscoverRunner
from django.test import override_settings
from unittest.mock import patch
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient
from mailroom.models import Group, Contact, Sender, Campaign, Enrollment, Outbound
from mailroom.transport import encrypt
from mailroom.services import launch


class Command(BaseCommand):
    help = 'Measure synthetic workspace reads/import/launch in a disposable test database.'

    def add_arguments(self, parser):
        parser.add_argument('--sizes', default='1000,10000,50000')
        parser.add_argument('--samples', type=int, default=20)

    @override_settings(ALLOWED_HOSTS=['testserver'])
    @patch('rest_framework.views.APIView.throttle_classes', [])
    def handle(self, *args, **options):
        sizes = [int(value) for value in options['sizes'].split(',')]
        samples = options['samples']
        if any(value < 1 or value > 50000 for value in sizes) or not 3 <= samples <= 100:
            raise CommandError('Use sizes 1..50000 and 3..100 samples.')
        if not connection.settings_dict.get('TEST', {}).get('NAME', '').startswith('test_'):
            raise CommandError('Set a test_ prefixed ECHO_TEST_DATABASE.')
        runner = DiscoverRunner(verbosity=0, interactive=False)
        old = runner.setup_databases()
        try:
            user = get_user_model().objects.create_user('benchmark@example.invalid', is_staff=True)
            client = APIClient()
            client.force_authenticate(user)
            sender = Sender.objects.create(name='Synthetic', email='sender@example.invalid', status='Ready', credential=encrypt('synthetic-not-used'), host='smtp.ionos.com', imap='imap.ionos.com')
            for size in sizes:
                Outbound.objects.all().delete()
                Enrollment.objects.all().delete()
                Campaign.objects.all().delete()
                Group.objects.all().delete()
                group = Group.objects.create(owner=user, name='Synthetic')
                contacts = [Contact(group=group, email=f'person{i:06}@example.invalid', name=f'Person {i}') for i in range(size)]
                Contact.objects.bulk_create(contacts, batch_size=1000)
                config = {'groupIds': [str(group.pk)], 'steps': [{'subject': 'Hello {{first_name}}', 'body': 'Synthetic body', 'delay': 0}], 'timezone': 'UTC', 'windowStart': '09:00', 'windowEnd': '17:00', 'weekdays': False, 'interval': 90, 'excludeRecent': False, 'start': ''}
                campaign = Campaign.objects.create(owner=user, name='Synthetic', status='Running', config=config)
                campaign.senders.add(sender)
                started = time.perf_counter()
                launch(campaign, user)
                launch_ms = (time.perf_counter()-started)*1000
                Outbound.objects.all().update(status='accepted', sent_at=timezone.now())
                measurements = {}
                for label, headers in [('legacy', {}), ('compact', {'HTTP_X_ECHO_COMPACT':'1'})]:
                    durations = []
                    for index in range(samples):
                        started = time.perf_counter()
                        response = client.get('/api/state/', **headers)
                        if response.status_code != 200:
                            raise CommandError(str(response.content[:500]))
                        durations.append((time.perf_counter()-started)*1000)
                    with CaptureQueriesContext(connection) as queries:
                        tracemalloc.start()
                        response = client.get('/api/state/', **headers)
                        peak = tracemalloc.get_traced_memory()[1]
                        tracemalloc.stop()
                    measurements[label] = {'p95_ms': round(sorted(durations)[math.ceil(.95*samples)-1], 2), 'payload_bytes':len(response.content), 'python_peak_bytes':peak, 'queries':len(queries)}
                started = time.perf_counter()
                response = client.post('/api/mutate/', {'patch': {'groups':[{'id':str(group.pk), 'name':'Synthetic', 'contacts':[{'email':c.email,'name':c.name,'company':''} for c in contacts]}]}}, format='json', HTTP_X_ECHO_COMPACT='1')
                if response.status_code != 200:
                    raise CommandError(str(response.content[:500]))
                measurements['import_ms'] = round((time.perf_counter()-started)*1000, 2)
                measurements['launch_ms'] = round(launch_ms, 2)
                from mailroom.audience import audience_rows
                plan = audience_rows({**config, 'excludeRecent':True}, user).explain()
                self.stdout.write(json.dumps({'contacts':size, 'historical_messages':size, 'samples':samples, **measurements, 'eligibility_plan':plan}))
                self.stdout.flush()
        finally:
            runner.teardown_databases(old)
