"""Batch approve or reject similar findings.

Every finding is decided by the same `finding_workflow.decide` call as a single review,
with its own evidence fingerprint and audit event; the batch only links the decisions.
Findings that need manual verification, or that an approval rule keeps out of batches,
are skipped and must be reviewed one at a time.
"""
import logging
import uuid
from collections import Counter

from django.core.exceptions import ValidationError, ObjectDoesNotExist
from django.db import transaction, DatabaseError
from django.shortcuts import render

from .audit_events import record
from .models import Environment, Finding

GROUP_KINDS = ('unused', 'empty_group', 'membership')
RULE_KINDS = ('zero_hits', 'stale_hits', 'disabled', 'statistics')
POLICY_KINDS = ('empty_policy', 'policy')
VDI_PREFIX = 'Prolonged empty VDI group — '


def task_label(finding):
    from .findings import LABELS
    if finding.qualification_reason.startswith(VDI_PREFIX):
        return VDI_PREFIX + finding.qualification_reason[len(VDI_PREFIX):].split(':', 1)[0]
    return LABELS.get(finding.kind, finding.kind)


def stage(finding):
    return {'owner_review': 'First approval', 'second_review': 'Second approval'}.get(finding.workflow_state, finding.get_workflow_state_display())


def eligibility(user, finding, action, settings):
    """Returns a skip reason, or '' when this user may decide this finding in a batch."""
    from .approval_modes import batch_blockers
    from .finding_workflow import approval_readiness
    if not finding.owner_id:
        return 'Assign an owner first.'
    if finding.workflow_state == 'owner_review':
        if finding.owner_id != user.pk:
            return 'Only the assigned owner can make the first decision.'
    elif finding.workflow_state == 'second_review':
        if finding.required_approvals != 2:
            return 'This review does not require a second approval.'
        if finding.owner_id == user.pk or str(finding.approvals.get('owner', {}).get('actor_id')) == str(user.pk):
            return 'The second approval must come from a different reviewer than the owner and first approver.'
    else:
        return 'Not awaiting an approval decision.'
    if action == 'reject':
        return ''
    readiness = approval_readiness(finding)
    if readiness['status'] == 'blocked':
        return readiness['message']
    if readiness['status'] == 'manual':
        return 'Needs independent manual verification; review it individually.'
    blockers = batch_blockers(finding.kind, settings, finding.evidence, finding.environment_id)
    if blockers:
        return 'Approval rule ' + ', '.join(blockers) + ' requires individual review.'
    return ''


def facts(finding):
    """Comparable facts from saved evidence only (no NSX requests)."""
    from .approval_modes import membership_type, MEMBERSHIP_TYPES, rule_action, rule_category, applied_to
    evidence = finding.evidence or {}
    result = {'Finding': task_label(finding), 'Stage': stage(finding),
              'Approval mode': 'Four-eyes' if finding.required_approvals == 2 else 'Single approval'}
    if finding.kind in GROUP_KINDS:
        refs = evidence.get('referenced_by') or []
        result.update({
            'Membership': str(evidence.get('membership', 'unknown')).replace('_', ' '),
            'Membership type': dict(MEMBERSHIP_TYPES).get(membership_type(evidence), 'Unknown').split(' (')[0],
            'Usage': {'unused_candidate': 'No references found', 'referenced': 'Referenced'}.get(evidence.get('usage'), str(evidence.get('usage', 'unknown')).replace('_', ' ')),
            'References': str(len(refs)),
        })
    elif finding.kind in RULE_KINDS:
        result.update({
            'Action': str(rule_action(evidence) or 'Unknown'),
            'Category': str(rule_category(finding.kind, evidence) or 'Unknown'),
            'Applied To': {'any': 'ANY', 'specific': 'Specific'}.get(applied_to(finding.kind, evidence), 'Unknown'),
            'Rule activity': str(evidence.get('hit_status', 'unknown')).replace('_', ' '),
        })
    elif finding.kind in POLICY_KINDS:
        result.update({'Category': str(rule_category(finding.kind, evidence) or 'Unknown'),
                       'Rules': str(evidence.get('rule_count', 'unknown'))})
    return result


def compare(rows):
    """Split facts into values shared by every finding and columns that differ (majority vs outliers)."""
    present = [row for row in rows if row.get('facts')]
    names = []
    for row in present:
        names += [name for name in row['facts'] if name not in names]
    shared, columns = [], []
    for name in names:
        values = [row['facts'].get(name, '—') for row in present]
        counts = Counter(values)
        if len(counts) == 1:
            shared.append({'label': name, 'value': values[0]})
            continue
        majority = counts.most_common(1)[0][0]
        columns.append({'label': name, 'majority': majority, 'distinct': len(counts)})
        for row, value in zip(present, values):
            row.setdefault('cells', []).append({'value': value, 'differs': value != majority})
    return shared, columns


def review(request, action, rows, back):
    from .usability import policy
    from .finding_workflow import decide
    settings = policy()
    title = 'Approve selected' if action == 'approve' else 'Reject selected'
    for row in rows:
        finding = row['object']
        if finding is None:
            row['skip'] = 'No longer available.'
            continue
        row['finding'] = finding
        row['facts'] = facts(finding)
        row['skip'] = eligibility(request.user, finding, action, settings)
    shared, columns = compare([row for row in rows if not row['skip']])
    eligible = [row for row in rows if not row['skip']]
    context = {'title': title, 'action': action, 'rows': rows, 'back': back, 'shared': shared, 'columns': columns,
               'eligible': len(eligible), 'skipped': len(rows) - len(eligible), 'reason': request.POST.get('reason', '')}
    if request.POST.get('confirm') == 'yes':
        reason = request.POST.get('reason', '').strip()
        if not 1 <= len(reason) <= 2000:
            context['error'] = 'Provide a reason of 1–2000 characters.'
        elif request.POST.get('reviewed') != 'yes':
            context['error'] = f'Confirm that you reviewed the evidence of all {len(eligible)} findings.'
        elif not eligible:
            context['error'] = 'None of the selected findings can be decided in a batch.'
        else:
            batch = {'id': uuid.uuid4().hex, 'size': len(eligible), 'action': action}
            results = []
            for row in rows:
                if row['skip']:
                    results.append({**row, 'result': 'Skipped', 'message': row['skip']})
                    continue
                finding = row['finding']
                try:
                    with transaction.atomic():
                        # Same lock order as single review decisions and collection.
                        Environment.objects.select_for_update().get(pk=finding.environment_id)
                        current = Finding.objects.select_for_update(of=('self',)).select_related('environment', 'owner').get(pk=finding.pk)
                        try:
                            revision = int(row['value'].split(':')[1])
                        except (IndexError, ValueError):
                            raise ValidationError('Missing revision; reload the list.')
                        if current.revision != revision:
                            raise ValidationError('Changed since selection; reload before retrying.')
                        problem = eligibility(request.user, current, action, settings)
                        if problem:
                            raise ValidationError(problem)
                        decide(current, request.user, action, reason, batch=batch)
                    results.append({**row, 'result': 'Approved' if action == 'approve' else 'Rejected',
                                    'message': {'second_review': 'Awaiting second approval.', 'ready': 'Ready for decommissioning.',
                                                'rejected': 'Review rejected.'}.get(current.workflow_state, current.get_workflow_state_display())})
                except ObjectDoesNotExist:
                    results.append({**row, 'result': 'Skipped', 'message': 'Finding was removed while processing the batch.'})
                except DatabaseError:
                    logging.getLogger(__name__).exception('Batch %s failed for finding %s', action, row['value'])
                    results.append({**row, 'result': 'Failed', 'message': 'Database operation failed. Open the finding and check its history before retrying.'})
                except ValidationError as exc:
                    results.append({**row, 'result': 'Skipped', 'message': '; '.join(exc.messages)})
            done = sum(r['result'] in ('Approved', 'Rejected') for r in results)
            record('finding.batch_decision', 'Finding', '', actor=request.user.pk,
                   details={'batch_id': batch['id'], 'action': action, 'selected': len(rows), 'decided': done,
                            'skipped': sum(r['result'] == 'Skipped' for r in results), 'failed': sum(r['result'] == 'Failed' for r in results),
                            'findings': [str(r['finding'].pk) for r in results if r.get('finding') and r['result'] in ('Approved', 'Rejected')]})
            context.update(results=results, decided=done, batch=batch,
                           skipped_count=sum(r['result'] == 'Skipped' for r in results), failed=sum(r['result'] == 'Failed' for r in results))
    response = render(request, 'inventory/batch_review.html', context)
    response['Cache-Control'] = 'private, no-store'
    return response
