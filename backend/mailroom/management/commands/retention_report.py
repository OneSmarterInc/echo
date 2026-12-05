import json
from datetime import timedelta
from django.core.management.base import BaseCommand, CommandError
from django.contrib.sessions.models import Session
from django.utils import timezone
from mailroom.models import Incoming, Outbound, Suppression, Audit


class Command(BaseCommand):
    help = 'Read-only retention review. Does not delete or anonymize correspondence.'

    def add_arguments(self, parser):
        parser.add_argument('--older-than-days', type=int, default=365)

    def handle(self, *args, **options):
        days = options['older_than_days']
        if not 1 <= days <= 36500:
            raise CommandError('Choose 1 to 36500 days.')
        now = timezone.now()
        cutoff = now - timedelta(days=days)
        self.stdout.write(json.dumps({
            'imageLoadTimestamps': Outbound.objects.filter(first_image_load_at__lt=cutoff).count(),
            'readReceiptTimestamps': Outbound.objects.filter(read_receipt_at__lt=cutoff).count(),
            'mode': 'review-only', 'cutoff': cutoff.isoformat(),
            'incomingMessages': Incoming.objects.filter(received_at__lt=cutoff).count(),
            'submittedMessages': Outbound.objects.filter(sent_at__lt=cutoff).count(),
            'auditEvents': Audit.objects.filter(created__lt=cutoff).count(),
            'suppressionRecordsPreserved': Suppression.objects.count(),
            'expiredSessions': Session.objects.filter(expire_date__lt=now).count(),
            'deletionEnabled': False,
        }))
