import json
from django.core.management.base import BaseCommand, CommandError
from django.core.serializers.json import DjangoJSONEncoder
from mailroom.operations import operations_report


class Command(BaseCommand):
    help = 'Report queue/worker/sync freshness. Exit nonzero when dispatchers are stale.'

    def add_arguments(self, parser):
        parser.add_argument('--failure', default='', help='Host monitor failure description.')
        parser.add_argument('--notify', action='store_true', help='Email failures to opted-in active admins and configured fallback recipients.')

    def handle(self, *args, **options):
        try:
            report = operations_report()
        except Exception:
            report = {'status': 'degraded', 'error': 'Operations report unavailable; inspect database and application.'}
        if options['failure']:
            report['status'] = 'degraded'
            report['hostFailure'] = options['failure'][:200]
        self.stdout.write(json.dumps(report, cls=DjangoJSONEncoder))
        if report['status'] != 'ok':
            if options['notify']:
                from mailroom.alerts import send_operations_alert
                try:
                    send_operations_alert(report)
                except Exception:
                    raise CommandError('Operational failure detected, but email alert delivery failed. Check monitor logs and alert SMTP configuration.') from None
            raise CommandError('Dispatcher heartbeat is stale; inspect beat and worker.')
