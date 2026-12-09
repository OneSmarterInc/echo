"""Owner-scoped bounce investigation. Review never resends or removes opt-outs."""
from django.db import transaction
from django.db.models import Q, Count
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from .models import Outbound, Audit
from .read_api import campaign_query
from .bounces import CATEGORIES, explain

SORTS = {'email': 'enrollment__email', 'sender': 'enrollment__sender__email',
         'step': 'step', 'category': 'bounce_category', 'reported': 'bounce_reported_at',
         'sent': 'sent_at', 'reviewed': 'bounce_reviewed_at', 'subject': 'subject'}


def scoped(request, identifier):
    campaign = get_object_or_404(campaign_query(request.user), pk=identifier)
    return Outbound.objects.filter(enrollment__campaign=campaign, delivery__in=['bounce_reported', 'bounced'])


@api_view(['GET'])
def analysis(request, identifier):
    rows = scoped(request, identifier)
    summary = dict(rows.values('bounce_category').annotate(n=Count('id')).values_list('bounce_category', 'n'))
    params = request.query_params
    try:
        page, size = int(params.get('page', 0)), int(params.get('size', 25))
        if page < 0 or page > 100000 or size not in {25, 50, 100}:
            raise ValueError
    except ValueError:
        raise ValidationError('Choose a valid page and page size.')
    category = params.get('category', '')
    if category:
        if category not in CATEGORIES:
            raise ValidationError('Unknown bounce category.')
        rows = rows.filter(bounce_category=category)
    search = params.get('search', '').strip()[:200]
    if search:
        rows = rows.filter(Q(enrollment__email__icontains=search) | Q(enrollment__sender__email__icontains=search)
                           | Q(subject__icontains=search) | Q(message_id__icontains=search)
                           | Q(bounce_evidence__diagnostic__icontains=search))
    order = params.get('sort', '-reported')
    if order.removeprefix('-') not in SORTS:
        raise ValidationError('Unknown sort column.')
    total = rows.count()
    page = min(page, max(0, (total - 1) // size))
    field = ('-' if order.startswith('-') else '') + SORTS[order.removeprefix('-')]
    rows = rows.order_by(field, 'id').select_related('enrollment__sender').defer('body', 'html', 'enrollment__attributes', 'enrollment__sender__credential')[page*size:(page+1)*size]
    items = []
    for job in rows:
        label, guidance = CATEGORIES.get(job.bounce_category, CATEGORIES['unknown'])
        items.append({'id': str(job.pk), 'email': job.enrollment.email, 'sender': job.enrollment.sender.email,
                      'senderId': str(job.enrollment.sender_id), 'subject': job.subject, 'step': job.step,
                      'messageId': job.message_id, 'sent': job.sent_at, 'reported': job.bounce_reported_at,
                      'reviewed': job.bounce_reviewed_at, 'category': job.bounce_category,
                      'label': label, 'guidance': guidance, 'evidence': job.bounce_evidence,
                      'analysis': explain(job.bounce_evidence, job.bounce_category),
                      'delivery': job.delivery, 'stopped': job.enrollment.stopped})
    return Response({'items': items, 'page': page, 'size': size, 'total': total, 'summary': summary})


@api_view(['POST'])
def review(request, identifier, job_id):
    with transaction.atomic():
        job = get_object_or_404(scoped(request, identifier).select_for_update(), pk=job_id)
        if not job.bounce_reviewed_at:
            job.bounce_reviewed_at = timezone.now()
            job.save(update_fields=['bounce_reviewed_at'])
            Audit.objects.create(actor=request.user, action='Reviewed bounce evidence', target_kind='outbound', target_id=str(job.pk))
    return Response({'reviewed': job.bounce_reviewed_at})


@api_view(['GET', 'POST'])
def recover(request, identifier, job_id):
    from django.core.cache import cache
    from .bounce_recovery import recover_report, recovery_key
    job = get_object_or_404(scoped(request, identifier), pk=job_id)
    key = recovery_key(job.pk)
    if request.method == 'GET':
        return Response(cache.get(key) or {'state': 'expired', 'message': 'Recovery status expired. You can try again.'})
    if cache.add(key + ':lock', True, timeout=180):
        cache.set(key, {'state': 'queued', 'message': 'Searching the sender inbox for this report…'}, timeout=600)
        try:
            recover_report.delay(str(job.pk))
        except Exception:
            cache.delete(key + ':lock')
            cache.set(key, {'state': 'error', 'message': 'Recovery could not start. Check the background worker and try again.'}, timeout=600)
    return Response(cache.get(key) or {'state': 'queued', 'message': 'Recovery is already running.'}, status=202)
