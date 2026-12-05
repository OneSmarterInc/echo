from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from mailroom.models import Audit


class Command(BaseCommand):
    help = 'Promote an existing account to Super Admin without changing its password.'

    def add_arguments(self, parser):
        parser.add_argument('--email', required=True)

    @transaction.atomic
    def handle(self, *args, **options):
        user = (
            get_user_model()
            .objects.select_for_update()
            .filter(email__iexact=options['email'].strip())
            .first()
        )
        if not user:
            raise CommandError('Account not found. Create it first with create_echo_admin.')
        user.is_staff = user.is_superuser = user.is_active = True
        user.save(update_fields=['is_staff', 'is_superuser', 'is_active'])
        Audit.objects.create(
            action='Promoted account to Super Admin via host command',
            target_kind='account',
            target_id=str(user.pk),
        )
        self.stdout.write(
            'Super Admin access enabled. Password unchanged; TOTP required at next sign-in.'
        )
