from django import forms
from .models import Environment
from .credentials import encrypt_password


class EnvironmentForm(forms.ModelForm):
    max_concurrent_requests = forms.IntegerField(
        label="Maximum concurrent NSX requests", min_value=1, max_value=32, required=False,
        help_text="Default 8; range 1–32. Applies to newly queued collections for this environment. Adaptive concurrency may use fewer requests. No worker restart is needed.")

    def clean_max_concurrent_requests(self):
        value = self.cleaned_data.get("max_concurrent_requests")
        return self.instance.max_concurrent_requests if value is None else value

    ca_upload = forms.FileField(label="CA certificate file", required=False,
        widget=forms.FileInput(attrs={"accept": ".pem,.crt,.cer"}),
        help_text="Optional PEM certificate or bundle, up to 1 MB. Stored with this environment; no worker path needed.")
    remove_ca = forms.BooleanField(label="Remove saved CA certificate", required=False,
        help_text="Use the system trust store instead.")

    def clean_ca_upload(self):
        import re
        import ssl
        upload = self.cleaned_data.get("ca_upload")
        if upload is None:
            return None
        if upload.size > 1024 * 1024:
            raise forms.ValidationError("CA file must be at most 1 MB.")
        try:
            pem = upload.read().decode("ascii")
            certificates = re.findall(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", pem, re.S)
            remainder = re.sub(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", "", pem, flags=re.S)
            if not certificates or remainder.strip():
                raise ValueError()
            ssl.create_default_context(cadata=pem)
        except (UnicodeError, ValueError, ssl.SSLError):
            raise forms.ValidationError("Upload a valid PEM certificate bundle containing certificates only, without private keys.")
        return {"pem": pem, "name": upload.name[:255]}

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("ca_upload") and cleaned.get("remove_ca"):
            self.add_error("remove_ca", "Choose either a replacement file or removal, not both.")
        return cleaned

    username = forms.CharField(max_length=150, widget=forms.TextInput(attrs={"autocomplete": "username"}))
    password = forms.CharField(strip=False, required=False,
        widget=forms.PasswordInput(render_value=False, attrs={"autocomplete": "new-password"}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.original_interval = self.instance.sync_interval_minutes
        self.original_enabled = self.instance.enabled
        if self.instance.ca_certificate:
            self.fields["ca_upload"].help_text = "Saved file: {}. Leave empty to keep it, or upload a replacement (PEM, up to 1 MB).".format(self.instance.ca_filename or "CA bundle")
        elif self.instance.ca_bundle:
            self.fields["ca_upload"].help_text = "A legacy CA configuration is saved. Leave empty to keep it, or upload a PEM replacement (up to 1 MB)."
        if not (self.instance.ca_certificate or self.instance.ca_bundle):
            self.fields["remove_ca"].widget = forms.HiddenInput()
        saved = bool(self.instance.password_ciphertext)
        self.fields["password"].required = not saved
        self.fields["password"].help_text = "Leave blank to keep the saved password." if saved else "Enter the NSX Manager password."

    def save(self, commit=True):
        instance = super().save(commit=False)
        if self.cleaned_data["password"]:
            instance.password_ciphertext = encrypt_password(self.cleaned_data["password"])
        from datetime import timedelta
        from django.utils import timezone
        if (not instance.pk or instance.sync_interval_minutes != self.original_interval
                or instance.enabled != self.original_enabled or not instance.next_sync_at):
            instance.next_sync_at = (timezone.now() + timedelta(minutes=instance.sync_interval_minutes)
                                     if instance.enabled and instance.sync_interval_minutes else None)
        upload = self.cleaned_data.get("ca_upload")
        if upload:
            instance.ca_certificate = upload["pem"]
            instance.ca_filename = upload["name"]
            instance.ca_bundle = ""
        elif self.cleaned_data.get("remove_ca"):
            instance.ca_certificate = instance.ca_filename = instance.ca_bundle = ""
        instance.username_env = ""
        instance.password_env = ""
        if commit:
            instance.save()
            self.save_m2m()
        return instance

    class Meta:
        model = Environment
        fields = ["name", "slug", "manager", "username", "password",
                  "ca_upload", "remove_ca", "insecure", "timeout", "retries", "max_concurrent_requests", "enabled", "sync_interval_minutes"]
        labels = {"sync_interval_minutes": "Automatic sync", "slug": "Environment ID", "manager": "NSX Manager",
                  "insecure": "Disable TLS certificate validation"}
        help_texts = {"insecure": "Leave unchecked to verify the manager using the saved approved certificate or the system trust store.", "sync_interval_minutes": "Full inventory syncs run automatically at this interval. The first sync runs after one interval. Paused environments do not sync.", "slug": "A stable identifier, for example east-datacenter."}


class PreferencesForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from zoneinfo import available_timezones
        self.fields['timezone'] = forms.ChoiceField(choices=[(zone, zone.replace('_', ' ')) for zone in sorted(available_timezones())])
        self.fields['remember_tables'].help_text = 'Save report searches, filters, sorting and column layouts to your account.'
        self.fields['remember_menus'].help_text = 'Restore sidebar sections across visits and devices.'

    def clean(self):
        values = super().clean()
        if values.get('landing_page') in ('environment', 'activity') and not values.get('preferred_environment'):
            self.add_error('preferred_environment', 'Choose an environment for this landing page.')
        return values

    class Meta:
        from .models import UserPreferences
        model = UserPreferences
        fields = ['density', 'page_size', 'report_page_size', 'history_days', 'refresh_seconds', 'timezone', 'date_format', 'theme', 'text_size', 'high_contrast', 'reduced_motion', 'remember_tables', 'remember_menus', 'landing_page', 'preferred_environment', 'notification_override', 'notification_failed', 'notification_completed', 'notification_coverage', 'notification_testing', 'notification_reviews', 'notification_days']
        labels = {'notification_override': 'Use my notification settings', 'notification_failed': 'Failed collections', 'notification_completed': 'Successful collections', 'notification_coverage': 'New coverage issues', 'notification_reviews': 'Finding assignments and second approvals', 'notification_testing': 'Include testing collections', 'notification_days': 'Show results from the last (days)', 'density': 'Display density', 'page_size': 'History rows per page',
                  'report_page_size': 'Default report table rows', 'history_days': 'Default rule history period',
                  'refresh_seconds': 'Collection status refresh'}
        help_texts = {'notification_override': 'When off, the shared Freshness & notifications policy applies. These preferences affect only your notification bell.', 'notification_days': 'Between 1 and 30 days. This does not delete collection history.', 'notification_testing': 'Include testing results matching your selected notification types.', 'page_size': 'Applies to snapshot history, collection history and rule history.',
                      'report_page_size': 'Starting row count when opening a report. You can still change it in each table.',
                      'refresh_seconds': 'How often open pages check collection progress. This does not change the automatic sync schedule.'}


class RetentionForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ('browsing_days', 'cache_days', 'database_budget_gib', 'storage_warning_percent', 'storage_forecast_days'):
            self.fields[name].required = False

    def clean(self):
        data = super().clean()
        for name in ('browsing_days', 'cache_days', 'database_budget_gib', 'storage_warning_percent', 'storage_forecast_days'):
            if data.get(name) is None and name not in self.errors:
                data[name] = getattr(self.instance, name)
        return data

    class Meta:
        from .models import RetentionPolicy
        model = RetentionPolicy
        fields = ['enabled', 'snapshot_days', 'testing_days', 'collection_days', 'browsing_days', 'cache_days', 'clear_legacy_html', 'database_budget_gib', 'storage_warning_percent', 'storage_forecast_days']
        labels = {'enabled': 'Enable automatic cleanup', 'snapshot_days': 'Full snapshot retention',
                  'testing_days': 'Testing snapshot retention', 'collection_days': 'Collection history retention', 'browsing_days': 'Detailed browsing retention (days)', 'cache_days': 'Disposable cache retention (days)', 'clear_legacy_html': 'Remove unused legacy snapshot HTML', 'database_budget_gib': 'Application database budget (GiB)', 'storage_warning_percent': 'Storage warning threshold (%)', 'storage_forecast_days': 'Forecast warning horizon (days)'}
        help_texts = {'browsing_days': '0 keeps browsing indexes until snapshot expiry. Older detail can be rebuilt from retained source reports. Current finding snapshots are protected.', 'cache_days': '0 keeps caches. Expired comparison results rebuild on request; review and deletion history are unaffected.', 'database_budget_gib': '0 disables budget alerts. Budget only the application database; leave separate capacity for WAL, backups and maintenance.', 'clear_legacy_html': 'Removes only the unused Snapshot.html field. Source reports and current presentation HTML remain.', 'enabled': 'Enable bounded scheduled cleanup.',
                      'snapshot_days': 'At least 91 days to preserve the 90-day activity window and its baseline.',
                      'collection_days': 'At least 91 days so failed collections remain visible to historical analysis.'}


class WorkspacePolicyForm(forms.ModelForm):
    class Meta:
        from .models import WorkspacePolicy
        model = WorkspacePolicy
        fields = ['stale_hours', 'notify_failed', 'notify_completed', 'notify_coverage']
        labels = {'stale_hours': 'Stale data after (hours)', 'notify_failed': 'Notify about failed collections', 'notify_completed': 'Notify about completed collections', 'notify_coverage': 'Notify about new coverage issues'}
        help_texts = {'stale_hours': 'Measured from the latest successful full collection. Imported and testing snapshots do not refresh this clock. Paused environments are shown separately.'}


class SnapshotComparisonForm(forms.Form):
    before = forms.ModelChoiceField(queryset=None, label='Earlier snapshot')
    after = forms.ModelChoiceField(queryset=None, label='Later snapshot')

    def __init__(self, *args, environment, choices_page=1, **kwargs):
        super().__init__(*args, **kwargs)
        from uuid import UUID
        from django.core.paginator import Paginator
        self.snapshot_page = Paginator(environment.snapshots.filter(testing=False, imported=False).values_list('pk', flat=True), 100).get_page(choices_page)
        ids = list(self.snapshot_page)
        for name in ('before', 'after'):
            try:
                ids.append(UUID(str(self.data.get(name) or self.initial.get(name))))
            except (ValueError, TypeError):
                pass
        for field in self.fields.values():
            field.queryset = environment.snapshots.filter(testing=False, imported=False, pk__in=ids).only('id', 'generated_at')
            field.help_text = 'Up to 100 full snapshots from this selector page, plus your selected snapshots.'
            field.label_from_instance = lambda snapshot: snapshot.generated_at.strftime('%Y-%m-%d %H:%M:%S UTC') + ' · ' + str(snapshot.pk)[:8]

    def clean(self):
        data = super().clean()
        before, after = data.get('before'), data.get('after')
        if before and after and (before.pk == after.pk or before.generated_at >= after.generated_at):
            raise forms.ValidationError('Choose two distinct snapshots, with the earlier snapshot first.')
        return data


class ReviewerChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, user):
        from .user_labels import user_label
        return user_label(user)


class FindingReviewForm(forms.Form):
    manual_verified = forms.BooleanField(required=False, label='I independently checked dependencies outside the collected search results.')
    manual_checks = forms.CharField(required=False, max_length=5000, widget=forms.Textarea(attrs={'rows': 3}), label='Dependencies and systems checked')
    evidence_reference = forms.CharField(required=False, max_length=255, label='Ticket or evidence reference')
    action = forms.ChoiceField(choices=[('assign', 'Assign owner'), ('unassign', 'Return to unassigned'), ('approve', 'Approve review'),
        ('reject', 'Reject finding'), ('reopen', 'Reopen review'), ('complete', 'Record decommissioning')])
    owner = ReviewerChoiceField(queryset=None, required=False)
    note = forms.CharField(max_length=5000, widget=forms.Textarea(attrs={'rows': 4}), label='Reason / manual checks performed')
    change_ticket = forms.CharField(required=False, max_length=255, label='Change-ticket reference')
    revision = forms.IntegerField(widget=forms.HiddenInput)

    def __init__(self, *args, **kwargs):
        from django.contrib.auth import get_user_model
        finding, actor = kwargs.pop('finding', None), kwargs.pop('actor', None)
        super().__init__(*args, **kwargs)
        # Default new assignments to the current eligible reviewer. Submitted
        # choices (including a cleared field) must survive validation errors.
        if (not self.is_bound and finding and not finding.owner_id
                and not self.initial.get('owner') and actor
                and actor.is_active and actor.is_staff):
            self.initial['owner'] = actor.pk
        selected = self.data.get(self.add_prefix('owner')) if self.is_bound else self.initial.get('owner')
        selected = int(selected) if str(selected or '').isdigit() and len(str(selected)) < 19 else None
        self.fields['owner'].queryset = get_user_model().objects.filter(pk=selected, is_active=True, is_staff=True).select_related('keycloakidentity', 'ldapidentity')
        from django.urls import reverse
        self.fields['owner'].widget.attrs['data-user-search'] = reverse('reviewer-search')
        self.fields['owner'].widget.attrs['data-reviewer-combobox'] = 'true'
        if finding and not finding.owner_id and (not self.is_bound or self.data.get('action') == 'assign'):
            self.fields['note'].required = False
        if finding and actor and not self.is_bound:
            allowed = ['assign']
            if finding.workflow_state == 'owner_review' and actor.pk == finding.owner_id:
                allowed = ['approve', 'reject', 'assign']
            elif finding.workflow_state == 'second_review' and actor.pk != finding.owner_id:
                allowed = ['approve', 'reject', 'assign']
            elif finding.workflow_state == 'ready': allowed = ['complete', 'assign']
            elif finding.workflow_state == 'rejected': allowed = ['reopen', 'assign']
            elif finding.workflow_state == 'decommissioned' and actor.is_superuser: allowed = ['reopen']
            if finding.owner_id and finding.workflow_state != 'decommissioned' and (actor.pk == finding.owner_id or actor.is_superuser):
                allowed.append('unassign')
            labels = dict(self.fields['action'].choices)
            self.fields['action'].choices = [(key, labels[key]) for key in allowed]
        self.fields['owner'].help_text = 'Search by name or email. Only active operators and administrators can own reviews. Keycloak and LDAP users must sign in once before appearing here. Reassigning owned work resets approvals. Assigning released work preserves its existing review progress.'
        self.fields['change_ticket'].help_text = 'Required when recording decommissioning. To delete through NSX, use the separate administrator deletion preview and confirmation.'


class BulkAssignmentForm(forms.Form):
    owner = ReviewerChoiceField(queryset=None, label='Assign to')

    def __init__(self, *args, **kwargs):
        kwargs.setdefault('auto_id', 'bulk_%s')
        super().__init__(*args, **kwargs)
        # Reuse the reviewer search and active-account validation from single assignment.
        review = FindingReviewForm(self.data if self.is_bound else None, initial=self.initial)
        self.fields['owner'].queryset = review.fields['owner'].queryset
        self.fields['owner'].widget.attrs.update(review.fields['owner'].widget.attrs)
        self.fields['owner'].widget.attrs['id'] = 'bulk-assignment-owner'
        # The enhanced combobox validates its hidden select on submit.
        self.fields['owner'].widget.attrs['required'] = False
        self.use_required_attribute = False
        self.fields['owner'].help_text = review.fields['owner'].help_text


class FindingPolicyForm(forms.ModelForm):
    class Meta:
        from .models import FindingPolicy
        model = FindingPolicy
        fields = ['zero_hits_days', 'stale_hits_days', 'empty_group_days', 'unused_days', 'unused_service_days', 'empty_policy_days',
                  'disabled_days', 'minimum_observations', 'maximum_gap_hours']
        labels = {'zero_hits_days': 'Firewall rules with zero hits (days)', 'stale_hits_days': 'Firewall rules with no new hits (days)', 'empty_group_days': 'Empty groups (days)',
                  'unused_days': 'Unused groups (days)', 'unused_service_days': 'Unused custom services (days)', 'empty_policy_days': 'Empty firewall policies (days)',
                  'disabled_days': 'Disabled firewall rules (days)'}
        help_texts = {field: '0 shows confirmed conditions in the latest retained full collection. 1 requires at least 24 hours of supported history plus the minimum observations. Saving recalculates from existing history.' for field in fields[:7]}
        help_texts['minimum_observations'] = 'Required when the waiting period is at least 1 day. With 0 days, one confirmed observation is enough.'
        help_texts['maximum_gap_hours'] = '0 uses twice the environment collection interval with a minimum of 24 hours. A longer gap restarts observation.'


class FindingFilterForm(forms.Form):
    from .findings import LABELS
    from .models import Finding
    q = forms.CharField(required=False, label='Search name or path', max_length=255)
    kind = forms.ChoiceField(required=False, choices=[('', 'All finding types')] + list(LABELS.items()))
    review = forms.ChoiceField(required=False, choices=[('', 'All workflow stages'), ('suppressed', 'Suppressed')] + Finding._meta.get_field('workflow_state').choices)
    owner = forms.ChoiceField(required=False)
    sort = forms.ChoiceField(required=False, choices=[('name', 'Name'), ('kind', 'Finding type'), ('status', 'Review status')])
    direction = forms.ChoiceField(required=False, choices=[('asc', 'Ascending'), ('desc', 'Descending')])

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from django.contrib.auth import get_user_model
        from .user_labels import user_label, with_identities
        selected = self.data.get('owner', '')
        users = get_user_model().objects.filter(pk=int(selected)) if str(selected).isdigit() and len(str(selected)) < 19 else get_user_model().objects.none()
        self.fields['owner'].choices = [('', 'Anyone'), ('me', 'Assigned to me'), ('none', 'Unassigned')] + [(str(u.pk), user_label(u)) for u in with_identities(users)]
        from django.urls import reverse
        self.fields['owner'].widget.attrs.update({'data-user-search': reverse('reviewer-search'), 'data-reviewer-combobox': 'true', 'data-reviewer-filter': 'true'})


class ReviewApprovalsForm(forms.ModelForm):
    class Meta:
        from .models import WorkspacePolicy
        model = WorkspacePolicy
        fields = ['required_approvals', 'groups_approvals', 'services_approvals', 'rules_approvals', 'policies_approvals', 'execution_mode', 'groups_execution', 'services_execution', 'rules_execution', 'policies_execution']
        labels = {'required_approvals': 'Default approval mode', 'execution_mode': 'Who can confirm execution? Default', 'groups_execution': 'Groups: execution confirmation', 'services_execution': 'Custom services: execution confirmation', 'rules_execution': 'Firewall rules: execution confirmation', 'policies_execution': 'Firewall policies: execution confirmation', 'groups_approvals': 'Groups (including VDI)', 'services_approvals': 'Custom services', 'rules_approvals': 'Firewall rules', 'policies_approvals': 'Firewall policies'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in self.Meta.fields[1:]:
            self.fields[name].required = False

    def clean(self):
        data = super().clean()
        for name in self.Meta.fields[1:]:
            if data.get(name) is None:
                data[name] = (self.instance.execution_mode or 'requester') if name == 'execution_mode' else '' if name.endswith('_execution') else 0
        data['execution_mode'] = data.get('execution_mode') or self.instance.execution_mode or 'requester'
        return data


class ApprovalRuleForm(forms.ModelForm):
    """Conditions are validated against the selected object type so a hidden choice never broadens a rule."""
    from .approval_modes import MEMBERSHIP_TYPES, ACTIONS, CATEGORY_NAMES
    finding_kinds = forms.MultipleChoiceField(required=False, widget=forms.CheckboxSelectMultiple, label='Finding types',
        help_text='Leave empty to match every finding type of the selected objects.')
    membership_types = forms.MultipleChoiceField(required=False, widget=forms.CheckboxSelectMultiple, choices=MEMBERSHIP_TYPES,
        label='Membership type', help_text='Read from the saved group definition.')
    vdi_policy_ids = forms.MultipleChoiceField(required=False, widget=forms.CheckboxSelectMultiple, label='Selected VDI policies',
        help_text='Expected transient emptiness policies. Used with “Matches a selected VDI policy”.')
    actions = forms.MultipleChoiceField(required=False, widget=forms.CheckboxSelectMultiple, choices=ACTIONS, label='Rule action')
    categories = forms.MultipleChoiceField(required=False, widget=forms.CheckboxSelectMultiple, choices=CATEGORY_NAMES, label='Policy category')
    GROUP_FIELDS = ('membership_types', 'usage', 'vdi_match', 'vdi_policy_ids')
    RULE_FIELDS = ('actions',)
    FIREWALL_FIELDS = ('categories', 'applied_to')

    class Meta:
        from .models import ApprovalRule
        model = ApprovalRule
        fields = ['name', 'enabled', 'applies_to', 'finding_kinds', 'membership_types', 'usage', 'vdi_match', 'vdi_policy_ids',
                  'actions', 'categories', 'applied_to', 'required_approvals', 'execution_mode', 'batch_approval']
        labels = {'batch_approval': 'Allow batch approval', 'applies_to': 'Applies to', 'usage': 'Used by firewall rules', 'vdi_match': 'VDI policy',
                  'applied_to': 'Applied To', 'required_approvals': 'Approval', 'execution_mode': 'Who can confirm execution'}
        help_texts = {'batch_approval': 'When off, matching findings must be approved one at a time. Batch rejection stays available.',
                      'execution_mode': 'Inherit uses the category or default setting. When several rules set this, all of them must allow the user.',
                      'usage': '“Used” also covers groups whose usage could not be verified.',
                      'applied_to': 'A rule with Applied To ANY inherits its policy’s Applied To.'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from .approval_modes import CATEGORIES, RULE_SCOPES
        from .findings import LABELS
        from .models import TransientEmptinessPolicy
        self.fields['finding_kinds'].choices = [(kind, LABELS.get(kind, kind))
                                                for scope in RULE_SCOPES for kind in CATEGORIES[scope][1]]
        self.fields['vdi_policy_ids'].choices = [(str(p.pk), p.name + ('' if p.enabled else ' (disabled)'))
                                                 for p in TransientEmptinessPolicy.objects.order_by('name')]
        if self.instance.pk:
            self.initial['vdi_policy_ids'] = [str(i) for i in self.instance.vdi_policy_ids]
        self.fields['applies_to'].choices = [c for c in self.fields['applies_to'].choices if c[0]]

    def clean(self):
        from .approval_modes import CATEGORIES
        data = super().clean()
        scope = data.get('applies_to')
        if not scope:
            return data
        for name in data.get('finding_kinds') or []:
            if name not in CATEGORIES[scope][1]:
                self.add_error('finding_kinds', f'Choose finding types for {dict(self.fields["applies_to"].choices)[scope].lower()} only.')
                break
        allowed = {'groups': self.GROUP_FIELDS, 'rules': self.RULE_FIELDS + self.FIREWALL_FIELDS, 'policies': self.FIREWALL_FIELDS}[scope]
        for name in self.GROUP_FIELDS + self.RULE_FIELDS + self.FIREWALL_FIELDS:
            if name not in allowed and data.get(name):
                self.add_error(name, 'This condition does not apply to the selected object type. Clear it or change “Applies to”.')
        if data.get('vdi_match') == 'selected' and not data.get('vdi_policy_ids'):
            self.add_error('vdi_policy_ids', 'Select at least one VDI policy.')
        if data.get('vdi_match') != 'selected' and data.get('vdi_policy_ids'):
            self.add_error('vdi_policy_ids', 'Selected VDI policies are used only with “Matches a selected VDI policy”.')
        data['vdi_policy_ids'] = [int(i) for i in data.get('vdi_policy_ids') or []]
        return data
