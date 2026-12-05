from datetime import datetime, timedelta, timezone as dt_timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from django.utils import timezone
from rest_framework.exceptions import ValidationError


def scheduled_start(config):
    value = config.get('start')
    if not value:
        return None
    try:
        local = datetime.fromisoformat(value)
        zone = ZoneInfo(config.get('timezone', 'UTC'))
    except (ValueError, TypeError, ZoneInfoNotFoundError):
        raise ValidationError('Choose a valid start time and time zone.')
    if local.tzinfo is not None:
        return local.astimezone(dt_timezone.utc)
    candidates = set()
    for fold in [0, 1]:
        candidate = local.replace(tzinfo=zone, fold=fold).astimezone(dt_timezone.utc)
        if candidate.astimezone(zone).replace(tzinfo=None) == local:
            candidates.add(candidate)
    if len(candidates) != 1:
        raise ValidationError('This time is skipped or repeated by daylight saving. Choose another local time or supply an explicit UTC offset.')
    return candidates.pop()


def launch_start(config):
    return max(scheduled_start(config) or timezone.now(), timezone.now())


def time_blocks(config):
    blocks = config.get('timeBlocks')
    if blocks:
        return blocks
    days = range(5) if config.get('weekdays', True) else config.get('sendingDays', range(7))
    return [{'day': day, 'start': config['windowStart'], 'end': config['windowEnd']} for day in days]


def in_window(config, instant):
    local = instant.astimezone(ZoneInfo(config['timezone']))
    return any(b['day'] == local.weekday() and b['start'] <= local.strftime('%H:%M') < b['end']
               for b in time_blocks(config))


def next_window(config, instant):
    """Scan UTC minutes so skipped/repeated local hours follow real clock time."""
    if in_window(config, instant):
        return instant
    cursor = instant.replace(second=0, microsecond=0) + timedelta(minutes=1)
    # A weekly window can be skipped once at the spring DST transition.
    zone, blocks = ZoneInfo(config['timezone']), time_blocks(config)
    for _ in range(15 * 24 * 60):
        local = cursor.astimezone(zone)
        clock = local.strftime('%H:%M')
        if any(b['day'] == local.weekday() and b['start'] <= clock < b['end'] for b in blocks):
            return cursor
        cursor += timedelta(minutes=1)
    raise ValidationError('No available sending window in the next 15 days.')


def followup_due(config, anchor, days):
    zone = ZoneInfo(config['timezone'])
    local = anchor.astimezone(zone)
    allowed = {block['day'] for block in time_blocks(config)}
    remaining = days
    while remaining:
        local += timedelta(days=1)
        if local.weekday() in allowed:
            remaining -= 1
    # Round-trip through UTC normalizes a nonexistent spring-forward time.
    return next_window(config, local.astimezone(dt_timezone.utc))


def mailbox_available(sender, now):
    """Call under the sender lock when reserving; read-only for queue previews."""
    from .models import SendReservation
    available, reason = now, ''
    if sender.next_send_at and sender.next_send_at > available:
        available, reason = sender.next_send_at, 'Spacing between emails'
    recent = SendReservation.objects.filter(sender=sender, reserved_at__gt=now-timedelta(hours=24))
    latest = recent.order_by('-reserved_at').values_list('reserved_at', flat=True).first()
    if latest and latest + timedelta(seconds=sender.min_interval) > available:
        available, reason = latest + timedelta(seconds=sender.min_interval), 'Spacing between emails'
    for duration, cap, label in [(timedelta(hours=24), sender.limit, 'Rolling 24-hour limit'),
                                  (timedelta(hours=1), sender.hourly_limit, 'Hourly limit')]:
        window = recent.filter(reserved_at__gt=now-duration).order_by('-reserved_at')
        # The cap-th newest must expire before one more reservation is possible.
        boundary = window.values_list('reserved_at', flat=True)[cap-1:cap].first()
        if boundary and boundary + duration > available:
            available, reason = boundary + duration, label
    return available, reason


def queue_timing(job, cache):
    if job.status != 'queued':
        return {}
    sender, campaign = job.enrollment.sender, job.enrollment.campaign
    if sender.status != 'Ready':
        return {'nextEligibleAt': None, 'delayReason': 'Sender is not ready'}
    if not job.is_reply and campaign.status not in ['Running', 'Scheduled']:
        return {'nextEligibleAt': None, 'delayReason': 'Campaign is ' + campaign.status.lower()}
    if sender.pk not in cache:
        cache[sender.pk] = mailbox_available(sender, timezone.now())
    available, reason = cache[sender.pk]
    if job.due_at > available:
        available, reason = job.due_at, 'Scheduled message or follow-up delay'
    if not job.is_reply:
        window = next_window(campaign.config, available)
        if window > available:
            available, reason = window, 'Outside selected sending hours'
    return {'nextEligibleAt': available.isoformat(), 'delayReason': reason or 'Ready; waiting for worker'}
