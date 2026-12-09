"""Allowlisted table search and ordering before pagination."""
import json
from django.db.models import Q, Count, Case, When, Value, CharField
from rest_framework.exceptions import ValidationError

FIELDS = {
    'campaigns': ['name', 'status', 'table_audience', 'table_sent', 'table_replies'],
    'senders': ['email', 'host', 'imap', 'table_usage', 'status'],
    'suppression': ['email', 'reason', 'email'],
    'accounts': ['email', 'table_role', 'is_active', 'table_senders'],
}
SEARCH = {'campaigns': ['name', 'status'], 'senders': ['email', 'name', 'host', 'imap', 'status'],
          'suppression': ['email', 'reason'], 'accounts': ['email', 'first_name', 'last_name', 'username']}


def apply_queries(request, queries):
    from django.utils import timezone
    from datetime import timedelta
    try:
        configs = json.loads(request.headers.get('X-Echo-Queries', '{}'))
        if not isinstance(configs, dict) or set(configs) - FIELDS.keys():
            raise ValueError
        for collection, config in configs.items():
            if not isinstance(config, dict) or set(config) - {'search', 'sort'}:
                raise ValueError
            search, sort = config.get('search', ''), config.get('sort', '')
            if not isinstance(search, str) or not isinstance(sort, str) or len(search) > 200:
                raise ValueError
            rows = queries[collection]
            if search:
                predicate = Q()
                for field in SEARCH[collection]:
                    predicate |= Q(**{field + '__icontains': search})
                rows = rows.filter(predicate)
            if sort:
                key = sort.removeprefix('-')
                if not key.isdigit() or int(key) >= len(FIELDS[collection]):
                    raise ValueError
                field = FIELDS[collection][int(key)]
                if collection == 'campaigns' and field.startswith('table_'):
                    annotations = {
                        'table_audience': Count('enrollments', distinct=True),
                        'table_sent': Count('enrollments__outbound', filter=Q(enrollments__outbound__status='accepted'), distinct=True),
                        'table_replies': Count('enrollments', filter=Q(enrollments__incoming__isnull=False), distinct=True),
                    }
                    rows = rows.annotate(**{field: annotations[field]})
                if collection == 'senders' and field == 'table_usage':
                    rows = rows.annotate(table_usage=Count('enrollment__outbound', filter=Q(enrollment__outbound__status='accepted', enrollment__outbound__sent_at__gte=timezone.now()-timedelta(hours=24))))
                if collection == 'accounts':
                    if field == 'table_senders': rows = rows.annotate(table_senders=Count('senders'))
                    if field == 'table_role': rows = rows.annotate(table_role=Case(When(is_superuser=True, then=Value('Super Admin')), When(is_staff=True, then=Value('Admin')), default=Value('User'), output_field=CharField()))
                rows = rows.order_by(('-' if sort.startswith('-') else '') + field, 'pk')
            queries[collection] = rows
    except (ValueError, TypeError):
        raise ValidationError('Invalid table search or sort selection.')
