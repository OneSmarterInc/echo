"""Write contracts: strict JSON types, bounded nested values and field errors."""

import uuid
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.utils import timezone
from rest_framework import serializers


class Text(serializers.CharField):
    def to_internal_value(self, data):
        if not isinstance(data, str):
            self.fail('invalid')
        return super().to_internal_value(data)


class Integer(serializers.IntegerField):
    def to_internal_value(self, data):
        if type(data) is not int:
            self.fail('invalid')
        return super().to_internal_value(data)


class Boolean(serializers.BooleanField):
    def to_internal_value(self, data):
        if type(data) is not bool:
            self.fail('invalid', input=data)
        return data


class Identifier(Text):
    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        try:
            return str(uuid.UUID(value))
        except ValueError:
            raise serializers.ValidationError('Enter a valid UUID.')


class Email(Text):
    def __init__(self, **kwargs):
        super().__init__(max_length=254, **kwargs)

    def to_internal_value(self, data):
        value = super().to_internal_value(data).strip().lower()
        return serializers.EmailField().run_validation(value)


class Zone(Text):
    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError):
            raise serializers.ValidationError('Choose a valid time zone.')
        return value


class Clock(Text):
    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        try:
            datetime.strptime(value, '%H:%M')
        except ValueError:
            raise serializers.ValidationError('Use HH:MM.')
        if len(value) != 5:
            raise serializers.ValidationError('Use HH:MM.')
        return value


class Start(Text):
    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        if value:
            try:
                datetime.fromisoformat(value)
            except ValueError:
                raise serializers.ValidationError('Use an ISO date and time.')
        return value


def ids(**kwargs):
    return serializers.ListField(child=Identifier(), max_length=1000, **kwargs)


class DesignSerializer(serializers.Serializer):
    format = serializers.ChoiceField(choices=['text', 'html'], required=False)
    html = Text(max_length=200000, allow_blank=True, trim_whitespace=False, required=False)
    css = Text(max_length=50000, allow_blank=True, trim_whitespace=False, required=False)
    accent = Text(max_length=80, allow_blank=True, required=False)
    background = Text(max_length=80, allow_blank=True, required=False)
    radius = Integer(min_value=0, max_value=24, required=False)
    templateId = Identifier(required=False)


class StepSerializer(DesignSerializer):
    disabled = Boolean(required=False)
    subject = Text(max_length=998, allow_blank=True, trim_whitespace=False)
    body = Text(max_length=100000, allow_blank=True, trim_whitespace=False)
    delay = Integer(min_value=0, max_value=90, default=0)
    sendCount = Integer(min_value=1, max_value=10, default=1)
    repeatDelay = Integer(min_value=1, max_value=90, default=1)

    def validate_subject(self, value):
        if '\r' in value or '\n' in value:
            raise serializers.ValidationError('Subject must be a single line.')
        return value


def validate_sending_options(attrs):
    if attrs.get('autoSpacing') and not attrs.get('stepDailyLimit'):
        raise serializers.ValidationError(
            {'stepDailyLimit': 'Enter a daily allowance for automatic spacing.'}
        )
    if attrs.get('steps') and attrs['steps'][0].get('disabled'):
        raise serializers.ValidationError('The first email cannot be removed.')
    blocks = attrs.get('timeBlocks', [])
    if len(blocks) > 28:
        raise serializers.ValidationError({'timeBlocks': 'Use at most 28 windows.'})
    for index, block in enumerate(blocks):
        if block['start'] >= block['end']:
            raise serializers.ValidationError(
                {'timeBlocks': 'Each window must end after it starts.'}
            )
        if any(
            other['day'] == block['day']
            and other['start'] < block['end']
            and block['start'] < other['end']
            for other in blocks[:index]
        ):
            raise serializers.ValidationError(
                {'timeBlocks': 'Time windows on the same day cannot overlap.'}
            )
    days = attrs.get('sendingDays')
    if days is not None and len(set(days)) != len(days):
        raise serializers.ValidationError({'sendingDays': 'Choose each day only once.'})
    if attrs.get('randomizeInterval') and not attrs.get('autoSpacing'):
        if 'intervalMax' not in attrs or attrs['intervalMax'] < attrs.get('interval', 90):
            raise serializers.ValidationError(
                {'intervalMax': 'Maximum pause must be at least the minimum pause.'}
            )
    return attrs


class TimeBlockSerializer(serializers.Serializer):
    day = Integer(min_value=0, max_value=6)
    start = Clock()
    end = Clock()


class SendingOptionsSerializer(serializers.Serializer):
    fromNames = serializers.DictField(
        child=serializers.CharField(max_length=200, allow_blank=True), required=False
    )
    fromEmails = serializers.DictField(
        child=serializers.EmailField(allow_blank=True), required=False
    )
    autoSpacing = Boolean(required=False)
    stepDailyLimit = Integer(min_value=1, max_value=10000, required=False, allow_null=True)
    stepHourlyLimit = Integer(min_value=1, max_value=1000, required=False, allow_null=True)
    timeBlocks = TimeBlockSerializer(many=True, required=False, allow_empty=True)
    imageTracking = Boolean(required=False)
    requestReadReceipt = Boolean(required=False)
    sendingDays = serializers.ListField(
        child=Integer(min_value=0, max_value=6), min_length=1, max_length=7, required=False
    )
    randomizeInterval = Boolean(required=False)
    intervalMax = Integer(min_value=30, max_value=86400, required=False)


class ConfigSerializer(SendingOptionsSerializer):
    groupIds = ids(required=False)
    steps = serializers.ListField(child=StepSerializer(), min_length=1, max_length=20)
    timezone = Zone(max_length=100)
    windowStart = Clock()
    windowEnd = Clock()
    interval = Integer(min_value=30, max_value=86400)
    weekdays = Boolean(default=True)
    excludeRecent = Boolean(default=False)
    start = Start(allow_blank=True, default='')

    def validate(self, attrs):
        attrs['excludeRecent'] = False  # Legacy clients cannot re-enable the removed cooldown.
        validate_sending_options(attrs)
        if attrs.get('imageTracking'):
            from .tracking import validate_tracking_origin

            validate_tracking_origin()
        if attrs['windowStart'] >= attrs['windowEnd']:
            raise serializers.ValidationError({'windowEnd': 'Must be after the start time.'})
        errors = {}
        for index, step in enumerate(attrs['steps']):
            invalid = {
                key: ['This field may not be blank.']
                for key in ['subject', 'html' if step.get('format') == 'html' else 'body']
                if not step.get(key, '').strip()
            }
            if invalid:
                errors[index] = invalid
        if errors:
            raise serializers.ValidationError({'steps': errors})
        return attrs


class ContactSerializer(serializers.Serializer):
    attributes = serializers.DictField(
        child=Text(max_length=2000, allow_blank=True), required=False
    )

    def validate_attributes(self, value):
        import re
        from .personalization import clean_contact_text

        if len(value) > 100 or any(not re.fullmatch(r'[a-z][a-z0-9_]{0,63}', key) for key in value):
            raise serializers.ValidationError(
                'Use at most 100 named columns, with lowercase letters, numbers and underscores.'
            )
        return {key: clean_contact_text(item) for key, item in value.items()}

    id = Identifier(required=False)
    email = Email()
    name = Text(max_length=200, allow_blank=True, required=False)
    company = Text(max_length=200, allow_blank=True, required=False)

    def validate_name(self, value):
        from .personalization import clean_contact_text

        return clean_contact_text(value)

    def validate_company(self, value):
        from .personalization import clean_contact_text

        return clean_contact_text(value)


class GroupSerializer(serializers.Serializer):
    columns = serializers.ListField(
        child=serializers.RegexField(r'^[a-z][a-z0-9_]{0,63}$'), max_length=100, required=False
    )

    id = Identifier()
    name = Text(max_length=150)
    description = Text(max_length=300, allow_blank=True, required=False)
    contacts = serializers.ListField(child=ContactSerializer(), max_length=50000, default=list)


class TemplateSerializer(DesignSerializer):
    id = Identifier()
    name = Text(max_length=150)
    subject = Text(max_length=998)
    body = Text(max_length=100000, trim_whitespace=False)

    def validate_subject(self, value):
        return StepSerializer().validate_subject(value)

    def validate_body(self, value):
        if not value.strip():
            raise serializers.ValidationError('This field may not be blank.')
        return value


class SenderSerializer(serializers.Serializer):
    fromEmail = Email(allow_blank=True, required=False)
    fromName = Text(max_length=200, allow_blank=True, required=False)
    replyTo = Email(allow_blank=True, required=False)

    # Keep partial records compatible; creation requirements are checked by the service.
    id = Identifier()
    name = Text(max_length=150, required=False)
    email = Email(required=False)
    provider = Text(max_length=80, required=False)
    host = Text(max_length=253, required=False)
    imap = Text(max_length=253, required=False)
    port = Integer(min_value=1, max_value=65535, required=False)
    limit = Integer(min_value=1, max_value=10000, required=False)
    hourlyLimit = Integer(min_value=1, max_value=10000, required=False)
    minInterval = Integer(min_value=30, max_value=86400, required=False)
    status = serializers.ChoiceField(choices=['Ready', 'Paused', 'Not connected'], required=False)
    password = Text(max_length=4096, trim_whitespace=False, required=False, allow_blank=True)
    signatureHtml = Text(max_length=50000, trim_whitespace=False, allow_blank=True, required=False)
    signatureCss = Text(max_length=20000, trim_whitespace=False, allow_blank=True, required=False)

    def validate_port(self, value):
        if value not in [465, 587]:
            raise serializers.ValidationError('Choose TLS 465 or STARTTLS 587.')
        return value


class AccountSerializer(serializers.Serializer):
    receiveAlerts = Boolean(required=False)
    id = Text(max_length=255, required=False)
    name = Text(max_length=150, allow_blank=True, required=False)
    email = Email()
    role = serializers.ChoiceField(choices=['Super Admin', 'Admin', 'User'], required=False)
    active = Boolean(required=False)
    senderIds = ids(required=False)
    password = Text(max_length=4096, trim_whitespace=False, allow_blank=True, required=False)


class CampaignSerializer(SendingOptionsSerializer):
    id = Identifier()
    name = Text(max_length=150, allow_blank=True, required=False)
    status = serializers.ChoiceField(
        choices=['Draft', 'Running', 'Scheduled', 'Paused', 'Archived', 'Completed'], required=False
    )
    senderIds = ids(required=False)
    groupIds = ids(required=False)
    steps = serializers.ListField(
        child=StepSerializer(), min_length=1, max_length=20, required=False
    )
    timezone = Zone(max_length=100, required=False)
    windowStart = Clock(required=False)
    windowEnd = Clock(required=False)
    interval = Integer(min_value=30, max_value=86400, required=False)
    weekdays = Boolean(required=False)
    excludeRecent = Boolean(required=False)
    start = Start(allow_blank=True, required=False)

    def validate(self, attrs):
        attrs['excludeRecent'] = False  # Legacy clients cannot re-enable the removed cooldown.
        validate_sending_options(attrs)
        if (
            all(key in attrs for key in ['windowStart', 'windowEnd'])
            and attrs['windowStart'] >= attrs['windowEnd']
        ):
            raise serializers.ValidationError({'windowEnd': 'Must be after the start time.'})
        return attrs


class DraftSerializer(CampaignSerializer):
    """Allow incomplete text while always persisting a renderable draft shape."""

    editingRevision = Text(max_length=64, required=False)

    id = Identifier(default=lambda: str(uuid.uuid4()))
    name = Text(max_length=150, allow_blank=True, default='Untitled campaign')
    senderIds = ids(default=list)
    groupIds = ids(default=list)
    steps = serializers.ListField(
        child=StepSerializer(),
        min_length=1,
        max_length=20,
        default=lambda: [{'subject': '', 'body': '', 'delay': 0}],
    )
    timezone = Zone(max_length=100, default='UTC')
    windowStart = Clock(default='09:00')
    windowEnd = Clock(default='17:00')
    interval = Integer(min_value=30, max_value=86400, default=90)
    weekdays = Boolean(default=True)
    excludeRecent = Boolean(default=False)
    start = Start(allow_blank=True, default='')

    def validate(self, attrs):
        attrs = super().validate(attrs)
        attrs.update(
            status='Draft',
            audience=[],
            accepted=0,
            confirmed=0,
            bounced=0,
            replies=0,
            created=timezone.now().isoformat(),
        )
        return attrs


class ConversationSerializer(serializers.Serializer):
    id = Identifier()
    unread = Boolean(required=False)
    archived = Boolean(required=False)


class SuppressionSerializer(serializers.Serializer):
    email = Email()
    reason = Text(max_length=100, allow_blank=True, required=False)


class PatchSerializer(serializers.Serializer):
    senders = serializers.ListField(child=SenderSerializer(), max_length=1000, required=False)
    groups = serializers.ListField(child=GroupSerializer(), max_length=1000, required=False)
    templates = serializers.ListField(child=TemplateSerializer(), max_length=1000, required=False)
    campaigns = serializers.ListField(child=CampaignSerializer(), max_length=1000, required=False)
    accounts = serializers.ListField(child=AccountSerializer(), max_length=1000, required=False)
    suppression = serializers.ListField(
        child=SuppressionSerializer(), max_length=1000, required=False
    )
    conversations = serializers.ListField(
        child=ConversationSerializer(), max_length=1000, required=False
    )
    draft = DraftSerializer(allow_null=True, required=False)

    def to_internal_value(self, data):
        if isinstance(data, dict) and set(data) - set(self.fields):
            raise serializers.ValidationError(
                {'non_field_errors': ['Unsupported workspace change.']}
            )
        return super().to_internal_value(data)


class MutationSerializer(serializers.Serializer):
    requestId = Identifier(required=False)
    patch = PatchSerializer(default=dict)
    ifMatch = serializers.DictField(child=Text(max_length=64, allow_null=True), required=False)


class ReplySerializer(serializers.Serializer):
    id = Identifier()
    body = Text(max_length=100000)
