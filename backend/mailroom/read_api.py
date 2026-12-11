"""Bounded workspace projections; legacy snapshots remain available to old clients."""
import csv
import io
import json
from django.contrib.auth import get_user_model
from django.db.models import Count, Exists, OuterRef, Q, Max, Prefetch, Case, When, Value, CharField
from django.db.models.functions import ExtractHour
from django.http import StreamingHttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from .models import AccountSuppression, Campaign, Group, Contact, Enrollment, Outbound, Incoming, Template, Suppression, CampaignPreparation
from .concurrency import revisions
from .account_suppression import blocked_expression, portal_rows

PAGE_SIZE = 50
COLLECTIONS = {'senders', 'groups', 'campaigns', 'templates', 'conversations', 'queue', 'suppression', 'accounts'}


def pages_for(request):
    try:
        pages = json.loads(request.headers.get('X-Echo-Pages', '{}'))
        if not isinstance(pages, dict) or set(pages) - COLLECTIONS or any(type(v) is not int or not 0 <= v <= 100000 for v in pages.values()):
            raise ValueError()
        return pages
    except (ValueError, TypeError):
        raise ValidationError('Invalid page selection.')


def page_of(query, page):
    total = query.count()
    page = min(page, max(0, (total - 1) // PAGE_SIZE))
    return list(query[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]), {'page': page, 'total': total, 'size': PAGE_SIZE}


def campaign_query(user):
    return Campaign.objects.filter(deleted_at__isnull=True) if user.is_staff else Campaign.objects.filter(owner=user, deleted_at__isnull=True)


def hour_counts(query, field):
    return dict(query.annotate(hour=ExtractHour(field)).values('hour').annotate(n=Count('id')).values_list('hour', 'n'))


def conversation_rows(items):
    from django.db.models import F, Window
    from django.db.models.functions import RowNumber, Substr, Coalesce
    identifiers = [item.pk for item in items]
    incoming = Incoming.objects.filter(enrollment_id__in=identifiers)
    outgoing = Outbound.objects.filter(enrollment_id__in=identifiers, status__in=['accepted', 'queued', 'sending', 'uncertain'])
    counts = {row['enrollment_id']: row for row in incoming.values('enrollment_id').annotate(n=Count('id'), unread=Count('id', filter=Q(unread=True)), unarchived=Count('id', filter=Q(archived=False)))}
    outgoing_counts = dict(outgoing.values('enrollment_id').annotate(n=Count('id')).values_list('enrollment_id', 'n'))
    ins = {row['enrollment_id']: row for row in incoming.annotate(position=Window(RowNumber(), partition_by=[F('enrollment_id')], order_by=[F('received_at').desc(), F('id').desc()]), preview=Substr('body', 1, 200)).filter(position=1).values('id', 'enrollment_id', 'subject', 'received_at', 'preview')}
    outs = {row['enrollment_id']: row for row in outgoing.annotate(time=Coalesce('sent_at', 'due_at'), position=Window(RowNumber(), partition_by=[F('enrollment_id')], order_by=[F('due_at').desc(), F('id').desc()]), preview=Substr('body', 1, 200)).filter(position=1).values('id', 'enrollment_id', 'time', 'preview', 'status')}
    result = []
    for item in items:
        latest, count = ins[item.pk], counts[item.pk]
        messages = [{'id': str(latest['id']), 'direction': 'in', 'body': latest['preview'], 'time': latest['received_at'].isoformat()}]
        if item.pk in outs:
            outgoing_row = outs[item.pk]
            messages.append({'id': str(outgoing_row['id']), 'direction': 'out', 'body': outgoing_row['preview'], 'time': outgoing_row['time'].isoformat(), 'status': outgoing_row['status']})
        messages.sort(key=lambda row: (row['time'], row['id']))
        result.append({'id': str(item.pk), 'campaignId': str(item.campaign_id), 'senderId': str(item.sender_id),
            'contact': {'id': str(item.pk), 'name': item.name, 'email': item.email, 'company': item.company},
            'subject': latest['subject'], 'messages': messages, 'unread': bool(count['unread']), 'archived': not count['unarchived'],
            'messageCount': count['n'] + outgoing_counts.get(item.pk, 0),
            'category': 'Replied' if messages[-1]['direction'] == 'out' else 'Needs reply'})
    return result


def compact_state(request, pages=None):
    from .api import snapshot, sender_scope, owned
    from .integration_api import provenance
    user = request.user
    raw_collections = request.headers.get('X-Echo-Collections')
    requested = set(raw_collections.split(',')) if raw_collections else COLLECTIONS | {'draft', 'activity'}
    if requested - (COLLECTIONS | {'draft', 'activity'}):
        raise ValidationError('Invalid page collection selection.')
    requested.add('accounts')
    pages = pages if pages is not None else pages_for(request)
    campaigns = campaign_query(user)
    workspace = bool(raw_collections) or request.headers.get("X-Echo-Projection") == "workspace"
    suppressions = Suppression.objects.all()
    if not user.is_staff:
        suppressions = suppressions.filter(Q(email__in=Contact.objects.filter(group__owner=user).values('email')) | Q(email__in=Enrollment.objects.filter(campaign__owner=user).values('email')) | Q(email__in=AccountSuppression.objects.filter(owner=user).values('email')))
    queries = {
        'senders': sender_scope(user).order_by('email'),
        'groups': owned(Group.objects.select_related('owner', 'created_by_key').annotate(contact_count=Count('contacts')), user).order_by('name', 'id'),
        'templates': owned(Template.objects.all(), user).order_by('id'),
        'accounts': (get_user_model().objects.all() if user.is_staff else get_user_model().objects.filter(pk=user.pk)).order_by('id'),
        'suppression': suppressions.order_by('email'),
        'campaigns': campaigns.select_related('owner', 'created_by_key').prefetch_related('senders').order_by('-created', '-id'),
        'conversations': Enrollment.objects.filter(campaign__in=campaigns).annotate(latest=Max('incoming__received_at')).filter(latest__isnull=False).order_by('-latest', '-id'),
        'queue': Outbound.objects.filter(enrollment__campaign__in=campaigns).filter(Q(status__in=['queued', 'sending', 'uncertain', 'failed', 'preparing', 'prepared']) | Q(delivery__in=['reported', 'bounce_reported'])).select_related('enrollment__campaign', 'enrollment__sender').defer('body', 'html', 'enrollment__attributes', 'enrollment__sender__credential', 'enrollment__sender__signature_html', 'enrollment__sender__signature_css').order_by('due_at', 'id'),
    }
    if raw_collections and requested == {'accounts'}:
        queries['accounts'] = get_user_model().objects.filter(pk=user.pk)
    if workspace:
        queries['queue'] = Outbound.objects.none()
    from .table_queries import apply_queries
    apply_queries(request, queries)
    queries['suppression'] = portal_rows(user, queries['suppression'], json.loads(request.headers.get('X-Echo-Queries', '{}')).get('suppression', {}))
    rows, pagination = {}, {}
    for field, query in queries.items():
        if field not in requested:
            rows[field] = []
            continue
        rows[field], pagination[field] = page_of(query, pages.get(field, 0))
    from types import SimpleNamespace
    rows['suppression'] = [SimpleNamespace(**item) for item in rows['suppression']]
    # A deep link can refer to a record outside the first page.
    from .api import check_id
    for field, header in [('campaigns', 'X-Echo-Campaign'), ('groups', 'X-Echo-Group'), ('conversations', 'X-Echo-Conversation')]:
        identifier = request.headers.get(header)
        if identifier and field in requested:
            identifier = check_id(identifier)
            if not any(item.pk == identifier for item in rows[field]):
                query = campaign_query(user).select_related('owner', 'created_by_key').prefetch_related('senders') if field == 'campaigns' else owned(Group.objects.select_related('owner', 'created_by_key').annotate(contact_count=Count('contacts')), user)
                if field == 'conversations':
                    query = Enrollment.objects.filter(campaign__in=campaigns, incoming__isnull=False).distinct()
                rows[field].append(get_object_or_404(query, pk=identifier))
    # Reuse established credential omission and account serialization, but never
    # materialize historical campaigns/contacts in this base projection.
    selection = {field: [str(item.pk) for item in rows[field]] for field in ['senders', 'templates', 'accounts']}
    selection['accounts'] = list(set(selection['accounts'] + [str(user.pk)]))
    selection['suppression'] = [item.email for item in rows['suppression']]
    selection['_includeDraft'] = 'draft' in requested
    selection['_includeActivity'] = 'activity' in requested
    state = snapshot(user, selection)
    if raw_collections:
        state['loadedCollections'] = sorted(requested)
    for collection in ['senders', 'accounts', 'suppression']:
        positions = {str(item.email if collection == 'suppression' else item.pk): i for i, item in enumerate(rows[collection])}
        state[collection].sort(key=lambda item: positions.get(str(item.get('email' if collection == 'suppression' else 'id')), len(positions)))
    state['pagination'] = pagination
    state['groups'] = [{'id': str(g.id), 'name': g.name, 'description': g.description, 'columns': g.columns, 'revision': g.revision,
                        'contacts': [], 'contactCount': g.contact_count, **provenance(g)} for g in rows['groups']]
    ids = [c.pk for c in rows['campaigns']]
    job_counts = {row['enrollment__campaign_id']: row for row in Outbound.objects.filter(enrollment__campaign_id__in=ids).values('enrollment__campaign_id').annotate(
        estimatedDelivered=Count('id', filter=Q(status='accepted') & ~Q(delivery__in=['bounce_reported', 'bounced'])), imageLoads=Count('id', filter=Q(status='accepted', first_image_load_at__isnull=False)), readReceipts=Count('id', filter=Q(status='accepted', read_receipt_at__isnull=False)), deliveryReported=Count('id', filter=Q(status='accepted', delivery='reported')), bounceReported=Count('id', filter=Q(status='accepted', delivery='bounce_reported')), accepted=Count('id', filter=Q(status='accepted')), confirmed=Count('id', filter=Q(status='accepted', delivery='confirmed')),
        bounced=Count('id', filter=Q(status='accepted', delivery='bounced')), failed=Count('id', filter=Q(status='failed')))}
    recipient_counts = dict(Enrollment.objects.filter(campaign_id__in=ids).values('campaign_id').annotate(n=Count('id')).values_list('campaign_id', 'n'))
    reply_counts = dict(Incoming.objects.filter(enrollment__campaign_id__in=ids).values('enrollment__campaign_id').annotate(n=Count('enrollment_id', distinct=True)).values_list('enrollment__campaign_id', 'n'))
    start = timezone.now().replace(hour=0, minute=0, second=0, microsecond=0)
    sent_by_campaign = {}
    for row in Outbound.objects.filter(enrollment__campaign_id__in=ids, sent_at__gte=start).annotate(hour=ExtractHour('sent_at')).values('enrollment__campaign_id', 'hour').annotate(n=Count('id')):
        sent_by_campaign[(row['enrollment__campaign_id'], row['hour'])] = row['n']
    replies_by_campaign = {}
    for row in Incoming.objects.filter(enrollment__campaign_id__in=ids, received_at__gte=start).annotate(hour=ExtractHour('received_at')).values('enrollment__campaign_id', 'hour').annotate(n=Count('id')):
        replies_by_campaign[(row['enrollment__campaign_id'], row['hour'])] = row['n']
    preparations = dict(CampaignPreparation.objects.filter(campaign_id__in=ids).values_list('campaign_id', 'status'))
    state['campaigns'] = []
    for campaign in rows['campaigns']:
        counts = job_counts.get(campaign.pk, {})
        state['campaigns'].append({**campaign.config, 'id': str(campaign.pk), 'name': campaign.name, 'status': campaign.status,
            **provenance(campaign), 'senderIds': [str(s.pk) for s in campaign.senders.all()], 'created': campaign.created.isoformat(), 'audience': [],
            'preparationStatus': preparations.get(campaign.pk, 'complete'), 'audienceCount': recipient_counts.get(campaign.pk, 0), 'replies': reply_counts.get(campaign.pk, 0),
            **{key: counts.get(key, 0) for key in ['estimatedDelivered', 'accepted', 'confirmed', 'bounced', 'failed', 'imageLoads', 'readReceipts', 'deliveryReported', 'bounceReported']},
            'hourly': [{'hour': h, 'sent': sent_by_campaign.get((campaign.pk, h), 0), 'replies': replies_by_campaign.get((campaign.pk, h), 0)} for h in range(24)]})
    state['conversations'] = conversation_rows(rows['conversations'])
    from .scheduling import queue_timing
    timing_cache = {}
    state['queue'] = [{'id': str(j.pk), 'email': j.enrollment.email, 'campaign': j.enrollment.campaign.name,
        'status': {'reported': 'Delivery reported', 'bounce_reported': 'Bounce reported'}.get(j.delivery, j.status),
        'due': j.due_at.isoformat(), **queue_timing(j, timing_cache), 'error': j.error or ('Unverified delivery report; review with provider.' if j.delivery in ['reported', 'bounce_reported'] else '')} for j in rows['queue']]
    if workspace:
        state['hourly'] = []
        state['metrics'] = {'activeCampaigns': campaigns.filter(status='Running').count() if not raw_collections or 'campaigns' in requested else 0}
    else:
        sent_hours = hour_counts(Outbound.objects.filter(enrollment__campaign__in=campaigns, sent_at__gte=start), 'sent_at')
        reply_hours = hour_counts(Incoming.objects.filter(enrollment__campaign__in=campaigns, received_at__gte=start), 'received_at')
        state['hourly'] = [{'hour': h, 'sent': sent_hours.get(h, 0), 'replies': reply_hours.get(h, 0)} for h in range(24)]
        jobs = Outbound.objects.filter(enrollment__campaign__in=campaigns)
        state['metrics'] = jobs.aggregate(estimatedDelivered=Count('id', filter=Q(status='accepted') & ~Q(delivery__in=['bounce_reported', 'bounced'])), imageLoads=Count('id', filter=Q(status='accepted', first_image_load_at__isnull=False)), readReceipts=Count('id', filter=Q(status='accepted', read_receipt_at__isnull=False)), deliveryReported=Count('id', filter=Q(status='accepted', delivery='reported')), bounceReported=Count('id', filter=Q(status='accepted', delivery='bounce_reported')), sent=Count('id', filter=Q(status='accepted')), bounced=Count('id', filter=Q(status='accepted', delivery='bounced')), confirmed=Count('id', filter=Q(status='accepted', delivery='confirmed')))
        state['metrics']['replies'] = Incoming.objects.filter(enrollment__campaign__in=campaigns).values('enrollment_id').distinct().count()
        state['metrics']['activeCampaigns'] = campaigns.filter(status='Running').count()
    revision_state = {**state, 'senders': [], 'accounts': []}
    state['revisions'].update(revisions(revision_state, {}))
    return state


@api_view(['POST'])
def change_view(request):
    data = request.data
    if not isinstance(data, dict) or data.get('collection') not in COLLECTIONS or type(data.get('page')) is not int or not 0 <= data['page'] <= 100000:
        raise ValidationError('Choose a valid collection and page.')
    pages = pages_for(request)
    pages[data['collection']] = data['page']
    return Response(compact_state(request, pages))


def contacts_query(request, kind, identifier):
    if kind == 'groups':
        query = Group.objects.all() if request.user.is_staff else Group.objects.filter(owner=request.user)
        owner = get_object_or_404(query, pk=identifier)
        rows = Contact.objects.filter(group=owner)
    elif kind == 'campaigns':
        owner = get_object_or_404(campaign_query(request.user), pk=identifier)
        rows = Enrollment.objects.filter(campaign=owner)
    else:
        raise ValidationError('Unknown recipient collection.')
    search = request.query_params.get('search', '')[:200]
    return rows.filter(Q(email__icontains=search) | Q(name__icontains=search) | Q(company__icontains=search)).order_by('email', 'id')


@api_view(['GET'])
def contacts_page(request, kind, identifier):
    try:
        page = int(request.query_params.get('page', 0))
        if page < 0 or page > 100000:
            raise ValueError()
    except ValueError:
        raise ValidationError('Invalid page.')
    query = contacts_query(request, kind, identifier).annotate(blocked=blocked_expression(OuterRef('campaign__owner_id') if kind == 'campaigns' else OuterRef('group__owner_id')))
    if kind == 'campaigns':
        query = query.annotate(replied=Exists(Incoming.objects.filter(enrollment=OuterRef('pk')))).prefetch_related(
            Prefetch('outbound', queryset=Outbound.objects.filter(is_reply=False).only('id', 'enrollment_id', 'step', 'occurrence', 'status', 'delivery', 'sent_at', 'error', 'read_receipt_at', 'first_image_load_at', 'image_tracking').order_by('step', 'occurrence')))
    sort = request.query_params.get('sort', '1')
    fields = {'0': 'name', '1': 'email', '2': 'company', '3': 'contact_status'}
    query = query.annotate(contact_status=Case(When(blocked=True, then=Value('Suppressed')), default=Value('Available'), output_field=CharField()))
    if kind == 'campaigns':
        fields['4'] = 'delivery_status'
        query = query.annotate(contact_status=Case(When(blocked=True, then=Value('Suppressed')), When(replied=True, then=Value('Replied')), When(stopped=True, then=Value('Stopped')), default=Value('Available'), output_field=CharField()), delivery_status=Max('outbound__delivery'))
    if sort.removeprefix('-') not in fields:
        raise ValidationError('Unknown recipient sort column.')
    query = query.order_by(('-' if sort.startswith('-') else '') + fields[sort.removeprefix('-')], 'id')
    rows, pagination = page_of(query, page)
    items = []
    for c in rows:
        item = {'id': str(c.pk), 'name': c.name, 'email': c.email, 'company': c.company, 'attributes': c.attributes, 'blocked': c.blocked}
        if kind == 'campaigns':
            item.update(replied=c.replied, stopped=c.stopped, deliveries=[{
                'id': str(j.pk), 'step': j.step, 'occurrence': j.occurrence,
                'status': {'reported': 'Delivery reported', 'bounce_reported': 'Bounce reported', 'confirmed': 'Delivery confirmed', 'bounced': 'Bounced'}.get(j.delivery, 'Delivered — estimated' if j.status == 'accepted' else j.status),
                'imageTracking': j.image_tracking, 'firstImageLoadAt': j.first_image_load_at, 'sentAt': j.sent_at, 'readReceiptAt': j.read_receipt_at, 'error': j.error,
            } for j in c.outbound.all()])
        items.append(item)
    return Response({'pagination': pagination, 'items': items})


@api_view(['GET'])
def export_contacts(request, kind, identifier):
    rows = contacts_query(request, kind, identifier)
    def csv_rows():
        yield 'email,name,company\r\n'
        for c in rows.iterator(chunk_size=1000):
            output = io.StringIO()
            values = [c.email, c.name, c.company]
            csv.writer(output).writerow(["'" + value if value and value[0] in '=+-@\t\r\n' else value for value in values])
            yield output.getvalue()
    response = StreamingHttpResponse(csv_rows(), content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="contacts.csv"'
    response['Cache-Control'] = 'no-store'
    return response


@api_view(['GET'])
def message_page(request, identifier):
    item = get_object_or_404(Enrollment.objects.filter(campaign__in=campaign_query(request.user), incoming__isnull=False).distinct(), pk=identifier)
    try:
        page = int(request.query_params.get('page', 0))
        if not 0 <= page <= 100000:
            raise ValueError()
    except ValueError:
        raise ValidationError('Invalid page.')
    incoming = item.incoming.values('id', 'body', 'received_at').order_by()
    outgoing = item.outbound.filter(status__in=['accepted', 'queued', 'sending', 'uncertain']).order_by()
    # UNION of aligned projections is paged in SQL; bodies outside the page are not loaded.
    from django.db.models import CharField, Value, F
    from django.db.models.functions import Cast, Coalesce
    left = incoming.annotate(key=Cast('id', CharField()), direction=Value('in'), time=F('received_at'), status=Value('received')).values('key', 'body', 'direction', 'time', 'status')
    right = outgoing.annotate(key=Cast('id', CharField()), direction=Value('out'), time=Coalesce('sent_at', 'due_at')).values('key', 'body', 'direction', 'time', 'status')
    union = left.union(right, all=True).order_by('-time', '-key')
    rows, pagination = page_of(union, page)
    return Response({'pagination': pagination, 'items': [{'id': row['key'], **{k: v for k, v in row.items() if k != 'key'}} for row in reversed(rows)]})
