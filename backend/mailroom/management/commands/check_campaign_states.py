"""Read-only release preflight; never repairs campaign history automatically."""
import json
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Exists, OuterRef
from mailroom.models import Campaign, Enrollment


class Command(BaseCommand):
    help = 'List non-draft campaigns without enrollments for owner review.'

    def handle(self, *args, **options):
        invalid = Campaign.objects.annotate(
            has_enrollments=Exists(Enrollment.objects.filter(campaign_id=OuterRef('pk')))
        ).filter(has_enrollments=False).exclude(status='Draft').order_by('pk')
        count = 0
        for row in invalid.values('id', 'status').iterator(chunk_size=500):
            self.stdout.write(json.dumps({'id': str(row['id']), 'status': row['status']}))
            count += 1
        self.stdout.write(json.dumps({'reviewRequired': count, 'changed': 0}))
        if count:
            raise CommandError('Review listed campaigns before release. No records changed.')
