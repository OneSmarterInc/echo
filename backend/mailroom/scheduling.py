from datetime import datetime, timezone as dt_timezone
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
