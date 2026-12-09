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
                      'label': explain(job.bounce_evidence, job.bounce_category)['title'], 'guidance': guidance, 'evidence': job.bounce_evidence,
                      'analysis': explain(job.bounce_evidence, job.bounce_category),
                      'supportRequest': f"Please trace the message from {job.enrollment.sender.email} to {job.enrollment.email}, sent {job.sent_at}. Message-ID: {job.message_id}. Reported response: {job.bounce_evidence.get('diagnostic') or job.bounce_evidence.get('status') or 'Not retained'}. Please identify the rejecting system and the specific cause or rule, if available.",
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
    job = get_object_or_404(scoped(request, identifier), pk=job_id)
    if request.method == 'GET':
        return Response({'state': job.recovery_state, 'message': job.recovery_message})
    if job.recovery_state not in {'pending', 'queued', 'running'}:
        scoped(request, identifier).filter(pk=job.pk).exclude(recovery_state__in=['pending', 'queued', 'running']).update(
            recovery_state='pending', recovery_message='Queued for report recovery.')
    return Response({'state': 'pending', 'message': 'Queued for report recovery. The worker checks the queue every minute.'}, status=202)


@api_view(['GET', 'POST'])
def recover_all(request, identifier):
    from .bounce_recovery import missing_reports
    rows = scoped(request, identifier)
    unresolved = missing_reports(rows)
    if request.method == 'POST':
        count = unresolved.exclude(recovery_state__in=['queued', 'running']).update(
            recovery_state='pending', recovery_message='Queued for report recovery.')
        Audit.objects.create(actor=request.user, action='Requested campaign bounce recovery', target_kind='campaign', target_id=str(identifier))
    counts = dict(unresolved.values('recovery_state').annotate(n=Count('id')).values_list('recovery_state', 'n'))
    return Response({'pending': sum(counts.get(state, 0) for state in ['idle', 'pending', 'queued', 'running']),
                     'unresolved': unresolved.count(), 'recovered': rows.filter(recovery_state='complete').count(),
                     'failed': sum(counts.get(state, 0) for state in ['error', 'not_found', 'limited']),
                     'requested': count if request.method == 'POST' else 0})
