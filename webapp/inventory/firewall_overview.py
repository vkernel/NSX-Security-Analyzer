"""Firewall Summary from saved evidence only.

Figures come from the collection-time snapshot summary (``summary.firewall``).
Snapshots published before that projection existed fall back to computing the
same figures once from the saved firewall index rows (never the report JSON). Coverage comes from the
coverage index and changes only from an already calculated comparison. Nothing
here contacts NSX or starts a comparison.
"""
from django.core.cache import cache
from django.urls import reverse

from .collector import DFW_COUNTER_NOTE, dfw_figures
from .models import Snapshot
from .overview_summary import changes as snapshot_changes, coverage as snapshot_coverage

FIREWALL_AREA = 'Firewall policies and rules'


def figures(snapshot):
    saved = Snapshot.objects.filter(pk=snapshot.pk).values_list('summary__firewall', flat=True).get()
    if isinstance(saved, dict) and saved.get('version') == 1:
        return saved
    # Older snapshots: compute the same figures once from the saved firewall index rows
    # (never the report JSON), then reuse; a snapshot's saved evidence never changes.
    return cache.get_or_set(f'firewall-figures:v1:{snapshot.pk}', lambda: from_index(snapshot), 6 * 3600)


RULE_FIELDS = ('action', 'category', 'disabled', 'hit_status', 'source_groups', 'destination_groups', 'services', 'scope')


def from_index(snapshot):
    from .models import SnapshotRecord
    rows = SnapshotRecord.objects.filter(snapshot_id=snapshot.pk, view='dfw')
    rules = [{field: row['data__' + field] for field in RULE_FIELDS}
             for row in rows.filter(compact__has_key='action').values(*('data__' + field for field in RULE_FIELDS))]
    policies = [{'category': row['compact__category'], 'status': row['compact__status']}
                for row in rows.filter(compact__has_key='rule_count').values('compact__category', 'compact__status')]
    # Firewall collection errors are recorded in the collection-time coverage summary.
    coverage = Snapshot.objects.filter(pk=snapshot.pk).values_list('summary__evidence_coverage', flat=True).get() or []
    errors = [entry for entry in coverage if isinstance(entry, dict) and entry.get('scope') in ('dfw', 'Firewall rule inventory')]
    return dfw_figures({'rules': rules, 'policies': policies, 'errors': errors}, snapshot.testing)


MEMBERSHIP_LABELS = {'empty': 'Empty', 'nonempty': 'Has members', 'unknown': 'Unknown', 'not_assessed': 'Not assessed'}


def exclusion_view(figures):
    """Exclusion-list card and table from saved figures; unknown is never shown as zero."""
    figures = figures if isinstance(figures, dict) else {'status': 'not_collected'}
    status = figures.get('status', 'not_collected')
    view = {'status': status, 'rows': [], 'members': figures.get('members', 0)}
    if status == 'not_collected':
        return dict(view, value='—', note='Not recorded in this snapshot')
    if status not in ('complete', 'not_found'):
        return dict(view, value='Unknown', note='Exclusion list could not be read')
    for row in figures.get('groups', []):
        vms = row.get('vms')
        view['rows'].append({'name': row.get('name') or row.get('path'), 'path': row.get('path'),
                             'kind': 'Group' if row.get('kind') == 'group' else 'Other member',
                             'membership': MEMBERSHIP_LABELS.get(row.get('membership'), 'Not assessed'),
                             'vms': '—' if vms is None else vms})
    if not view['members']:
        return dict(view, value=0, note='Exclusion list is empty')
    vms, least = figures.get('vms'), figures.get('vms_at_least', 0)
    value = vms if vms is not None else (f'At least {least}' if least else 'Unknown')
    members = view['members']
    note = f"{members} member{'s' if members != 1 else ''} · {figures.get('with_members', 0)} with members"
    return dict(view, value=value, note=note)


def percent(part, whole):
    return round(100 * part / whole, 1) if whole else 0


def firewall_overview(snapshot):
    data = figures(snapshot)
    link = reverse('snapshot', args=[snapshot.pk]) + '?browse=1#'
    enabled, allows = data['enabled'], data['allows']
    cards = [
        {'label': 'Policies', 'value': data['policies'], 'url': link + 'dfw-policies',
         'note': f"{data['empty_policies']} empty" if data['empty_policies'] else 'None empty'},
        {'label': 'Rules', 'value': data['rules'], 'url': link + 'dfw-rules',
         'note': f"{enabled} enabled · {data['disabled']} disabled"},
        {'label': 'Recording traffic', 'value': data['traffic'], 'url': link + 'dfw-rules',
         'note': f'{percent(data["traffic"], enabled)}% of enabled rules'},
        {'label': 'Zero recorded hits', 'value': data['zero_hits'], 'url': link + 'zero-hit-rules',
         'note': 'Enabled rules; current counters'},
        *([{'label': 'No new hits', 'value': data['no_new_hits'], 'url': link + 'stale-hit-rules',
            'note': 'Counters unchanged since the previous collection'}] if 'no_new_hits' in data else []),
        {'label': 'Unknown activity', 'value': data['unknown_activity'], 'url': link + 'unknown-statistics',
         'note': 'Counters not available' if data['unknown_activity'] else 'All enabled rules assessed'},
    ]
    exclusion = exclusion_view(data.get('exclusion'))
    cards.append({'label': 'Excluded from DFW', 'value': exclusion['value'], 'url': '#dfw-exclusion', 'note': exclusion['note']})
    if data['incomplete']:
        segmentation = {'state': 'not_assessed', 'label': 'Not assessed'}
    elif not allows:
        segmentation = {'state': 'na', 'label': 'N/A'}
    else:
        value = percent(data['bounded'], allows)
        segmentation = {'state': 'assessed', 'label': f'{value}%', 'value': value}
    review = [dict(prompt, url=link + 'dfw-rules') for prompt in data['prompts']] + [
        {'key': 'disabled', 'label': 'Disabled rules', 'count': data['disabled'], 'url': link + 'disabled-rules'},
        {'key': 'empty_policies', 'label': 'Empty policies', 'count': data['empty_policies'], 'url': link + 'empty-policies'}]
    largest = max([item['count'] for item in data['actions']] or [0])
    actions = [dict(item, width=round(100 * item['count'] / largest) if largest else 0) for item in data['actions']]
    coverage = snapshot_coverage(snapshot)
    firewall_rows = [row for row in coverage['rows'] if row['area'] == FIREWALL_AREA]
    issues = firewall_rows[0]['detail'] if firewall_rows and firewall_rows[0]['state'] == 'Needs review' else ''
    change = snapshot_changes(snapshot)
    if change.get('ready'):
        change['kinds'] = [kind for kind in change['kinds'] if kind['label'] == 'Firewall rules']
    return {'cards': cards, 'exclusion': exclusion, 'segmentation': segmentation, 'data': data, 'review': review, 'actions': actions,
            'coverage': {'recorded': coverage['recorded'], 'issues': issues,
                         'needs_review': bool(issues) or data['incomplete'] or not coverage['recorded']},
            'changes': change, 'rules_url': link + 'dfw-rules', 'counter_note': DFW_COUNTER_NOTE}
