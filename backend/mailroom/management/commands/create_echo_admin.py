from getpass import getpass
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email


class Command(BaseCommand):
    help = 'Create an Echo administrator interactively; no password is logged.'

    def handle(self, *args, **options):
        email = input('Admin email: ').strip().lower()
        name = input('Display name: ').strip()
        password = getpass('Password: ')
        if password != getpass('Confirm password: '):
            raise CommandError('Passwords do not match.')
        user = get_user_model()(username=email, email=email, first_name=name,
                                is_staff=True, is_superuser=True)
        try:
            validate_email(email)
            validate_password(password, user)
            user.full_clean(exclude=['password'])
        except ValidationError as exc:
            raise CommandError('; '.join(exc.messages))
        user.set_password(password)
        user.save()
        self.stdout.write(self.style.SUCCESS('Administrator created.'))
