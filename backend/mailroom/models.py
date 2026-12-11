import uuid
from django.conf import settings
from django.db import models


class APIKey(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='integration_keys')
    name = models.CharField(max_length=100)
    prefix = models.CharField(max_length=20, unique=True)
    digest = models.CharField(max_length=64)
    scopes = models.JSONField(default=list)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    created = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)


class IntegrationIdempotency(models.Model):
    key = models.ForeignKey(APIKey, on_delete=models.CASCADE)
    token = models.CharField(max_length=128)
    digest = models.CharField(max_length=64)
    response = models.JSONField(default=dict)
    status = models.PositiveSmallIntegerField(default=200)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['key', 'token'], name='unique_integration_idempotency')]


class SenderStatus(models.TextChoices):
    READY = 'Ready'
    PAUSED = 'Paused'
    NOT_CONNECTED = 'Not connected'


class CampaignStatus(models.TextChoices):
    DRAFT = 'Draft'
    RUNNING = 'Running'
    SCHEDULED = 'Scheduled'
    PAUSED = 'Paused'
    ARCHIVED = 'Archived'
    COMPLETED = 'Completed'


class OutboundStatus(models.TextChoices):
    QUEUED = 'queued'
    PREPARING = 'preparing'
    PREPARED = 'prepared'
    SENDING = 'sending'
    ACCEPTED = 'accepted'
    FAILED = 'failed'
    CANCELLED = 'cancelled'
    UNCERTAIN = 'uncertain'


class DeliveryStatus(models.TextChoices):
    UNCONFIRMED = 'unconfirmed'
    REPORTED = 'reported'
    BOUNCE_REPORTED = 'bounce_reported'
    CONFIRMED = 'confirmed'
    BOUNCED = 'bounced'


class Sender(models.Model):
    created_via = models.CharField(max_length=10, default='portal', db_index=True)
    created_by_key = models.ForeignKey(APIKey, null=True, blank=True, on_delete=models.SET_NULL, related_name='%(class)s_created')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_senders')
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField(unique=True)
    name = models.CharField(max_length=150)
    from_email = models.EmailField(blank=True, default='')
    from_name = models.CharField(max_length=200, blank=True, default='')
    reply_to = models.EmailField(blank=True, default='')
    provider = models.CharField(max_length=80, blank=True)
    host = models.CharField(max_length=253)
    port = models.PositiveIntegerField(default=465)
    imap = models.CharField(max_length=253)
    credential = models.TextField()
    limit = models.PositiveIntegerField(default=50)
    hourly_limit = models.PositiveIntegerField(default=6)
    min_interval = models.PositiveIntegerField(default=600)
    consecutive_send_failures = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=20, default='Not connected', choices=SenderStatus.choices)
    signature_html = models.TextField(blank=True)
    signature_css = models.TextField(blank=True)
    users = models.ManyToManyField(settings.AUTH_USER_MODEL, related_name='senders')
    next_send_at = models.DateTimeField(null=True, blank=True)
    last_sync = models.DateTimeField(null=True, blank=True)
    sync_uid = models.PositiveBigIntegerField(default=0)
    uid_validity = models.CharField(max_length=40, blank=True)
    error = models.CharField(max_length=200, blank=True)


    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(status__in=SenderStatus.values), name='sender_valid_status')]


class Group(models.Model):
    created_via = models.CharField(max_length=10, default='portal', db_index=True)
    created_by_key = models.ForeignKey(APIKey, null=True, blank=True, on_delete=models.SET_NULL, related_name='%(class)s_created')
    columns = models.JSONField(default=list, blank=True)
    revision = models.PositiveBigIntegerField(default=0)
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    name = models.CharField(max_length=150)
    description = models.CharField(max_length=300, blank=True)


class Contact(models.Model):
    attributes = models.JSONField(default=dict, blank=True)
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    group = models.ForeignKey(Group, related_name='contacts', on_delete=models.CASCADE)
    email = models.EmailField()
    name = models.CharField(max_length=200, blank=True)
    company = models.CharField(max_length=200, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['group', 'email'], name='unique_group_email')]
        indexes = [models.Index(fields=['email'])]


class Template(models.Model):
    created_via = models.CharField(max_length=10, default='portal', db_index=True)
    created_by_key = models.ForeignKey(APIKey, null=True, blank=True, on_delete=models.SET_NULL, related_name='%(class)s_created')
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    content = models.JSONField(default=dict)


class Campaign(models.Model):
    integration_scoped = models.BooleanField(default=False)
    created_via = models.CharField(max_length=10, default='portal', db_index=True)
    created_by_key = models.ForeignKey(APIKey, null=True, blank=True, on_delete=models.SET_NULL, related_name='%(class)s_created')
    deleted_at = models.DateTimeField(null=True, blank=True, db_index=True)
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    name = models.CharField(max_length=150)
    status = models.CharField(max_length=20, default='Draft', db_index=True, choices=CampaignStatus.choices)
    config = models.JSONField(default=dict)
    senders = models.ManyToManyField(Sender)
    created = models.DateTimeField(auto_now_add=True)


    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(status__in=CampaignStatus.values), name='campaign_valid_status')]


class Enrollment(models.Model):
    from_email = models.EmailField(blank=True, default='')
    from_name = models.CharField(max_length=200, blank=True, default='')
    attributes = models.JSONField(default=dict, blank=True)
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    campaign = models.ForeignKey(Campaign, related_name='enrollments', on_delete=models.PROTECT)
    sender = models.ForeignKey(Sender, on_delete=models.PROTECT)
    email = models.EmailField()
    name = models.CharField(max_length=200, blank=True)
    company = models.CharField(max_length=200, blank=True)
    stopped = models.BooleanField(default=False)
    token = models.UUIDField(default=uuid.uuid4, unique=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['campaign', 'email'], name='unique_campaign_email')]


class Outbound(models.Model):
    integration_scoped = models.BooleanField(default=False)
    bounce_evidence = models.JSONField(default=dict, blank=True)
    bounce_category = models.CharField(max_length=30, default="unknown", db_index=True)
    bounce_reported_at = models.DateTimeField(null=True, blank=True)
    bounce_reviewed_at = models.DateTimeField(null=True, blank=True)
    recovery_state = models.CharField(max_length=20, default='idle', db_index=True)
    recovery_started_at = models.DateTimeField(null=True, blank=True)
    recovery_message = models.CharField(max_length=600, blank=True)
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    enrollment = models.ForeignKey(Enrollment, related_name='outbound', on_delete=models.PROTECT)
    step = models.IntegerField(default=0)
    occurrence = models.PositiveSmallIntegerField(default=1)
    message_id = models.CharField(max_length=255, unique=True)
    due_at = models.DateTimeField(db_index=True)
    status = models.CharField(max_length=20, default='queued', db_index=True, choices=OutboundStatus.choices)
    subject = models.CharField(max_length=998)
    body = models.TextField()
    html = models.TextField(blank=True)
    sent_at = models.DateTimeField(null=True, db_index=True)
    image_tracking = models.BooleanField(default=False)
    first_image_load_at = models.DateTimeField(null=True, blank=True)
    read_receipt_requested = models.BooleanField(default=False)
    read_receipt_at = models.DateTimeField(null=True, blank=True)
    attempted_at = models.DateTimeField(null=True)
    attempts = models.PositiveIntegerField(default=0)
    error = models.CharField(max_length=200, blank=True)
    delivery = models.CharField(max_length=20, default='unconfirmed', choices=DeliveryStatus.choices)
    is_reply = models.BooleanField(default=False)
    in_reply_to = models.CharField(max_length=255, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['enrollment', 'step', 'occurrence'], name='unique_enrollment_step_occurrence'),
                       models.CheckConstraint(condition=models.Q(status__in=OutboundStatus.values), name='outbound_valid_status'),
                       models.CheckConstraint(condition=models.Q(delivery__in=DeliveryStatus.values), name='outbound_valid_delivery')]


class Incoming(models.Model):
    enrollment = models.ForeignKey(Enrollment, related_name='incoming', on_delete=models.PROTECT)
    message_id = models.CharField(max_length=255)
    subject = models.CharField(max_length=998, blank=True)
    body = models.TextField()
    received_at = models.DateTimeField(auto_now_add=True)
    unread = models.BooleanField(default=True)
    archived = models.BooleanField(default=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['enrollment', 'message_id'], name='unique_incoming_message')]


class Suppression(models.Model):
    email = models.EmailField(unique=True)
    reason = models.CharField(max_length=100)
    created = models.DateTimeField(auto_now_add=True)


class AccountSuppression(models.Model):
    """An account's manual block; never replaces a global safety suppression."""
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    email = models.EmailField()
    reason = models.CharField(max_length=100, default='Manual block')
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['owner', 'email'], name='unique_account_suppression')]


class Draft(models.Model):
    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    content = models.JSONField(null=True)


class Audit(models.Model):
    target_kind = models.CharField(max_length=40, blank=True)
    target_id = models.CharField(max_length=64, blank=True)
    outcome = models.CharField(max_length=20, default='success')
    details = models.JSONField(default=dict)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    action = models.CharField(max_length=200)
    created = models.DateTimeField(auto_now_add=True)


class MailboxSyncLease(models.Model):
    sender = models.OneToOneField(Sender, on_delete=models.CASCADE, primary_key=True)
    token = models.UUIDField(null=True)
    expires_at = models.DateTimeField(null=True)


class MailboxQuarantine(models.Model):
    sender = models.ForeignKey(Sender, on_delete=models.CASCADE)
    validity = models.CharField(max_length=40)
    uid = models.PositiveBigIntegerField()
    reason = models.CharField(max_length=200)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['sender', 'validity', 'uid'], name='unique_quarantined_uid')]


class OperationalHeartbeat(models.Model):
    name = models.CharField(max_length=40, primary_key=True)
    seen_at = models.DateTimeField()


class CampaignPreparation(models.Model):
    campaign = models.OneToOneField(Campaign, on_delete=models.CASCADE, primary_key=True)
    token = models.UUIDField(null=True)
    expires_at = models.DateTimeField(null=True)
    status = models.CharField(max_length=20, default='pending')
    error = models.CharField(max_length=200, blank=True)


class SendReservation(models.Model):
    """Durable campaign-step attempt budget; manual replies are excluded."""
    campaign = models.ForeignKey(Campaign, null=True, blank=True, on_delete=models.PROTECT)
    step = models.PositiveSmallIntegerField(null=True, blank=True)
    sender = models.ForeignKey(Sender, on_delete=models.CASCADE)
    reserved_at = models.DateTimeField()

    class Meta:
        indexes = [models.Index(fields=['sender', 'reserved_at']),
                   models.Index(fields=['sender', 'campaign', 'step', 'reserved_at'], name='reservation_step_time_idx')]


class AlertPreference(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='alert_preference')
    receive_alerts = models.BooleanField(default=False)


class MutationReceipt(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    request_id = models.UUIDField()
    digest = models.CharField(max_length=64)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['owner', 'request_id'], name='unique_mutation_request')]


class Authenticator(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    secret = models.TextField(blank=True)
    enabled = models.BooleanField(default=False)
    last_counter = models.BigIntegerField(default=-1)
    recovery_hashes = models.JSONField(default=list)
    version = models.PositiveIntegerField(default=1)


class CampaignTestBatch(models.Model):
    """Separate durable test ledger; never part of campaign quotas or analytics."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    sender = models.ForeignKey(Sender, on_delete=models.PROTECT)
    request_id = models.UUIDField()
    payload = models.JSONField()
    cursor = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=16, default='queued')
    error = models.CharField(max_length=200, blank=True)
    updated = models.DateTimeField(auto_now=True)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['owner', 'request_id'], name='unique_campaign_test_request')]
