from rest_framework.decorators import api_view
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from .audience import audience_summary
from .scheduling import scheduled_start
from .serializers import ids, Boolean, Zone, Start
from rest_framework import serializers
from django.utils import timezone


class AudienceRequest(serializers.Serializer):
    campaignId = serializers.UUIDField(required=False)
    groupIds = ids()
    senderIds = ids(required=False, default=list)
    excludeRecent = Boolean(default=False)
    timezone = Zone(max_length=100, default='UTC')
    start = Start(allow_blank=True, default='')


@api_view(['POST'])
def preview_audience(request):
    serializer = AudienceRequest(data=request.data)
    serializer.is_valid(raise_exception=True)
    config = serializer.validated_data
    start = scheduled_start(config)
    unchanged_launched_start = False
    if config.get('campaignId'):
        from django.shortcuts import get_object_or_404
        from .api import owned
        from .models import Campaign
        campaign = get_object_or_404(owned(Campaign.objects.all(), request.user), pk=config['campaignId'])
        unchanged_launched_start = (
            campaign.enrollments.exists()
            and config['start'] == campaign.config.get('start', '')
            and config['timezone'] == campaign.config.get('timezone', 'UTC')
        )
    if start and start <= timezone.now() and not unchanged_launched_start:
        raise ValidationError('Choose a future time in the selected time zone, or clear it to start now.')
    result = audience_summary(config, request.user)
    from .models import Group
    groups = Group.objects.filter(pk__in=config['groupIds'])
    result['columns'] = sorted({key for group in groups for key in (group.columns or ['email', 'name', 'first_name', 'last_name', 'company'])})
    if 'name' in result['columns']:
        result['columns'] = sorted(set(result['columns']) | {'first_name', 'last_name'})
    result['startUtc'] = start.isoformat() if start else None
    result['timezone'] = config['timezone']
    from .api import sender_scope
    result['senders'] = [
        {'id': str(sender.pk), 'email': sender.email, 'status': sender.status, 'limit': sender.limit, 'hourlyLimit': sender.hourly_limit, 'minInterval': sender.min_interval}
        for sender in sender_scope(request.user).filter(pk__in=config['senderIds'], status='Ready').order_by('pk')
    ]
    return Response(result)
