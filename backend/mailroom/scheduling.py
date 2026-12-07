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
    """Jump between local dates/blocks; scan minutes only on offset transitions.

    A transition-day fallback preserves real UTC order through folds and gaps
    without paying minute-by-minute cost for ordinary nights and weekends.
    """
    if in_window(config, instant):
        return instant
    zone, blocks = ZoneInfo(config['timezone']), time_blocks(config)
    first = instant.astimezone(zone).date()
    earliest = instant.replace(second=0, microsecond=0) + timedelta(minutes=1)
    horizon = earliest + timedelta(days=15)
    for day_offset in range(16):
        date = first + timedelta(days=day_offset)
        daily = [block for block in blocks if block['day'] == date.weekday()]
        if not daily:
            continue
        midnight = datetime.combine(date, datetime.min.time(), tzinfo=zone)
        tomorrow = midnight + timedelta(days=1)
        if midnight.utcoffset() != tomorrow.utcoffset():
            # At most one local day, only for a date with a configured block.
            cursor = max(earliest, midnight.astimezone(dt_timezone.utc))
            end = min(horizon, tomorrow.astimezone(dt_timezone.utc))
            while cursor < end:
                if in_window(config, cursor):
                    return cursor
                cursor += timedelta(minutes=1)
            continue
        for block in sorted(daily, key=lambda item: item['start']):
            start = datetime.combine(date, datetime.strptime(block['start'], '%H:%M').time(), tzinfo=zone).astimezone(dt_timezone.utc)
            end = datetime.combine(date, datetime.strptime(block['end'], '%H:%M').time(), tzinfo=zone).astimezone(dt_timezone.utc)
            candidate = max(start, earliest)
            if candidate < end and candidate <= horizon and in_window(config, candidate):
                return candidate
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



def automatic_step_pause(config, daily, instant):
    """Spread each step's allowance over today's configured sending windows."""
    import math
    local = instant.astimezone(ZoneInfo(config.get('timezone', 'UTC')))
    blocks = time_blocks(config)
    daily_blocks = [b for b in blocks if b['day'] == local.weekday()]
    if not daily_blocks:
        daily_blocks = [b for b in blocks if b['day'] == blocks[0]['day']]
    def minutes(value):
        hour, minute = map(int, value.split(':'))
        return hour * 60 + minute
    seconds = sum((minutes(b['end']) - minutes(b['start'])) * 60 for b in daily_blocks)
    return max(30, math.ceil(seconds / max(1, daily)))

def mailbox_available(sender, now, campaign=None, step=None, *, spacing_only=False):
    """Call under the sender lock when reserving; read-only for queue previews."""
    from .models import SendReservation
    available, reason = now, ''
    if sender.next_send_at and sender.next_send_at > available:
        available, reason = sender.next_send_at, 'Spacing between emails'
    recent = SendReservation.objects.filter(sender=sender, reserved_at__gt=now-timedelta(hours=24))
    latest = recent.order_by('-reserved_at').values_list('reserved_at', flat=True).first()
    if latest and latest + timedelta(seconds=30 if campaign is not None and campaign.config.get('autoSpacing') else sender.min_interval) > available:
        available, reason = latest + timedelta(seconds=30 if campaign is not None and campaign.config.get('autoSpacing') else sender.min_interval), 'Spacing between emails'
    if spacing_only:
        return available, reason
    daily, hourly = sender.limit, sender.hourly_limit
    if campaign is not None:
        from django.db.models import Q
        # Old reservations have no reliable scope. Conservatively retain their
        # pressure until they age out (24h), rather than silently resetting usage.
        recent = recent.filter(Q(campaign=campaign, step=step) | Q(campaign__isnull=True))
        daily = campaign.config.get('stepDailyLimit') or daily
        hourly = campaign.config.get('stepHourlyLimit') or hourly
        if campaign.config.get('autoSpacing'):
            import math
            pause = automatic_step_pause(campaign.config, daily, now)
            hourly = min(1000, max(1, math.ceil(3600 / pause)))
            previous = recent.order_by('-reserved_at').values_list('reserved_at', flat=True).first()
            if previous and previous + timedelta(seconds=pause) > available:
                available, reason = previous + timedelta(seconds=pause), 'Automatic spacing for this email step'
    prefix = 'Campaign step: ' if campaign is not None else ''
    for duration, cap, label in [(timedelta(hours=24), daily, prefix + 'Rolling 24-hour limit'),
                                  (timedelta(hours=1), hourly, prefix + 'Hourly limit')]:
        window = recent.filter(reserved_at__gt=now-duration).order_by('-reserved_at')
        # The cap-th newest must expire before one more reservation is possible.
        boundary = window.values_list('reserved_at', flat=True)[cap-1:cap].first()
        if boundary and boundary + duration > available:
            available, reason = boundary + duration, label
    return available, reason


def queue_timing(job, cache):
    if job.status not in ['queued', 'prepared']:
        return {}
    sender, campaign = job.enrollment.sender, job.enrollment.campaign
    if sender.status != 'Ready':
        return {'nextEligibleAt': None, 'delayReason': 'Sender is not ready'}
    if not job.is_reply and campaign.status not in ['Running', 'Scheduled']:
        return {'nextEligibleAt': None, 'delayReason': 'Campaign is ' + campaign.status.lower()}
    scope = (sender.pk, campaign.pk, job.step)
    if not job.is_reply and scope not in cache:
        cache[scope] = mailbox_available(sender, timezone.now(), campaign, job.step)
    available, reason = (timezone.now(), "") if job.is_reply else cache[scope]
    if job.due_at > available:
        available, reason = job.due_at, 'Scheduled message or follow-up delay'
    if not job.is_reply:
        key = ('window', campaign.pk, available)
        if key not in cache:
            cache[key] = next_window(campaign.config, available)
        window = cache[key]
        if window > available:
            available, reason = window, 'Outside selected sending hours'
    return {'nextEligibleAt': available.isoformat(), 'delayReason': reason or 'Ready; waiting for worker'}
