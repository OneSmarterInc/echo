"""Bounded, searchable sending queue; no workspace-wide serialization."""

from django.db.models import Q
from rest_framework.decorators import api_view
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from .models import Outbound
from .read_api import campaign_query
from .scheduling import queue_timing

SORTS = {
    'email': 'enrollment__email',
    'campaign': 'enrollment__campaign__name',
    'sender': 'enrollment__sender__email',
    'status': 'status',
    'due': 'due_at',
    'error': 'error',
}
STATUSES = {
    'queued',
    'prepared',
    'preparing',
    'sending',
    'failed',
    'uncertain',
    'reported',
    'bounce_reported',
}


@api_view(['GET'])
def queue(request):
    params = request.query_params
    try:
        page, size = int(params.get('page', 0)), int(params.get('size', 25))
        if not 0 <= page <= 100000 or size not in {25, 50, 100}:
            raise ValueError()
    except ValueError:
        raise ValidationError('Choose a valid page and page size.')
    sort = params.get('sort', 'due')
    if sort.removeprefix('-') not in SORTS:
        raise ValidationError('Choose a valid sort column.')
    status = params.get('status', '')
    if status and status not in STATUSES:
        raise ValidationError('Choose a valid queue status.')
    rows = Outbound.objects.filter(enrollment__campaign__in=campaign_query(request.user)).filter(
        Q(status__in=['queued', 'prepared', 'preparing', 'sending', 'failed', 'uncertain'])
        | Q(delivery__in=['reported', 'bounce_reported'])
    )
    search = params.get('search', '').strip()[:200]
    if search:
        rows = rows.filter(
            Q(enrollment__email__icontains=search)
            | Q(enrollment__campaign__name__icontains=search)
            | Q(enrollment__sender__email__icontains=search)
        )
    if status:
        rows = rows.filter(
            **{'delivery' if status in {'reported', 'bounce_reported'} else 'status': status}
        )
    total = rows.count()
    page = min(page, max(0, (total - 1) // size))
    order = ('-' if sort.startswith('-') else '') + SORTS[sort.removeprefix('-')]
    rows = (
        rows.order_by(order, 'id')
        .select_related('enrollment__campaign', 'enrollment__sender')
        .defer(
            'body',
            'html',
            'enrollment__attributes',
            'enrollment__sender__credential',
            'enrollment__sender__signature_html',
            'enrollment__sender__signature_css',
        )[page * size : (page + 1) * size]
    )
    cache, items = {}, []
    for job in rows:
        timing = queue_timing(job, cache)
        items.append(
            {
                'id': str(job.pk),
                'email': job.enrollment.email,
                'campaign': job.enrollment.campaign.name,
                'sender': job.enrollment.sender.email,
                'step': job.step,
                'isReply': job.is_reply,
                'status': job.status,
                'delivery': job.delivery,
                'due': job.due_at.isoformat(),
                'error': job.error,
                **timing,
            }
        )
    return Response({'items': items, 'page': page, 'size': size, 'total': total})
