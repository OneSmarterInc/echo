import json
from django.core.management.base import BaseCommand, CommandError
from django.core.serializers.json import DjangoJSONEncoder
from mailroom.operations import operations_report


class Command(BaseCommand):
    help = 'Report queue/worker/sync freshness. Exit nonzero when dispatchers are stale.'

    def handle(self, *args, **options):
        report = operations_report()
        self.stdout.write(json.dumps(report, cls=DjangoJSONEncoder))
        if report['status'] != 'ok':
            raise CommandError('Dispatcher heartbeat is stale; inspect beat and worker.')
