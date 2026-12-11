"""Date-bounded dashboard aggregates and searchable recipient groups."""
import calendar
from datetime import date, datetime, time, timedelta, timezone as dt_timezone
from django.db.models import Count, Q
from django.db.models.functions import TruncHour, TruncDay, TruncMonth
from rest_framework.decorators import api_view
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from .models import Outbound, Incoming, Group
from .read_api import campaign_query


@api_view(["GET"])
def dashboard(request):
    try:
        start = date.fromisoformat(request.query_params["from"])
        end = date.fromisoformat(request.query_params["to"])
        if start > end or end.year > 9998 or (end - start).days > 3660:
            raise ValueError()
    except (KeyError, ValueError):
        raise ValidationError("Choose a valid date range of up to ten years.")
    lower = datetime.combine(start, time.min, tzinfo=dt_timezone.utc)
    upper = datetime.combine(end + timedelta(days=1), time.min, tzinfo=dt_timezone.utc)
    # Calendar months, rather than assuming every month contains 30 days.
    month = start.month + 3
    year = start.year + (month - 1) // 12
    month = (month - 1) % 12 + 1
    three_months = date(year, month, min(start.day, calendar.monthrange(year, month)[1]))
    grain = "hour" if start == end else "month" if end >= three_months else "day"
    truncate = {"hour": TruncHour, "day": TruncDay, "month": TruncMonth}[grain]
    source = request.query_params.get('source', 'all')
    if source not in {'all', 'api', 'portal'}:
        raise ValidationError('Choose All, API or Portal.')
    campaigns = campaign_query(request.user)
    if source != 'all':
        campaigns = campaigns.filter(created_via=source)
    jobs = Outbound.objects.filter(enrollment__campaign__in=campaigns, status="accepted", sent_at__gte=lower, sent_at__lt=upper)
    replied_back = jobs.filter(is_reply=True).count()
    jobs = jobs.filter(is_reply=False)
    replies = Incoming.objects.filter(enrollment__campaign__in=campaigns, received_at__gte=lower, received_at__lt=upper)
    def counts(query, field):
        return dict(query.annotate(bucket=truncate(field, tzinfo=dt_timezone.utc)).values("bucket").annotate(n=Count("id")).values_list("bucket", "n"))
    sent_counts, reply_counts = counts(jobs, "sent_at"), counts(replies, "received_at")
    cursor = lower.replace(day=1) if grain == "month" else lower
    buckets = []
    while cursor < upper:
        buckets.append({"date": cursor.isoformat(), "sent": sent_counts.get(cursor, 0), "replies": reply_counts.get(cursor, 0)})
        if grain == "month":
            cursor = cursor.replace(year=cursor.year + (cursor.month == 12), month=cursor.month % 12 + 1)
        else:
            cursor += timedelta(hours=1) if grain == "hour" else timedelta(days=1)
    metrics = jobs.aggregate(sent=Count("id"), bounceReported=Count("id", filter=Q(delivery="bounce_reported")), estimatedDelivered=Count("id", filter=~Q(delivery__in=["bounce_reported", "bounced"])))
    metrics["replies"] = replies.count()
    metrics["repliedBack"] = replied_back
    metrics['activeCampaigns'] = campaigns.filter(status='Running').count()
    from .api import sender_scope
    from django.db.models import Sum
    senders = sender_scope(request.user).filter(status='Ready')
    if source != 'all':
        senders = senders.filter(campaign__in=campaigns).distinct()
    metrics['capacity'] = senders.aggregate(n=Sum('limit'))['n'] or 0
    return Response({"metrics": metrics, "buckets": buckets, "grain": grain, "from": start.isoformat(), "to": end.isoformat()})


@api_view(["GET"])
def groups(request):
    from .integration_api import provenance
    rows = Group.objects.select_related('owner', 'created_by_key')
    if not request.user.is_staff:
        rows = rows.filter(owner=request.user)
    search = request.query_params.get("search", "")[:200]
    rows = rows.filter(Q(name__icontains=search) | Q(description__icontains=search))
    order = request.query_params.get("sort", "name")
    if order.lstrip("-") not in {"name", "description", "contact_count"}:
        raise ValidationError("Choose a valid sort column.")
    try:
        page = max(0, int(request.query_params.get("page", 0)))
    except ValueError:
        raise ValidationError("Choose a valid page.")
    total, size = rows.count(), 20
    if order.lstrip("-") == "contact_count":
        rows = rows.annotate(contact_count=Count("contacts"))
    page = min(page, max(0, (total - 1) // size))
    rows = rows.order_by(order, "id")[page * size:(page + 1) * size]
    rows = list(rows)
    from .models import Contact
    counts = dict(Contact.objects.filter(group__in=rows).values('group_id').annotate(n=Count('id')).values_list('group_id', 'n'))
    return Response({"items": [{"id": str(g.pk), "name": g.name, "description": g.description, "columns": g.columns, "contactCount": counts.get(g.pk, 0), "contacts": [], **provenance(g)} for g in rows], "page": page, "total": total, "size": size})
