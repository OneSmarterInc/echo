"""User-controlled campaign transitions. Completion belongs to the worker."""
from rest_framework.exceptions import ValidationError

UNLAUNCHED = {'Draft', 'Running', 'Scheduled'}
TRANSITIONS = {
    'Draft': set(),
    'Running': {'Running', 'Scheduled', 'Paused', 'Archived'},
    'Scheduled': {'Running', 'Scheduled', 'Paused', 'Archived'},
    'Paused': {'Running', 'Scheduled', 'Paused', 'Archived'},
    'Completed': {'Completed', 'Archived'},
    'Archived': {'Archived'},
}


def validate_transition(previous, target, launched):
    allowed = TRANSITIONS.get(previous, set()) if launched else (UNLAUNCHED if previous == 'Draft' else set())
    if target not in allowed:
        raise ValidationError('Invalid campaign transition. Unlaunched campaigns must be drafts or explicitly launched; archived campaigns cannot resume.')
