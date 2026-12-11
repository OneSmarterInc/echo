"""Opaque content preconditions for editable snapshot records.

Tokens cover editable content rather than polling counters. They are derived
from the exact serialized records, so a read cannot tag stale content with a
newer database revision. Existing clients may omit ifMatch during rollout.
"""
import json
from django.utils.crypto import salted_hmac
from rest_framework.exceptions import APIException, ValidationError


class EditConflict(APIException):
    status_code = 409
    default_detail = 'This record changed in another session. Your edits are retained. Reload before editing again.'
    default_code = 'edit_conflict'


EXCLUDED = {
    'groups': {'contacts', 'contactCount'},
    'senders': {'sent', 'lastSync', 'error'},
    'campaigns': {'estimatedDelivered', 'hourly', 'audience', 'accepted', 'confirmed', 'bounced',
                  'imageLoads', 'readReceipts', 'deliveryReported', 'bounceReported', 'replies', 'created', 'failed', 'audienceCount', 'preparationStatus'},
    'conversations': {'messages', 'messageCount', 'category', 'subject', 'contact', 'senderId', 'campaignId'},
}
# Display-only provenance is not editable content. Page projections include it,
# while internal selected-record snapshots may omit it.
PROVENANCE = {'ownerId', 'ownerName', 'createdVia', 'apiKeyId', 'apiKeyName'}
FIELDS = ('senders', 'groups', 'templates', 'campaigns', 'accounts',
          'suppression', 'conversations')


def token(value: object) -> str:
    serialized = json.dumps(value, sort_keys=True, separators=(',', ':'))
    return salted_hmac('echo.edit-content.v1', serialized, algorithm='sha256').hexdigest()


def revisions(state: dict, secrets: dict) -> dict[str, str]:
    result = {'draft': token(state['draft'])}
    for field in FIELDS:
        for row in state[field]:
            key = f"{field}:{row.get('id', row.get('email'))}"
            content = {k: v for k, v in row.items() if k not in EXCLUDED.get(field, set()) | PROVENANCE}
            if 'senderIds' in content:
                content['senderIds'] = sorted(content['senderIds'])
            if 'contacts' in content:
                content['contacts'] = sorted(content['contacts'], key=lambda c: c['email'])
            # Password changes conflict too, without exposing hashes/ciphertext.
            result[key] = token([content, secrets.get(key)])
    return result


def check_preconditions(patch: dict, expected: object, current: dict) -> None:
    if not isinstance(expected, dict):
        raise ValidationError('ifMatch must be an object.')
    keys = []
    for field, rows in patch.items():
        if field == 'draft':
            keys.append('draft')
        else:
            keys.extend(f"{field}:{row.get('id', row.get('email'))}" for row in rows)
    for key in keys:
        if key not in expected:
            raise ValidationError('A precondition is required for each changed record.')
        if expected[key] != current.get(key):
            raise EditConflict()
