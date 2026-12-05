"""Container probes; no mailbox credentials or external provider calls."""
import os
import sys
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

if sys.argv[1] == 'api':
    host = urlsplit(os.environ.get('PUBLIC_URL', 'http://localhost')).netloc
    request = Request('http://127.0.0.1:8000/api/health/', headers={'Host': host, 'X-Forwarded-Proto': 'https'})
    with urlopen(request, timeout=5) as response:
        assert response.status == 200
elif sys.argv[1] == 'beat':
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
    import django
    django.setup()
    from datetime import timedelta
    from django.utils import timezone
    from mailroom.models import OperationalHeartbeat
    assert OperationalHeartbeat.objects.filter(name='sending-dispatch', seen_at__gte=timezone.now()-timedelta(minutes=3)).exists()
else:
    raise SystemExit('Unknown health probe')
