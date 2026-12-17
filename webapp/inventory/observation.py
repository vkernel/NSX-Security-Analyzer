"""Bounded per-object observation state; never infer continuity from first_seen."""
import hashlib
import json
from datetime import timedelta
from django.utils.dateparse import parse_datetime
from .models import FindingPolicy

KINDS = ('zero_hits', 'stale_hits', 'empty_group', 'unused', 'unused_service', 'empty_policy', 'disabled')
FIELDS = ['qualification', 'observation_started', 'observation_count', 'observation_days',
          'required_days', 'qualified_at', 'qualification_reason', 'policy_fingerprint']


def policy_for(environment):
    policy = (FindingPolicy.objects.filter(environment=environment).first()
            or FindingPolicy.objects.filter(scope='global').first() or FindingPolicy())
    from .transient import policies_for
    policy.transient_rules = policies_for(environment.pk) if environment else []
    return policy


def condition_fingerprint(kind, evidence):
    """Continuity is separate from the full evidence used for review decisions."""
    keys = ['unique_id', 'created_at', 'rule_id', 'policy_rule_id']
    keys += {
        'empty_group': ['membership_definition'],
        'unused': ['configuration'],
        'unused_service': ['configuration'],
        'zero_hits': ['configuration_fingerprint', 'configuration', 'action', 'disabled',
                      'source_groups', 'destination_groups', 'services', 'scope'],
        'stale_hits': ['configuration_fingerprint', 'configuration', 'action', 'disabled',
                       'source_groups', 'destination_groups', 'services', 'scope'],
        'disabled': ['configuration_fingerprint', 'configuration', 'action',
                     'source_groups', 'destination_groups', 'services', 'scope'],
        'empty_policy': ['configuration'],
    }.get(kind, [])
    selected = {key: evidence[key] for key in keys if key in evidence}
    if isinstance(selected.get('membership_definition'), dict):
        selected['membership_definition'] = selected['membership_definition'].get('definition', selected['membership_definition'])
    return hashlib.sha256(json.dumps(selected, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def criteria(kind, policy, environment, row):
    """Resolve the same effective criteria for replay and paused findings."""
    from .transient import matching
    monitor = matching(row, getattr(policy, 'transient_rules', [])) if kind == 'empty_group' else None
    if monitor and monitor.mode == 'monitor':
        from copy import copy
        policy = copy(policy)
        policy.empty_group_days = monitor.empty_days
        policy.minimum_observations = monitor.minimum_observations
        policy.maximum_gap_hours = monitor.maximum_gap_hours
    else:
        monitor = None
    days = getattr(policy, kind + '_days', None)
    gap = timedelta(hours=policy.maximum_gap_hours) if policy.maximum_gap_hours else timedelta(minutes=max(1440, 2 * environment.sync_interval_minutes))
    signature = hashlib.sha256(json.dumps([days, policy.minimum_observations, gap.total_seconds()] + ([monitor.pk, monitor.tag_scope] if monitor else [])).encode()).hexdigest()
    return policy, monitor, days, gap, signature


def advance(finding, policy, environment, stamp, reset=False, row=None):
    from .transient import apply
    if apply(finding, row or finding.evidence, getattr(policy, 'transient_rules', [])):
        return
    policy, monitor, days, gap, signature = criteria(finding.kind, policy, environment, row or finding.evidence)
    finding.required_days = days or 0
    if days is None:
        finding.qualification = 'insufficient'
        finding.qualification_reason = 'Collection coverage requires review; no inactivity period can be established.'
        finding.observation_started = None
        finding.observation_count = finding.observation_days = 0
        finding.qualified_at = None
        finding.policy_fingerprint = ''
        return

    restart = (reset or not finding.observation_started or finding.policy_fingerprint != signature
               or stamp <= finding.last_seen or stamp - finding.last_seen > gap)
    if finding.kind in ('zero_hits', 'stale_hits'):
        row = row or {}
        try:
            checked = parse_datetime(row.get('statistics_checked_at') or '')
            fresh = (checked is not None and checked.tzinfo is not None and checked <= stamp
                     and stamp - checked <= gap and (reset or checked > finding.last_seen))
        except (TypeError, ValueError):
            fresh = False
        confirmed = row.get('hit_count') == 0 if finding.kind == 'zero_hits' else row.get('hit_trend') == 'unchanged'
        if not fresh or not confirmed:
            finding.qualification = 'insufficient'
            finding.qualification_reason = ('Fresh zero-hit statistics are required; missing or repeated counters do not count.'
                if finding.kind == 'zero_hits' else
                'Fresh counters unchanged since the previous collection are required; missing, repeated or reset counters do not count.')
            finding.observation_started = None
            finding.observation_count = finding.observation_days = 0
            finding.qualified_at = None
            return
    finding.policy_fingerprint = signature
    if restart:
        finding.observation_started = stamp
        finding.observation_count = 0
        finding.qualified_at = None
    finding.observation_count += 1
    finding.observation_days = max(0, (stamp - finding.observation_started).days)
    if days == 0 or (finding.observation_days >= days and finding.observation_count >= policy.minimum_observations):
        finding.qualification = 'eligible'
        finding.qualified_at = finding.qualified_at or stamp
        finding.qualification_reason = ('No waiting period configured; condition confirmed in this collection.'
            if days == 0 else 'Observation period and minimum successful observations satisfied.')
    else:
        finding.qualification = 'observing'
        finding.qualification_reason = ('Observation restarted after a gap exceeding {:.1f} hours. '.format(gap.total_seconds()/3600) if stamp - finding.last_seen > gap else '') + 'Observed {} of {} required days; {} of {} required successful observations.'.format(finding.observation_days, days, finding.observation_count, policy.minimum_observations)

    if monitor:
        finding.qualification_reason = ('Prolonged empty VDI group — ' + monitor.name + ': ' +
            ('Empty in every qualifying observation. ' if finding.qualification == 'eligible' else '') +
            finding.qualification_reason)[:255]


def absent(finding, rows):
    """Only affirmative opposite evidence clears a condition; missing != resolved."""
    row = rows.get(finding.path, {})
    from .collector import EXCLUSION_REASON
    if EXCLUSION_REASON in (row.get('audit_exclusions') or []) and finding.kind in ('empty_group', 'unused', 'membership'):
        # Exclusion-list use is affirmative evidence: the group is an intended DFW
        # exclusion placeholder, so an empty or unreferenced condition no longer applies.
        finding.qualification = 'cleared'
        finding.qualification_reason = ('On the DFW exclusion list (Settings › Exclusion List): '
                                        'an intended placeholder, not a cleanup candidate.')
        finding.observation_started = None
        finding.observation_count = finding.observation_days = 0
        finding.qualified_at = None
        return
    if row.get('audit_exclusions'): row = {}
    clear = {
        'empty_group': row.get('membership') in ('non_empty', 'nonempty'),
        'unused': row.get('usage') == 'referenced',
        'unused_service': row.get('usage') == 'referenced',
        'zero_hits': row.get('hit_status') == 'traffic_recorded',
        'stale_hits': row.get('hit_trend') == 'increased',
        'disabled': row.get('disabled') is False,
        'empty_policy': isinstance(row.get('rule_count'), int) and row['rule_count'] > 0,
    }.get(finding.kind, False)
    finding.qualification = 'cleared' if clear else 'insufficient'
    finding.qualification_reason = ('Positive evidence cleared the condition.' if clear else
                                   'Missing, excluded or unknown evidence; continuity is not established.')
    finding.observation_started = None
    finding.observation_count = finding.observation_days = 0
    finding.qualified_at = None


def summary(finding):
    return {'kind': finding.kind, 'status': finding.qualification,
            'label': finding.get_qualification_display(), 'reason': finding.qualification_reason,
            'observed_days': finding.observation_days, 'required_days': finding.required_days,
            'observations': finding.observation_count,
            'started_at': finding.observation_started.isoformat() if finding.observation_started else None,
            'qualified_at': finding.qualified_at.isoformat() if finding.qualified_at else None,
            'evaluated_at': finding.evaluated_at.isoformat()}
