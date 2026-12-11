from rest_framework.authentication import SessionAuthentication
from .models import Authenticator


class VerifiedSessionAuthentication(SessionAuthentication):
    def authenticate(self, request):
        result = super().authenticate(request)
        if not result:
            return None
        user, auth = result
        # Keep revocation live on every request without loading MFA secrets.
        version = Authenticator.objects.filter(user_id=user.pk, enabled=True).values_list('version', flat=True).first()
        if version is None or request.session.get('mfa_version') != version:
            return None
        return user, auth
