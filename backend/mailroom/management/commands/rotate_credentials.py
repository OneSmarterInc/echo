from cryptography.fernet import InvalidToken
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from mailroom.models import Sender, Audit, Authenticator
from mailroom.transport import credential_cipher


class Command(BaseCommand):
    help = 'Re-encrypt mailbox credentials with the first configured key. Keep old keys until verified.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **options):
        cipher, count = credential_cipher(), 0
        try:
            with transaction.atomic():
                for sender in Sender.objects.select_for_update().order_by('pk').iterator(chunk_size=200):
                    if not sender.credential:
                        continue
                    rotated = cipher.rotate(sender.credential.encode()).decode()
                    if not options['dry_run']:
                        sender.credential = rotated
                        sender.save(update_fields=['credential'])
                    count += 1
                for factor in Authenticator.objects.select_for_update().exclude(secret='').iterator():
                    rotated = cipher.rotate(factor.secret.encode()).decode()
                    if not options['dry_run']:
                        factor.secret = rotated
                        factor.save(update_fields=['secret'])
                if not options['dry_run']:
                    Audit.objects.create(action='Rotated mailbox credential encryption', details={'count': count})
        except (InvalidToken, ValueError):
            raise CommandError('Rotation aborted and rolled back. Verify that all previous keys are configured.') from None
        self.stdout.write(f"{'Validated' if options['dry_run'] else 'Rotated'} {count} mailbox credentials.")
