from rest_framework.authentication import SessionAuthentication
from .models import Authenticator


class VerifiedSessionAuthentication(SessionAuthentication):
    def authenticate(self, request):
        result = super().authenticate(request)
        if not result:
            return None
        user, auth = result
        factor = Authenticator.objects.filter(user=user, enabled=True).first()
        if not factor or request.session.get('mfa_version') != factor.version:
            return None
        return user, auth
