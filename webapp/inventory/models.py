import uuid
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.utils import timezone
from django.core.serializers.json import DjangoJSONEncoder

env_name = RegexValidator(r"^[A-Za-z_][A-Za-z0-9_]*$", "Use an environment variable name.")


def manager_origin(value):
    try:
        parsed = urlsplit(value if "://" in value else "https://" + value)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
                or parsed.path not in ("", "/") or parsed.query or parsed.fragment
                or any(c.isspace() for c in value)):
            raise ValueError()
        host = parsed.hostname.lower()
        if ":" in host:
            host = "[" + host + "]"
        return "https://" + host + (":" + str(parsed.port) if parsed.port and parsed.port != 443 else "")
    except ValueError as exc:
        raise ValidationError("Enter an HTTPS manager hostname or origin URL.") from exc


class Environment(models.Model):
    slug = models.SlugField(unique=True, max_length=64)
    name = models.CharField(max_length=150)
    manager = models.CharField(max_length=255, unique=True)
    username = models.CharField(max_length=150, default="admin", blank=True)
    username_env = models.CharField(max_length=150, blank=True, validators=[env_name])
    password_env = models.CharField(max_length=150, blank=True, validators=[env_name])
    password_ciphertext = models.TextField(blank=True, editable=False)
    ca_bundle = models.CharField(max_length=500, blank=True)  # Legacy worker path.
    ca_certificate = models.TextField(blank=True, editable=False)
    ca_filename = models.CharField(max_length=255, blank=True, editable=False)
    insecure = models.BooleanField(default=False)
    workers = models.PositiveSmallIntegerField(default=4, validators=[MinValueValidator(1), MaxValueValidator(16)])
    max_concurrent_requests = models.PositiveSmallIntegerField(default=8, validators=[MinValueValidator(1), MaxValueValidator(32)])
    timeout = models.PositiveIntegerField(default=30, validators=[MinValueValidator(1), MaxValueValidator(300)])
    retries = models.PositiveSmallIntegerField(default=2, validators=[MaxValueValidator(5)])
    enabled = models.BooleanField(default=True)
    sync_interval_minutes = models.PositiveIntegerField(default=60, choices=[
        (0, "Manual only"), (15, "Every 15 minutes"), (30, "Every 30 minutes"),
        (60, "Every hour"), (120, "Every 2 hours"), (180, "Every 3 hours"),
        (240, "Every 4 hours"), (360, "Every 6 hours"), (480, "Every 8 hours"), (720, "Every 12 hours"),
        (1440, "Daily"), (10080, "Weekly")])
    next_sync_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ["name"]

    def clean(self):
        self.manager = manager_origin(self.manager)
        if not self.username_env and not self.username.strip():
            raise ValidationError("Provide a username or username environment variable.")

    def __str__(self):
        return self.name

    def collection_config(self):
        return {key: getattr(self, key) for key in (
            "manager", "username", "password_ciphertext", "ca_bundle", "ca_certificate", "insecure",
            "workers", "timeout", "retries", "max_concurrent_requests")}


class AuditJob(models.Model):
    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Completed"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Stopped"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    environment = models.ForeignKey(Environment, on_delete=models.PROTECT, related_name="jobs")
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.QUEUED)
    testing = models.BooleanField(default=False)
    scheduled = models.BooleanField(default=False)
    config = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True)
    finished_at = models.DateTimeField(null=True, db_index=True)
    error = models.TextField(blank=True)
    diagnostics = models.JSONField(default=dict, blank=True)
    debug_until = models.DateTimeField(null=True, blank=True)
    progress_completed = models.PositiveSmallIntegerField(default=0, validators=[MaxValueValidator(7)])
    progress_stage = models.CharField(max_length=150, default="Waiting for a collection worker")
    # Automatic retry after a transient failure starts no earlier than this time.
    not_before = models.DateTimeField(null=True, blank=True)
    retry_of = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="retries")
    # Collection lane that claimed the job; used to fail it if that lane's worker died.
    worker_slot = models.CharField(max_length=24, blank=True, default="")

    def get_status_display(self):
        # Collection labels also reach polling responses and bulk exports.
        if self.status == self.Status.RUNNING:
            return "Collecting"
        return dict(self.Status.choices).get(self.status, self.status)

    @property
    def progress(self):
        completed = 7 if self.status == "succeeded" else min(self.progress_completed, 6)
        stage = (("Completed with coverage warnings" if self.progress_stage == "Completed with coverage warnings" else "Completed") if self.status == "succeeded" else
                 "Stopped · " + self.progress_stage if self.status == "failed" else self.progress_stage)
        if stage in ("Waiting for an audit worker", "Waiting for a collection worker"):
            stage = "Waiting to start"
        return {"completed": completed, "total": 7, "percent": completed * 100 // 7, "stage": stage}

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["environment", "-created_at"], name="job_environment_recent")]
        constraints = [models.UniqueConstraint(fields=["environment"],
            condition=models.Q(status__in=["queued", "running"]), name="one_active_audit_per_environment")]


class CollectionStopRequest(models.Model):
    # No database FK: a stop request must not wait on the collector's long
    # snapshot transaction/row lock. ORM deletion still cascades with the job.
    job = models.OneToOneField(AuditJob, primary_key=True, on_delete=models.CASCADE,
                              db_constraint=False, related_name="stop_request")
    requested_at = models.DateTimeField(auto_now_add=True)
    actor_id_text = models.CharField(max_length=100, blank=True)


class Snapshot(models.Model):
    browsing_status = models.CharField(max_length=16, default='ready')
    browsing_refreshed_at = models.DateTimeField(null=True)

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    environment = models.ForeignKey(Environment, on_delete=models.PROTECT, related_name="snapshots")
    job = models.OneToOneField(AuditJob, null=True, blank=True, on_delete=models.PROTECT, related_name="snapshot")
    created_at = models.DateTimeField(auto_now_add=True)
    generated_at = models.DateTimeField()
    testing = models.BooleanField(default=False)
    needs_review = models.BooleanField(default=False)
    imported = models.BooleanField(default=False)
    summary = models.JSONField(default=dict)
    report = models.JSONField()
    # Retained for existing installations; never read or populated by the report viewer.
    html = models.TextField(blank=True, default="", editable=False)

    class Meta:
        ordering = ["-generated_at", "-created_at"]
        indexes = [models.Index(fields=["environment", "-generated_at", "-created_at"], name="snapshot_env_latest")]


class UserPreferences(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    page_size = models.PositiveSmallIntegerField(default=20, choices=[(n, str(n)) for n in (10, 20, 50, 100)])
    report_page_size = models.PositiveSmallIntegerField(default=25, choices=[(n, str(n)) for n in (25, 50, 100)])
    density = models.CharField(max_length=15, default='comfortable', choices=[('comfortable', 'Comfortable'), ('compact', 'Compact')])
    history_days = models.PositiveSmallIntegerField(default=30, choices=[(n, f'{n} days') for n in (7, 30, 90)])
    refresh_seconds = models.PositiveSmallIntegerField(default=5, choices=[(n, f'{n} seconds') for n in (5, 10, 30, 60)])
    timezone = models.CharField(max_length=64, default='UTC')
    date_format = models.CharField(max_length=12, default='readable', choices=[('readable', '23 Sep 2026'), ('iso', '2026-09-23'), ('day-first', '23/09/2026'), ('month-first', '09/23/2026')])
    theme = models.CharField(max_length=8, default='system', choices=[('system', 'Follow system'), ('light', 'Light'), ('dark', 'Dark')])
    text_size = models.CharField(max_length=8, default='normal', choices=[('normal', 'Normal'), ('large', 'Large')])
    high_contrast = models.BooleanField(default=False)
    reduced_motion = models.BooleanField(default=False)
    remember_tables = models.BooleanField(default=True)
    remember_menus = models.BooleanField(default=True)
    landing_page = models.CharField(max_length=16, default='overview', choices=[('overview', 'Overview'), ('environment', 'Preferred environment'), ('activity', 'Firewall activity')])
    preferred_environment = models.ForeignKey(Environment, null=True, blank=True, on_delete=models.SET_NULL)
    notification_override = models.BooleanField(default=False)
    notification_failed = models.BooleanField(default=True)
    notification_completed = models.BooleanField(default=False)
    notification_coverage = models.BooleanField(default=True)
    notification_reviews = models.BooleanField(default=True)
    notification_testing = models.BooleanField(default=False)
    notification_days = models.PositiveIntegerField(default=7, validators=[MinValueValidator(1), MaxValueValidator(30)])
    notifications_seen_at = models.DateTimeField(null=True, editable=False)
    interface_state = models.JSONField(default=dict, editable=False)


class RetentionPolicy(models.Model):
    browsing_days = models.PositiveIntegerField(default=0, validators=[MaxValueValidator(3650)])
    cache_days = models.PositiveIntegerField(default=30, validators=[MaxValueValidator(3650)])
    clear_legacy_html = models.BooleanField(default=False)
    database_budget_gib = models.PositiveIntegerField(default=0, validators=[MaxValueValidator(1000000)])
    storage_warning_percent = models.PositiveSmallIntegerField(default=80, validators=[MinValueValidator(1), MaxValueValidator(100)])
    storage_forecast_days = models.PositiveSmallIntegerField(default=30, validators=[MinValueValidator(1), MaxValueValidator(365)])

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    enabled = models.BooleanField(default=True)
    snapshot_days = models.PositiveIntegerField(default=180, choices=[(0, 'Keep forever'), (91, '91 days'), (180, '180 days'), (365, '1 year'), (730, '2 years')])
    testing_days = models.PositiveIntegerField(default=7, choices=[(0, 'Keep forever'), (7, '7 days'), (30, '30 days'), (91, '91 days')])
    collection_days = models.PositiveIntegerField(default=180, choices=[(0, 'Keep forever'), (91, '91 days'), (180, '180 days'), (365, '1 year'), (730, '2 years')])
    last_run = models.DateTimeField(null=True, editable=False)
    deleted_snapshots = models.PositiveIntegerField(default=0, editable=False)
    deleted_collections = models.PositiveIntegerField(default=0, editable=False)


class WorkspacePolicy(models.Model):
    execution_mode = models.CharField(max_length=16, default='requester', choices=[('requester', 'Requester only'), ('approvers', 'Either approver'), ('participants', 'Requester or either approver')])
    groups_execution = models.CharField(max_length=16, blank=True, default='', choices=[('', 'Inherit default'), ('requester', 'Requester only'), ('approvers', 'Either approver'), ('participants', 'Requester or either approver')])
    services_execution = models.CharField(max_length=16, blank=True, default='', choices=[('', 'Inherit default'), ('requester', 'Requester only'), ('approvers', 'Either approver'), ('participants', 'Requester or either approver')])
    rules_execution = models.CharField(max_length=16, blank=True, default='', choices=[('', 'Inherit default'), ('requester', 'Requester only'), ('approvers', 'Either approver'), ('participants', 'Requester or either approver')])
    policies_execution = models.CharField(max_length=16, blank=True, default='', choices=[('', 'Inherit default'), ('requester', 'Requester only'), ('approvers', 'Either approver'), ('participants', 'Requester or either approver')])

    groups_approvals = models.PositiveSmallIntegerField(default=0, choices=[(0, 'Inherit default'), (1, 'Single approval'), (2, 'Four-eyes')])
    services_approvals = models.PositiveSmallIntegerField(default=0, choices=[(0, 'Inherit default'), (1, 'Single approval'), (2, 'Four-eyes')])
    rules_approvals = models.PositiveSmallIntegerField(default=0, choices=[(0, 'Inherit default'), (1, 'Single approval'), (2, 'Four-eyes')])
    policies_approvals = models.PositiveSmallIntegerField(default=0, choices=[(0, 'Inherit default'), (1, 'Single approval'), (2, 'Four-eyes')])
    required_approvals = models.PositiveSmallIntegerField(default=2, choices=[(1, 'Single approval'), (2, 'Two-person approval (four-eyes principle)')])
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    stale_hours = models.PositiveIntegerField(default=24, validators=[MinValueValidator(1), MaxValueValidator(8760)])
    notify_failed = models.BooleanField(default=True)
    notify_completed = models.BooleanField(default=True)
    notify_coverage = models.BooleanField(default=True)


class FindingPolicy(models.Model):
    # One global row plus optional complete overrides for individual environments.
    scope = models.CharField(max_length=40, unique=True, default='global')
    environment = models.OneToOneField(Environment, null=True, blank=True, on_delete=models.CASCADE)
    zero_hits_days = models.PositiveIntegerField(default=90, validators=[MaxValueValidator(3650)])
    stale_hits_days = models.PositiveIntegerField(default=90, validators=[MaxValueValidator(3650)])
    empty_group_days = models.PositiveIntegerField(default=30, validators=[MaxValueValidator(3650)])
    unused_days = models.PositiveIntegerField(default=30, validators=[MaxValueValidator(3650)])
    unused_service_days = models.PositiveIntegerField(default=30, validators=[MaxValueValidator(3650)])
    empty_policy_days = models.PositiveIntegerField(default=30, validators=[MaxValueValidator(3650)])
    disabled_days = models.PositiveIntegerField(default=30, validators=[MaxValueValidator(3650)])
    minimum_observations = models.PositiveIntegerField(default=3, validators=[MinValueValidator(2), MaxValueValidator(10000)])
    maximum_gap_hours = models.PositiveIntegerField(default=0, validators=[MaxValueValidator(8760)])


EXECUTION_CHOICES = [('requester', 'Requester only'), ('approvers', 'Either approver'), ('participants', 'Requester or either approver')]


class ApprovalRule(models.Model):
    """Attribute-based approval requirement; the strictest matching enabled rule wins."""
    name = models.CharField(max_length=100)
    enabled = models.BooleanField(default=True)
    applies_to = models.CharField(max_length=16, choices=[('groups', 'Groups'), ('rules', 'Firewall rules'), ('policies', 'Firewall policies')])
    finding_kinds = models.JSONField(default=list, blank=True)
    membership_types = models.JSONField(default=list, blank=True)
    usage = models.CharField(max_length=16, blank=True, default='', choices=[('', 'Any'), ('unused', 'Not used by any rule'), ('used', 'Used by rules, or usage unknown')])
    vdi_match = models.CharField(max_length=16, blank=True, default='', choices=[('', 'Any'), ('any', 'Matches any VDI policy'), ('selected', 'Matches a selected VDI policy'), ('none', 'Matches no VDI policy')])
    vdi_policy_ids = models.JSONField(default=list, blank=True)
    actions = models.JSONField(default=list, blank=True)
    categories = models.JSONField(default=list, blank=True)
    applied_to = models.CharField(max_length=16, blank=True, default='', choices=[('', 'Any'), ('any', 'Applied To is ANY (whole DFW)'), ('specific', 'Applied To lists specific objects')])
    required_approvals = models.PositiveSmallIntegerField(default=2, choices=[(1, 'Single approval'), (2, 'Four-eyes')])
    execution_mode = models.CharField(max_length=16, blank=True, default='', choices=[('', 'Inherit')] + EXECUTION_CHOICES)
    batch_approval = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')

    class Meta:
        ordering = ['applies_to', 'name', 'pk']

    def __str__(self):
        return self.name


class TransientEmptinessPolicy(models.Model):
    mode = models.CharField(max_length=16, default='suppress', choices=[('suppress', 'Always suppress'), ('monitor', 'Monitor prolonged emptiness')])
    empty_days = models.PositiveIntegerField(default=14, validators=[MinValueValidator(1), MaxValueValidator(3650)])
    minimum_observations = models.PositiveIntegerField(default=3, validators=[MinValueValidator(2), MaxValueValidator(10000)])
    maximum_gap_hours = models.PositiveIntegerField(default=24, validators=[MinValueValidator(1), MaxValueValidator(8760)])
    name = models.CharField(max_length=100)
    enabled = models.BooleanField(default=True)
    environment = models.ForeignKey(Environment, null=True, blank=True, on_delete=models.CASCADE)
    tag_scope = models.CharField(max_length=128)
    reason = models.CharField(max_length=150)


class Finding(models.Model):
    required_approvals = models.PositiveSmallIntegerField(default=2, choices=[(1, 'Single approval'), (2, 'Two-person approval (four-eyes principle)')])
    workflow_state = models.CharField(max_length=24, default='unassigned', choices=[
        ('unassigned', 'Unassigned'), ('owner_review', 'Owner review'),
        ('second_review', 'Awaiting second approval'), ('ready', 'Ready for decommissioning'),
        ('decommissioned', 'Decommissioned'), ('rejected', 'Rejected')], db_index=True)
    approvals = models.JSONField(default=dict)
    change_ticket = models.CharField(max_length=255, blank=True)

    environment = models.ForeignKey(Environment, on_delete=models.CASCADE, related_name='findings')
    kind = models.CharField(max_length=40)
    path = models.TextField()
    name = models.CharField(max_length=255)
    status = models.CharField(max_length=20, default='open', choices=[('open', 'Open'), ('acknowledged', 'Acknowledged')])
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    review_date = models.DateField(null=True, blank=True)
    present = models.BooleanField(default=True)
    fingerprint = models.CharField(max_length=64)
    evidence = models.JSONField(default=dict)
    first_seen = models.DateTimeField()
    last_seen = models.DateTimeField()
    evaluated_at = models.DateTimeField()
    snapshot = models.ForeignKey(Snapshot, null=True, on_delete=models.SET_NULL)
    revision = models.PositiveIntegerField(default=0)
    qualification = models.CharField(max_length=24, default='insufficient', choices=[
        ('suppressed', 'Suppressed — expected transient emptiness'),
        ('observing', 'Observing'), ('eligible', 'Eligible for review'),
        ('insufficient', 'Insufficient evidence'), ('cleared', 'Condition cleared'), ('disabled', 'Qualification disabled')])
    observation_started = models.DateTimeField(null=True, blank=True)
    observation_count = models.PositiveIntegerField(default=0)
    observation_days = models.PositiveIntegerField(default=0)
    required_days = models.PositiveIntegerField(default=0)
    qualified_at = models.DateTimeField(null=True, blank=True)
    qualification_reason = models.CharField(max_length=255, blank=True)
    policy_fingerprint = models.CharField(max_length=64, blank=True)


    class Meta:
        constraints = [models.UniqueConstraint(fields=['environment', 'kind', 'path'], name='unique_environment_finding')]
        ordering = ['status', 'name', 'pk']
        indexes = [models.Index(fields=['environment', 'present', 'status', 'name', 'id'], name='finding_environment_list'), models.Index(fields=['environment', 'qualification', 'kind', 'observation_days'], name='finding_qualification')]

    @property
    def review_state_label(self):
        if not self.owner_id:
            if self.workflow_state == 'second_review':
                return 'Awaiting assignment · owner approval preserved'
            if self.workflow_state == 'ready':
                return 'Awaiting assignment · approvals preserved'
        return self.get_workflow_state_display()



class FindingEvent(models.Model):
    actor_label = models.CharField(max_length=255, blank=True)
    details = models.JSONField(default=dict)

    finding = models.ForeignKey(Finding, on_delete=models.CASCADE, related_name='events')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    message = models.TextField()

    class Meta:
        ordering = ['-created_at', '-pk']


class AuditEvent(models.Model):
    """Immutable through the UI; scalar identities survive object/user deletion."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    action = models.CharField(max_length=100, db_index=True)
    outcome = models.CharField(max_length=20, default='success', db_index=True)
    actor_id_text = models.CharField(max_length=80, blank=True)
    target_type = models.CharField(max_length=80, blank=True)
    target_id = models.CharField(max_length=80, blank=True, db_index=True)
    request_id = models.CharField(max_length=64, blank=True, db_index=True)
    details = models.JSONField(default=dict)

    class Meta:
        ordering = ['-created_at', '-id']


class SnapshotPresentation(models.Model):
    snapshot = models.OneToOneField(Snapshot, on_delete=models.CASCADE, primary_key=True, related_name='presentation')
    shell = models.JSONField()
    tag_evidence = models.JSONField(default=dict)


class SnapshotPanel(models.Model):
    snapshot = models.ForeignKey(Snapshot, on_delete=models.CASCADE)
    slug = models.CharField(max_length=80)
    html = models.TextField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=['snapshot', 'slug'], name='snapshot_panel_unique')]


class SnapshotSearchDocument(models.Model):
    """Exact shared search text; immutable and independent of observation evidence."""
    digest = models.CharField(max_length=64, unique=True)
    text = models.TextField()


class RetentionState(models.Model):
    environment = models.OneToOneField(Environment, on_delete=models.CASCADE)
    checked_at = models.DateTimeField(null=True)
    completed_at = models.DateTimeField(null=True)
    retry_at = models.DateTimeField(null=True)
    status = models.CharField(max_length=32, default="pending")


class SnapshotRecord(models.Model):
    search_document = models.ForeignKey(SnapshotSearchDocument, null=True, on_delete=models.PROTECT)
    relationships_ready = models.BooleanField(default=False)
    snapshot = models.ForeignKey(Snapshot, on_delete=models.CASCADE)
    ordinal = models.PositiveIntegerField()
    view = models.CharField(max_length=20)
    name = models.TextField()
    sort_name = models.TextField()
    compact = models.JSONField()
    data = models.JSONField()
    columns = models.JSONField()
    sort_values = models.JSONField()
    search_basic = models.TextField()
    search_evidence = models.TextField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=['snapshot', 'ordinal'], name='snapshot_record_unique')]
        indexes = [models.Index(fields=['snapshot', 'sort_name'], name='snapshot_record_name'),
                   models.Index(fields=['snapshot', 'ordinal'], condition=models.Q(data__kind='group'), name='snapshot_group_projection'),
                   models.Index(fields=['snapshot', 'ordinal'], condition=models.Q(data__configuration__rule__isnull=False), name='snapshot_rule_projection')]


class SnapshotAnalysisIndex(models.Model):
    """Disposable, versioned configuration projections shared by web workers."""
    snapshot = models.OneToOneField(Snapshot, primary_key=True, on_delete=models.CASCADE, related_name='analysis_index')
    version = models.PositiveIntegerField(default=0)
    groups = models.JSONField(null=True)
    rules = models.JSONField(null=True)
    services = models.JSONField(null=True)
    updated_at = models.DateTimeField(auto_now=True)


class SnapshotApplicationMap(models.Model):
    projection = models.ForeignKey(SnapshotAnalysisIndex, on_delete=models.CASCADE, related_name='application_maps')
    cache_key = models.CharField(max_length=64)
    version = models.PositiveIntegerField()
    source_stamp = models.DateTimeField()
    payload = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['projection','cache_key'], name='snapshot_application_map_key')]


class MembershipLookup(models.Model):
    """Current NSX observation; never modifies immutable snapshot evidence."""
    environment = models.ForeignKey(Environment, on_delete=models.CASCADE)
    namespace = models.CharField(max_length=64)
    kind = models.CharField(max_length=8)
    key = models.CharField(max_length=64)
    subject = models.JSONField(default=dict)
    status = models.CharField(max_length=20, default='not_collected')
    checked_at = models.DateTimeField(null=True)
    expires_at = models.DateTimeField(null=True)
    notes = models.JSONField(default=list)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['environment', 'namespace', 'kind', 'key'], name='membership_lookup_identity')]


class MembershipRelation(models.Model):
    environment = models.ForeignKey(Environment, on_delete=models.CASCADE)
    namespace = models.CharField(max_length=64)
    vm_key = models.CharField(max_length=64)
    group_key = models.CharField(max_length=64)
    vm = models.JSONField(default=dict)
    group = models.JSONField(default=dict)
    checked_at = models.DateTimeField()
    present = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['environment', 'namespace', 'vm_key', 'group_key'], name='membership_relation_pair')]
        indexes = [models.Index(fields=['environment', 'namespace', 'group_key'], name='membership_relation_group')]


class GroupMembershipSession(models.Model):
    """One bounded live paging traversal, separate from shared positive edges."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    lookup = models.ForeignKey(MembershipLookup, on_delete=models.CASCADE, related_name='group_sessions')
    snapshot = models.ForeignKey(Snapshot, on_delete=models.CASCADE)
    started_at = models.DateTimeField(auto_now_add=True)
    checked_at = models.DateTimeField(null=True)
    expires_at = models.DateTimeField()
    invalidated = models.BooleanField(default=False)
    cursor = models.TextField(blank=True)
    cursor_history = models.JSONField(default=list)
    loaded_count = models.PositiveIntegerField(default=0)
    reported_count = models.PositiveIntegerField(null=True)
    status = models.CharField(max_length=20, default='partial')
    notes = models.JSONField(default=list)


class GroupMembershipItem(models.Model):
    session = models.ForeignKey(GroupMembershipSession, on_delete=models.CASCADE, related_name='items')
    key = models.CharField(max_length=64)
    position = models.PositiveIntegerField()
    member = models.JSONField(default=dict)
    checked_at = models.DateTimeField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=['session', 'key'], name='group_page_member_identity'),
                       models.UniqueConstraint(fields=['session', 'position'], name='group_page_member_position')]


class SnapshotVMMembership(models.Model):
    snapshot = models.ForeignKey(Snapshot, on_delete=models.CASCADE)
    record_id = models.PositiveBigIntegerField()
    groups = models.JSONField(default=list)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['snapshot', 'record_id'], name='snapshot_vm_membership')]


class ReferenceExport(models.Model):
    """Short-lived, owner-only downloads, prepared outside the collection lane."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    snapshot = models.ForeignKey(Snapshot, on_delete=models.CASCADE)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    request_key = models.UUIDField(default=uuid.uuid4)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True)
    finished_at = models.DateTimeField(null=True)
    expires_at = models.DateTimeField()
    status = models.CharField(max_length=12, default='queued', db_index=True)
    options = models.JSONField(default=dict)
    observation = models.JSONField(default=dict)
    artifact = models.BinaryField(null=True, editable=False)
    artifact_bytes = models.PositiveIntegerField(default=0)
    content_bytes = models.PositiveIntegerField(default=0)
    checksum = models.CharField(max_length=64, blank=True)
    filename = models.CharField(max_length=180, blank=True)
    content_type = models.CharField(max_length=100, blank=True)
    error = models.CharField(max_length=1000, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['requested_by','request_key'],name='reference_export_request')]
        indexes = [models.Index(fields=['status','created_at'],name='reference_export_queue'),
                   models.Index(fields=['expires_at'],name='reference_export_expiry')]


class SnapshotIPReferenceIndex(models.Model):
    """Disposable saved-address index, built lazily without collection/API work."""
    snapshot = models.OneToOneField(Snapshot, primary_key=True, on_delete=models.CASCADE)
    version = models.PositiveIntegerField(default=0)
    metadata = models.JSONField(default=dict)


class SnapshotIPReferenceRange(models.Model):
    projection = models.ForeignKey(SnapshotIPReferenceIndex, on_delete=models.CASCADE)
    scope = models.CharField(max_length=64)
    family = models.PositiveSmallIntegerField()
    lower = models.DecimalField(max_digits=39, decimal_places=0)
    upper = models.DecimalField(max_digits=39, decimal_places=0)
    group_path = models.TextField()
    group_name = models.TextField()
    entry = models.TextField()
    via = models.JSONField(default=list)

    class Meta:
        indexes = [models.Index(fields=['projection','scope','family','lower'],name='ip_ref_range_lower'),
                   models.Index(fields=['projection','scope','family','upper'],name='ip_ref_range_upper')]


class SnapshotVMAddress(models.Model):
    projection = models.ForeignKey(SnapshotIPReferenceIndex, on_delete=models.CASCADE)
    record = models.ForeignKey(SnapshotRecord, on_delete=models.CASCADE)
    scope = models.CharField(max_length=64)
    family = models.PositiveSmallIntegerField()
    address = models.DecimalField(max_digits=39, decimal_places=0)
    ip = models.CharField(max_length=45)

    class Meta:
        indexes = [models.Index(fields=['projection','scope','family','address'],name='ip_ref_vm_address')]
        constraints = [models.UniqueConstraint(fields=['projection','record','ip'],name='ip_ref_vm_identity')]


class SnapshotNamingAssessment(models.Model):
    snapshot = models.ForeignKey(Snapshot, on_delete=models.CASCADE)
    simulation = models.BooleanField(default=False)
    signature = models.CharField(max_length=64)
    rows = models.JSONField(default=list)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['snapshot', 'simulation'], name='snapshot_naming_mode')]


class SnapshotRecordPanel(models.Model):
    record = models.ForeignKey(SnapshotRecord, on_delete=models.CASCADE, related_name='panels')
    panel = models.ForeignKey(SnapshotPanel, on_delete=models.CASCADE, related_name='members')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['panel', 'record'], name='snapshot_panel_record_unique')]


class HistoryRevision(models.Model):
    environment = models.OneToOneField(Environment, on_delete=models.CASCADE, primary_key=True)
    revision = models.PositiveBigIntegerField(default=0)


class HistoryAssessment(models.Model):
    environment = models.ForeignKey(Environment, on_delete=models.CASCADE)
    anchor = models.ForeignKey(Snapshot, null=True, on_delete=models.CASCADE)
    cache_key = models.CharField(max_length=50)
    revision = models.BigIntegerField(default=-1)
    expires_at = models.DateTimeField(null=True)
    metadata = models.JSONField(default=dict, encoder=DjangoJSONEncoder)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['environment', 'cache_key'], name='history_assessment_unique')]


class HistoryAssessmentRow(models.Model):
    assessment = models.ForeignKey(HistoryAssessment, on_delete=models.CASCADE, related_name='rows')
    name = models.TextField()
    sort_name = models.TextField()
    path = models.TextField()
    rule_id_text = models.TextField()
    status = models.CharField(max_length=20)
    data = models.JSONField(encoder=DjangoJSONEncoder)

    class Meta:
        indexes = [models.Index(fields=['assessment', 'sort_name'], name='history_row_name'),
                   models.Index(fields=['assessment', 'status'], name='history_row_status')]


class SnapshotHistoryData(models.Model):
    snapshot = models.OneToOneField(Snapshot, on_delete=models.CASCADE, primary_key=True, related_name='history_data')
    payload = models.JSONField()


class SnapshotComparison(models.Model):
    cache_accessed_at = models.DateTimeField(default=timezone.now)
    status = models.CharField(max_length=16, default='queued', db_index=True)
    error = models.CharField(max_length=255, blank=True)
    before = models.ForeignKey(Snapshot, on_delete=models.CASCADE, related_name='comparisons_before')
    after = models.ForeignKey(Snapshot, on_delete=models.CASCADE, related_name='comparisons_after')
    ready = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['before', 'after'], name='snapshot_comparison_pair')]


class SnapshotComparisonRow(models.Model):
    comparison = models.ForeignKey(SnapshotComparison, on_delete=models.CASCADE, related_name='rows')
    ordinal = models.PositiveIntegerField()
    data = models.JSONField()

    class Meta:
        ordering = ['ordinal']
        indexes = [models.Index(fields=['comparison', 'ordinal'], name='comparison_row_order')]


class SnapshotCoverage(models.Model):
    snapshot = models.OneToOneField(Snapshot, on_delete=models.CASCADE, primary_key=True, related_name='coverage_data')
    issue_count = models.PositiveIntegerField(default=0)


class SnapshotCoverageIssue(models.Model):
    coverage = models.ForeignKey(SnapshotCoverage, on_delete=models.CASCADE, related_name='issues')
    ordinal = models.PositiveIntegerField()
    area = models.CharField(max_length=40)
    name = models.TextField(blank=True, null=True)
    detail = models.TextField()

    class Meta:
        ordering = ['ordinal']
        indexes = [models.Index(fields=['coverage', 'ordinal'], name='coverage_issue_order')]


class KeycloakIdentity(models.Model):
    issuer = models.CharField(max_length=500)
    subject = models.CharField(max_length=255)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["issuer", "subject"], name="unique_keycloak_identity")]


class SharedSnapshotJSON(models.Model):
    digest = models.CharField(max_length=64, unique=True)
    data = models.JSONField()


class SnapshotVMRule(models.Model):
    payload = models.ForeignKey(SharedSnapshotJSON, null=True, on_delete=models.PROTECT)

    """Shared VM relationship definition; provenance stays on each VM edge."""
    snapshot = models.ForeignKey(Snapshot, on_delete=models.CASCADE)
    path = models.TextField()
    data = models.JSONField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=['snapshot', 'path'], name='snapshot_vm_rule_unique')]


class SnapshotFindingAssessment(models.Model):
    snapshot = models.ForeignKey(Snapshot, on_delete=models.CASCADE, related_name='finding_assessments')
    path = models.TextField()
    kind = models.CharField(max_length=40)
    assessment = models.JSONField(default=dict)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['snapshot', 'path', 'kind'], name='snapshot_finding_assessment')]


class KeycloakConfiguration(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    enabled = models.BooleanField(default=False)
    issuer = models.URLField(max_length=512, blank=True)
    client_id = models.CharField(max_length=255, blank=True)
    role_source = models.CharField(max_length=10, default='realm', choices=[('realm', 'Realm roles'), ('client', 'Client roles')])
    secret_ciphertext = models.TextField(blank=True)
    ca_certificate = models.TextField(blank=True)
    # Preserve pre-existing environment-based trust until an administrator replaces it.
    ca_bundle = models.CharField(max_length=1024, blank=True)
    viewer_role = models.CharField(max_length=255, default='nsx-analyzer-viewer')
    operator_role = models.CharField(max_length=255, default='nsx-analyzer-operator')
    admin_role = models.CharField(max_length=255, default='nsx-analyzer-admin')


class LDAPConfiguration(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    enabled = models.BooleanField(default=False)
    server_url = models.CharField(max_length=512, blank=True)
    secondary_server_url = models.CharField(max_length=512, blank=True)
    secondary_ca_certificate = models.TextField(blank=True)
    bind_dn = models.CharField(max_length=1024, blank=True)
    secret_ciphertext = models.TextField(blank=True)
    ca_certificate = models.TextField(blank=True)
    user_base = models.CharField(max_length=1024, blank=True)
    username_attribute = models.CharField(max_length=64, default='sAMAccountName')
    identity_attribute = models.CharField(max_length=64, default='objectGUID')
    viewer_group = models.CharField(max_length=1024, blank=True)
    operator_group = models.CharField(max_length=1024, blank=True)
    admin_group = models.CharField(max_length=1024, blank=True)


class LDAPIdentity(models.Model):
    directory = models.CharField(max_length=512)
    subject = models.CharField(max_length=512)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['directory', 'subject'], name='ldap_directory_subject_unique')]


class FindingRecalculation(models.Model):
    environment = models.OneToOneField(Environment, on_delete=models.CASCADE, related_name='finding_recalculation')
    token = models.UUIDField(default=uuid.uuid4)
    kinds = models.JSONField(default=list)
    status = models.CharField(max_length=16, default='queued')
    requested_at = models.DateTimeField(auto_now=True)
    started_at = models.DateTimeField(null=True)
    finished_at = models.DateTimeField(null=True)
    processed = models.PositiveIntegerField(default=0)
    total = models.PositiveIntegerField(default=0)
    eligible = models.PositiveIntegerField(default=0)
    paused = models.PositiveIntegerField(default=0)
    recalculated = models.PositiveIntegerField(default=0)
    error = models.CharField(max_length=255, blank=True)


class SnapshotFindingEvidence(models.Model):
    membership_scope = models.CharField(max_length=255, blank=True)
    snapshot = models.ForeignKey(Snapshot, on_delete=models.CASCADE, related_name='finding_evidence')
    kind = models.CharField(max_length=40)
    path = models.TextField()
    name = models.CharField(max_length=255)
    fingerprint = models.CharField(max_length=64)
    zero_counter = models.BooleanField(default=False)
    checked_at = models.CharField(max_length=64, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['snapshot', 'kind', 'path'], name='snapshot_finding_evidence_unique')]


class SnapshotFindingEvidenceIndex(models.Model):
    snapshot = models.OneToOneField(Snapshot, on_delete=models.CASCADE, primary_key=True)
    version = models.PositiveSmallIntegerField(default=1)


class SnapshotRelationship(models.Model):
    payload = models.ForeignKey(SharedSnapshotJSON, null=True, on_delete=models.PROTECT)

    record = models.ForeignKey(SnapshotRecord, on_delete=models.CASCADE, related_name='relationships')
    section = models.CharField(max_length=32)
    position = models.PositiveIntegerField()
    data = models.JSONField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=['record', 'section', 'position'], name='relationship_page_position')]


class ServiceHeartbeat(models.Model):
    name = models.CharField(max_length=32, primary_key=True)
    pod = models.CharField(max_length=255)
    seen_at = models.DateTimeField()


class InitialPasswordChange(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, primary_key=True)


class DeletionBatch(models.Model):
    execution_intent = models.JSONField(default=dict, blank=True)
    confirmed_actor_id = models.CharField(max_length=32, blank=True, default='')
    confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='confirmed_nsx_deletions')
    source_request = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL, related_name='execution_requests')
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    environment = models.ForeignKey(Environment, on_delete=models.PROTECT)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    manager = models.CharField(max_length=500)
    status = models.CharField(max_length=24, default='preview_queued')
    ticket = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    checked_at = models.DateTimeField(null=True)
    confirmed_at = models.DateTimeField(null=True)
    finished_at = models.DateTimeField(null=True)

    @property
    def status_label(self):
        return {
            'cancelled': 'Cancelled',
            'cancelling': 'Cancellation requested',
            'preview_queued': 'Waiting for preview worker',
            'checking': 'Checking live deletion preview',
            'queued': 'Waiting for deletion worker',
            'running': 'Executing confirmed deletion',
        }.get(self.status, self.status.replace('_', ' ').capitalize())

    class Meta:
        permissions = [('execute_nsx_deletion', 'Execute approved NSX object deletions')]


class DeletionItem(models.Model):
    batch = models.ForeignKey(DeletionBatch, on_delete=models.CASCADE, related_name='items')
    finding = models.ForeignKey(Finding, null=True, on_delete=models.SET_NULL)
    path = models.TextField()
    name = models.CharField(max_length=255)
    revision = models.PositiveIntegerField()
    status = models.CharField(max_length=24, default='pending')
    message = models.TextField(blank=True)
    verified_at = models.DateTimeField(null=True)
    verification = models.JSONField(default=dict)
    before = models.JSONField(default=dict)
    approved_evidence = models.JSONField(default=dict)
    approvals = models.JSONField(default=dict)
    cleanup_plan = models.JSONField(default=list)
    cleanup_approvals = models.JSONField(default=list)
    cleanup_results = models.JSONField(default=list)
    request_sent_at = models.DateTimeField(null=True)
    finished_at = models.DateTimeField(null=True)
    http_status = models.PositiveSmallIntegerField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['batch', 'path'], name='unique_deletion_target')]


class StorageMeasurement(models.Model):
    day = models.DateField(unique=True)
    database_bytes = models.PositiveBigIntegerField()
    environments = models.JSONField(default=list)


class FindingLiveCheck(models.Model):
    """Latest bounded read-only evidence check; never an execution authorization."""
    finding = models.OneToOneField(Finding, on_delete=models.CASCADE, related_name='live_check')
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    status = models.CharField(max_length=20, default='queued')
    requested_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True)
    snapshot_id_text = models.CharField(max_length=40, blank=True)
    revision = models.PositiveIntegerField(default=0)
    progress = models.PositiveIntegerField(default=0)
    message = models.CharField(max_length=500, blank=True)
    result = models.JSONField(default=dict)


class NamingPolicy(models.Model):
    name = models.CharField(max_length=120)
    environment = models.ForeignKey(Environment, null=True, blank=True, on_delete=models.CASCADE)
    draft = models.JSONField(default=dict)
    configuration = models.JSONField(default=dict)
    enabled = models.BooleanField(default=False)
    removed_at = models.DateTimeField(null=True, blank=True)
    revision = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name', 'pk']


class NamingPolicyVersion(models.Model):
    policy = models.ForeignKey(NamingPolicy, on_delete=models.CASCADE, related_name='versions')
    revision = models.PositiveIntegerField()
    action = models.CharField(max_length=24)
    configuration = models.JSONField(default=dict)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-revision']
        constraints = [models.UniqueConstraint(fields=['policy', 'revision'], name='naming_version_unique')]


class NamingScopeBinding(models.Model):
    draft_scopes = models.JSONField(default=dict)
    policy = models.ForeignKey(NamingPolicy, on_delete=models.CASCADE, related_name='bindings')
    environment = models.ForeignKey(Environment, on_delete=models.CASCADE)
    scopes = models.JSONField(default=dict)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['policy', 'environment'], name='naming_binding_unique')]


class NamingProposal(models.Model):
    workflow = models.JSONField(default=dict, blank=True)
    expires_at = models.DateField(null=True, blank=True)
    environment = models.ForeignKey(Environment, on_delete=models.CASCADE)
    group_path = models.CharField(max_length=512)
    object_type = models.CharField(max_length=12, default="group")
    exception_policy_stamp = models.CharField(max_length=64, blank=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    tags = models.JSONField(default=dict)
    baseline = models.CharField(max_length=64)
    state = models.CharField(max_length=20, default='draft')
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='naming_assignments')
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+')
    note = models.CharField(max_length=500, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['environment', 'object_type', 'group_path'], name='naming_proposal_unique')]


class SegmentationSettings(models.Model):
    environment = models.OneToOneField(Environment, on_delete=models.CASCADE)
    grouping_scope = models.CharField(max_length=255, blank=True)


class SegmentationBoundary(models.Model):
    environment = models.ForeignKey(Environment, on_delete=models.CASCADE)
    name = models.CharField(max_length=200)
    source = models.TextField()
    destination = models.TextField()
    enabled = models.BooleanField(default=True)


class SegmentationReview(models.Model):
    environment = models.ForeignKey(Environment, on_delete=models.CASCADE)
    rule_path = models.TextField()
    fingerprint = models.CharField(max_length=64)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    state = models.CharField(max_length=16, default='open', choices=[('open','Open'),('reviewed','Reviewed'),('exception','Accepted exception')])
    note = models.TextField(blank=True)
    expires_at = models.DateField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['environment','rule_path'], name='segmentation_review_unique')]


class SegmentationSavedView(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    environment = models.ForeignKey(Environment, on_delete=models.CASCADE)
    name = models.CharField(max_length=100)
    filters = models.JSONField(default=dict)


class FirewallRuleProposal(models.Model):
    """Local planning artifact. Never accepted by any NSX execution workflow."""
    environment = models.ForeignKey(Environment, on_delete=models.CASCADE)
    snapshot = models.ForeignKey(Snapshot, null=True, on_delete=models.SET_NULL)
    creator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='firewall_proposals')
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='assigned_firewall_proposals')
    name = models.CharField(max_length=200)
    configuration = models.JSONField(default=dict)
    justification = models.TextField()
    state = models.CharField(max_length=12, default='draft', choices=[('draft','Draft'),('discarded','Discarded')])
    revision = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
