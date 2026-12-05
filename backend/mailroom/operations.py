from datetime import timedelta
from django.db.models import Min, Q
from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.response import Response
from .models import OperationalHeartbeat, Sender, Outbound, MailboxQuarantine, CampaignPreparation


def operations_report():
    now = timezone.now()
    beats = {item.name: item.seen_at for item in OperationalHeartbeat.objects.all()}
    stale = [name for name in ['sending-dispatch', 'mailbox-dispatch'] if name not in beats or now-beats[name] > timedelta(minutes=3)]
    blocked = Sender.objects.filter(status__in=['Paused', 'Not connected']).exclude(error='')
    return {
        'status': 'degraded' if stale or blocked.exists() else 'ok',
        'blockedMailboxes': list(blocked.order_by('email').values('id', 'email', 'status', 'error', 'consecutive_send_failures')[:100]),
        'blockedMailboxCount': blocked.count(),
        'pausedByBreaker': Sender.objects.filter(status='Paused', consecutive_send_failures__gte=1).count(),
        'staleDispatchers': stale,
        'heartbeats': {name: seen.isoformat() for name, seen in beats.items()},
        'mailboxesNeedingSync': Sender.objects.filter(status='Ready').filter(Q(last_sync__lt=now-timedelta(minutes=5)) | Q(last_sync__isnull=True)).count(),
        'quarantinedMessages': MailboxQuarantine.objects.count(),
        'uncertainMessages': Outbound.objects.filter(status='uncertain').count(),
        'failedPreparations': CampaignPreparation.objects.filter(status='failed').count(),
        'oldestDue': Outbound.objects.filter(status='queued', due_at__lte=now).aggregate(value=Min('due_at'))['value'],
    }


@api_view(['GET'])
def health(request):
    from .api import require_admin
    require_admin(request.user)
    return Response(operations_report())
