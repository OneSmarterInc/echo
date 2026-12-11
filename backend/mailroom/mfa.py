"""Password challenge followed by encrypted TOTP enrollment or verification."""

import hashlib
import secrets
import time
import pyotp
from django.contrib.auth import get_user_model, login, logout
from django.db import transaction
from django.middleware.csrf import get_token
from django.utils.crypto import constant_time_compare
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from rest_framework.views import APIView
from .models import Authenticator, Audit
from .transport import encrypt, decrypt
from .api import LoginThrottle


def private_response(request, data):
    response = Response({**data, 'csrfToken': get_token(request)})
    response['Cache-Control'] = 'no-store'
    response['Pragma'] = 'no-cache'
    return response


def begin(request, user):
    factor, _ = Authenticator.objects.only('enabled', 'version').get_or_create(user=user)
    logout(request)
    # logout.flush already discarded the old session key. SessionMiddleware
    # creates the fresh challenge session once when this response is saved.
    request.session['mfa_pending'] = {
        'user': user.pk,
        'hash': user.get_session_auth_hash(),
        'issued': time.time(),
        'version': factor.version,
        'enrolling': not factor.enabled,
    }
    if factor.enabled:
        return private_response(request, {'mfaRequired': True, 'setupRequired': False})
    secret = pyotp.random_base32()
    request.session['mfa_setup'] = encrypt(secret)
    return private_response(
        request,
        {
            'mfaRequired': True,
            'setupRequired': True,
            'secret': secret,
            'uri': pyotp.TOTP(secret).provisioning_uri(
                name=user.email, issuer_name='OneSmarter Echo'
            ),
        },
    )


class FactorThrottle(LoginThrottle):
    rate = '5/min'

    def identity(self, request):
        return str(request.session.get('mfa_pending', {}).get('user', 'anonymous'))


@method_decorator(csrf_protect, name='dispatch')
class VerifyFactor(APIView):
    # A pending password challenge, not an authenticated workspace session,
    # authorizes this endpoint. The dispatch-level CSRF check remains required.
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [LoginThrottle, FactorThrottle]

    def dispatch(self, request, *args, **kwargs):
        started = time.perf_counter()
        response = super().dispatch(request, *args, **kwargs)
        response['Server-Timing'] = f'mfa;dur={(time.perf_counter() - started) * 1000:.1f}'
        return response

    def post(self, request):
        pending = request.session.get('mfa_pending', {})
        if not pending or time.time() - pending.get('issued', 0) > 300:
            raise ValidationError('Sign-in expired. Start again with your email and password.')
        code = request.data.get('code', '') if isinstance(request.data, dict) else ''
        if not isinstance(code, str) or len(code) > 128:
            raise ValidationError('Enter a valid authenticator or recovery code.')
        code = code.strip().replace(' ', '')
        with transaction.atomic():
            # Serialize code consumption and factor resets, not unrelated
            # campaign mutations/imports that lock the account row.
            factor = Authenticator.objects.select_for_update().filter(user_id=pending['user']).first()
            if factor is None:
                raise ValidationError('Authenticator changed. Start sign-in again.')
            user = (
                get_user_model()
                .objects
                .filter(pk=pending['user'], is_active=True)
                .first()
            )
            if not user or not constant_time_compare(user.get_session_auth_hash(), pending['hash']):
                raise ValidationError('Account changed. Start sign-in again.')
            enrolling = not factor.enabled
            if pending.get('enrolling') != enrolling or pending['version'] != factor.version:
                raise ValidationError('Authenticator changed. Start sign-in again.')
            encrypted = request.session.get('mfa_setup') if enrolling else factor.secret
            if not encrypted:
                raise ValidationError('Start sign-in again to set up your authenticator.')
            secret = decrypt(encrypted)
            counter = int(time.time() // 30)
            matched = None
            totp = pyotp.TOTP(secret)
            if len(code) == 6 and code.isascii() and code.isdigit():
                for candidate in [counter, counter - 1, counter + 1]:
                    if candidate > factor.last_counter and constant_time_compare(
                        totp.at(candidate * 30), code
                    ):
                        matched = candidate
                        break
            recovered = False
            if matched is None and not enrolling:
                digest = hashlib.sha256(code.encode()).hexdigest()
                if digest in factor.recovery_hashes:
                    factor.recovery_hashes = [
                        item for item in factor.recovery_hashes if item != digest
                    ]
                    recovered = True
            if matched is None and not recovered:
                raise ValidationError(
                    'Invalid or already-used code. Try the next authenticator code.'
                )
            codes = []
            if enrolling:
                factor.secret = encrypted
                factor.enabled = True
                codes = [secrets.token_hex(16) for _ in range(8)]
                factor.recovery_hashes = [
                    hashlib.sha256(value.encode()).hexdigest() for value in codes
                ]
            if matched is not None:
                factor.last_counter = matched
            factor.save(update_fields=['secret', 'enabled', 'recovery_hashes', 'last_counter'])
            Audit.objects.create(
                actor=user,
                action='Enrolled authenticator'
                if enrolling
                else 'Signed in with recovery code'
                if recovered
                else 'Signed in with authenticator',
            )
        request.session.pop('mfa_pending', None)
        request.session.pop('mfa_setup', None)
        login(request, user, backend='django.contrib.auth.backends.ModelBackend')
        request.session['mfa_version'] = factor.version
        return private_response(request, {'authenticated': True, 'recoveryCodes': codes})
