"""Persistent review state, separate from immutable collection snapshots."""
from .approval_modes import required, rule_floor
import hashlib
import json
from time import perf_counter
from django.db import transaction
from .diagnostics import LOG
from .models import Environment, Finding, FindingEvent, SnapshotFindingAssessment
from . import observation
from .finding_workflow import invalidate, review_fingerprint, relevant_evidence_error, coverage_changed, FIELDS as WORKFLOW_FIELDS

LABELS = {'unused': 'Unused group', 'unused_service': 'Unused custom service', 'empty_group': 'Empty group',
          'membership': 'Unknown group membership', 'zero_hits': 'Zero recorded hits', 'stale_hits': 'No new hits',
          'disabled': 'Disabled rule', 'statistics': 'Unknown rule statistics',
          'empty_policy': 'Empty firewall policy', 'policy': 'Unknown policy inventory',
          'tag': 'Tag usage needs review'}


def is_service(row):
    return row.get('kind') == 'custom_service' or row.get('path', '').startswith(('/infra/services/', '/global-infra/services/'))


def candidates(report):
    for rows, checks in (
        (report.get('objects', []), [('unused', lambda r: r.get('usage') == 'unused_candidate' and not is_service(r)),
            ('unused_service', lambda r: r.get('usage') == 'unused_candidate' and is_service(r)),
            ('empty_group', lambda r: r.get('membership') == 'empty'),
            ('membership', lambda r: r.get('membership') == 'unknown')]),
        (report.get('dfw', {}).get('rules', []), [('zero_hits', lambda r: r.get('hit_status') == 'zero_hits' and not r.get('disabled')),
            ('stale_hits', lambda r: r.get('hit_status') == 'traffic_recorded' and r.get('hit_trend') == 'unchanged' and not r.get('disabled')),
            ('disabled', lambda r: bool(r.get('disabled'))), ('statistics', lambda r: r.get('hit_status') == 'unknown')]),
        (report.get('dfw', {}).get('policies', []), [('empty_policy', lambda r: r.get('status') == 'empty'),
            ('policy', lambda r: r.get('status') == 'unknown')]),
        (report.get('tags', {}).get('objects', []), [('tag', lambda r: r.get('status') == 'unknown')]),
    ):
        for row in rows:
            if row.get('audit_exclusions'):
                continue
            for kind, applies in checks:
                if applies(row):
                    # Ignore timestamps, cumulative counters and transient exception strings.
                    evidence = {k: row[k] for k in ('configuration', 'configuration_fingerprint', 'unique_id', 'created_at',
                        'rule_id', 'policy_rule_id', 'action', 'disabled', 'source_groups', 'destination_groups',
                        'services', 'scope', 'membership', 'membership_definition', 'usage', 'referenced_by',
                        'hit_status', 'statistics_source', 'status', 'rule_count', 'vm_usage', 'group_usage', 'group_conditions',
                        'group_assignments', 'other_assignments', 'hit_trend') if k in row}
                    if kind == 'stale_hits':
                        # Saved counters are the baseline for live verification; they are constant while the condition holds.
                        evidence['statistics'] = row.get('statistics')
                    if 'referenced_by' in evidence:
                        evidence['referenced_by'] = sorted(evidence['referenced_by'])
                    yield kind, row['path'], row.get('name', row['path']), evidence


@transaction.atomic
def synchronize(environment_id, collected_snapshot=None, job_id=None):
    """Idempotent; serialize reviews/collection against the latest full snapshot."""
    LOG.info("findings environment_id=%s acquiring environment lock", environment_id)
    from contextlib import nullcontext
    from .diagnostics import phase
    with phase(job_id, 'wait_for_environment_lock') if job_id else nullcontext():
        environment = Environment.objects.select_for_update().only("id", "sync_interval_minutes").get(pk=environment_id)
    snapshot = environment.snapshots.filter(testing=False, imported=False).only('id','generated_at').first()
    if snapshot is None:
        return
    if environment.findings.exists() and not environment.findings.exclude(snapshot_id=snapshot.pk).exists():
        return
    policy = observation.policy_for(environment)
    if (collected_snapshot is not None and collected_snapshot.pk == snapshot.pk
            and collected_snapshot.environment_id == environment_id):
        report = collected_snapshot.report
    else:
        report = snapshot.report
    from .evidence_coverage import issues, relevant
    coverage = issues(report)
    source_rows = {r['path']: r for r in report.get('objects', []) + report.get('dfw', {}).get('rules', []) + report.get('dfw', {}).get('policies', [])}
    from .usability import policy as workspace_policy
    approval_settings = workspace_policy()
    existing = {(f.kind, f.path): f for f in environment.findings.all()}
    LOG.info("findings environment_id=%s existing_count=%s", environment_id, len(existing))
    started = perf_counter()
    creates, updates, events, assessments, evidence_updates = [], [], [], [], []
    def flush():
        if creates:
            Finding.objects.bulk_create(creates, batch_size=100)
        if updates:
            Finding.objects.bulk_update(updates, ['status', 'present', 'name',
                'fingerprint', 'last_seen', 'evaluated_at', 'snapshot', 'revision'] + observation.FIELDS + WORKFLOW_FIELDS, batch_size=100)
        # Unchanged JSON evidence can be large; advance observation/workflow fields
        # without serializing and rewriting it for every collection.
        if evidence_updates:
            Finding.objects.bulk_update(evidence_updates, ['evidence'], batch_size=100)
            evidence_updates.clear()
        if events:
            FindingEvent.objects.bulk_create([FindingEvent(finding=f, message=m) for f,m in events], batch_size=100)
        for f in creates + updates:
            assessments.append(SnapshotFindingAssessment(snapshot=snapshot, path=f.path, kind=f.kind, assessment=observation.summary(f)))
        if assessments:
            SnapshotFindingAssessment.objects.bulk_create(assessments, batch_size=100)
            assessments.clear()
        creates.clear()
        updates.clear()
        events.clear()
    processed = 0
    seen = set()
    from .deleted_objects import identities, superseded
    deleted = identities(environment_id)
    for kind, path, name, evidence in candidates(report):
        if superseded(deleted, path, evidence):
            seen.add((kind, path))
            continue
        if relevant(coverage, kind, path):
            continue  # Keep prior decisions and observations; never count uncertain evidence.
        processed += 1
        if processed % 500 == 0:
            LOG.info("findings environment_id=%s processed_candidates=%s", environment_id, processed)
        key = (kind, path)
        if key in seen:
            continue
        seen.add(key)
        digest = hashlib.sha256(json.dumps(evidence, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        finding = existing.get(key)
        if finding is None:
            finding = Finding(environment=environment, required_approvals=required(kind, approval_settings, evidence, environment.pk), kind=kind, path=path, name=name[:255],
                evidence=evidence, fingerprint=digest, first_seen=snapshot.generated_at,
                last_seen=snapshot.generated_at, evaluated_at=snapshot.generated_at, snapshot=snapshot)
            observation.advance(finding, policy, environment, snapshot.generated_at, reset=True, row=source_rows.get(path, {}))
            creates.append(finding)
            events.append((finding, 'Finding first observed in a full snapshot.'))
            if len(creates) + len(updates) >= 100:
                flush()
            continue
        if (finding.workflow_state == 'decommissioned'
                and evidence.get('unique_id') and evidence.get('created_at') is not None
                and any(evidence.get(key) != finding.evidence.get(key) for key in ('unique_id', 'created_at'))):
            finding.workflow_state = 'owner_review' if finding.owner_id else 'unassigned'
            finding.approvals = {}
            finding.change_ticket = ''
            events.append((finding, 'A different object identity was observed at this path. Previous decommissioning remains in history; new review required.'))
        if not finding.present or review_fingerprint(kind, evidence) != review_fingerprint(kind, finding.evidence):
            invalidate(finding, 'Relevant evidence changed or the condition was observed again.')
        if coverage_changed(finding, report.get('search_coverage')):
            invalidate(finding, 'Reference-search coverage changed; repeat the owner review.')
        prior_qualification = finding.qualification
        observation.advance(finding, policy, environment, snapshot.generated_at, reset=observation.condition_fingerprint(kind, evidence) != observation.condition_fingerprint(kind, finding.evidence) or not finding.present, row=source_rows.get(path, {}))
        relevant_error = relevant_evidence_error(kind, source_rows.get(path), report.get('search_coverage'), snapshot.generated_at, environment.sync_interval_minutes)
        if finding.qualification != 'eligible' or relevant_error:
            invalidate(finding, relevant_error or 'Current evidence no longer qualifies under the finding criteria.')
        if prior_qualification != finding.qualification:
            events.append((finding, 'Qualification: ' + finding.get_qualification_display()))
        if digest != finding.fingerprint:
            evidence_updates.append(finding)
        if digest != finding.fingerprint or not finding.present:
            finding.status = 'open'
            events.append((finding, 'Saved evidence updated or the finding was observed again. Workflow approvals are reset only when relevant evidence or eligibility changes.'))
        finding.present = True
        finding.name = name[:255]
        finding.evidence, finding.fingerprint = evidence, digest
        floor = rule_floor(kind, approval_settings, evidence, environment.pk)
        if finding.workflow_state == 'unassigned' and not finding.approvals:
            # Assignment captures the requirement; until then follow rules and settings.
            finding.required_approvals = required(kind, approval_settings, evidence, environment.pk)
        elif finding.workflow_state == 'owner_review' and not finding.approvals and floor:
            finding.required_approvals = floor
        elif finding.workflow_state in ('second_review', 'ready') and floor > finding.required_approvals:
            # Approvals never carry over to a stricter rule requirement (for example a changed VDI policy).
            invalidate(finding, 'Approval rules now require four-eyes for this finding; repeat the review.')
            finding.required_approvals = floor
        finding.last_seen = finding.evaluated_at = snapshot.generated_at
        finding.snapshot = snapshot
        finding.revision += 1
        updates.append(finding)
        if len(creates) + len(updates) >= 100:
            flush()
    for key, finding in existing.items():
        if relevant(coverage, finding.kind, finding.path):
            # Preserve uncertainty; a definitive current object configuration change
            # still invalidates decisions even when another required check is paused.
            row = source_rows.get(finding.path, {})
            old = finding.evidence.get('configuration')
            new = row.get('configuration')
            identity_changed = any(finding.evidence.get(field) is not None and row.get(field) is not None
                                   and finding.evidence[field] != row[field] for field in ('unique_id', 'created_at'))
            if identity_changed or (old and new and old != new):
                invalidate(finding, 'Object identity or configuration changed while verification was paused.')
                finding.revision += 1
                updates.append(finding)
            continue  # Missing from a partial inventory is not proof of disappearance.
        if key not in seen:
            invalidate(finding, 'The finding is no longer observed; prior approval is no longer valid.')
            if finding.present:
                events.append((finding, 'Not observed in the latest snapshot. This is not proof of resolution; review collection coverage.'))
            observation.absent(finding, source_rows)
            finding.present = False
            finding.snapshot = snapshot
            finding.evaluated_at = snapshot.generated_at
            finding.revision += 1
            updates.append(finding)
            if len(creates) + len(updates) >= 100:
                flush()

    flush()
    LOG.info("findings environment_id=%s writes_finished elapsed_seconds=%.3f", environment_id, perf_counter()-started)
    LOG.info("findings environment_id=%s synchronized candidates=%s absent=%s", environment_id, processed, len(set(existing)-seen))
