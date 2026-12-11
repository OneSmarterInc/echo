from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from mailroom.models import Authenticator, Audit


class Command(BaseCommand):
    help = 'Emergency host-only authenticator reset after verifying the account owner.'

    def add_arguments(self, parser):
        parser.add_argument('--email', required=True)
        parser.add_argument('--confirm-reset', action='store_true')

    @transaction.atomic
    def handle(self, *args, **options):
        if not options['confirm_reset']:
            raise CommandError('Verify the account owner first, then pass --confirm-reset.')
        user = (
            get_user_model()
            .objects.select_for_update()
            .filter(email__iexact=options['email'])
            .first()
        )
        if not user:
            raise CommandError('Account not found.')
        factor, _ = Authenticator.objects.select_for_update().get_or_create(user=user)
        factor.secret, factor.enabled, factor.recovery_hashes, factor.last_counter = (
            '',
            False,
            [],
            -1,
        )
        factor.version += 1
        factor.save()
        Audit.objects.create(
            action='Reset authenticator via host command',
            target_kind='account',
            target_id=str(user.pk),
        )
        self.stdout.write(
            'Authenticator reset. Existing sessions are blocked; password and new TOTP setup required.'
        )
