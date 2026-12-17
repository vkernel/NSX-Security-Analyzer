"""Explain a group's membership from saved evidence only (never contacts NSX).

- `members`: resolved members saved by the collection, per member category.
- `summary`: one line describing the configured definition.
- `tag_conditions`: how many VMs in the saved inventory carry each VM tag condition.
  These are diagnostic counts: a VM tag is not group membership, so they are always
  labelled separately from resolved members.
"""
from .collector import tag_condition_parts, tag_matches
from .models import SnapshotRecord

MEMBER_SECTIONS = [('virtual-machines', 'VMs'), ('ip-addresses', 'IP addresses'), ('logical-ports', 'Ports'),
                   ('logical-switches', 'Segments'), ('pods', 'Pods')]
STATUS_TEXT = {'complete': 'complete', 'configured': 'from the definition', 'partial': 'partial',
               'not_collected': 'not collected', 'not_supported': 'not supported', 'unavailable': 'unavailable'}
COUNTED = ('complete', 'configured')
STATIC_TYPES = {'PathExpression': ('paths', 'member path'), 'IPAddressExpression': ('ip_addresses', 'IP address'),
                'MACAddressExpression': ('mac_addresses', 'MAC address'), 'ExternalIDExpression': ('external_ids', 'external ID')}
EVALUATED = ('EQUALS', 'CONTAINS', 'STARTSWITH', 'ENDSWITH')
VM_LIMIT = 100000


def endpoints(row):
    value = (row.get('resolved_membership') or {}).get('endpoints')
    return value if isinstance(value, dict) else {}


def members(row):
    """Member categories that apply to this group, with counts only where the list is complete."""
    result = []
    for key, title in MEMBER_SECTIONS:
        entry = endpoints(row).get(key)
        if not isinstance(entry, dict) or entry.get('status') == 'not_applicable':
            continue
        items = entry.get('items') if isinstance(entry.get('items'), list) else []
        status = entry.get('status') or 'unavailable'
        result.append({'key': key, 'title': title, 'status': status, 'status_text': STATUS_TEXT.get(status, status.replace('_', ' ')),
                       'count': len(items) if status in COUNTED else None, 'saved': len(items),
                       'notes': [str(note) for note in entry.get('notes') or []][:3]})
    return result


def counts_text(entries):
    parts = []
    for entry in entries:
        if entry['count'] is not None:
            parts.append(f"{entry['title']} {entry['count']}")
        elif entry['saved']:
            parts.append(f"{entry['title']} at least {entry['saved']} ({entry['status_text']})")
        else:
            parts.append(f"{entry['title']} {entry['status_text']}")
    return ' · '.join(parts)


def page(row, key, query='', number=0, size=25):
    entry = endpoints(row).get(key)
    if key not in dict(MEMBER_SECTIONS) or not isinstance(entry, dict):
        return {'items': [], 'count': 0, 'page': 0, 'status': 'unavailable'}
    items = [item for item in entry.get('items') or [] if isinstance(item, dict)]
    term = query.casefold()
    if term:
        items = [item for item in items if term in ' '.join(str(item.get(k, '')) for k in
                 ('name', 'identity', 'display_name', 'path', 'ip_address', 'ip_addresses', 'namespace', 'cluster_name')).casefold()]
    return {'items': items[number * size:(number + 1) * size], 'count': len(items), 'page': number,
            'status': entry.get('status') or 'unavailable'}


def flatten(expression):
    """Conditions, conjunctions and static entries, including those inside nested expressions."""
    conditions, conjunctions, static, other, nested = [], set(), {}, 0, False
    for item in expression or []:
        if not isinstance(item, dict):
            other += 1
            continue
        kind = item.get('resource_type')
        if kind == 'Condition':
            conditions.append(item)
        elif kind == 'ConjunctionOperator':
            conjunctions.add(str(item.get('conjunction_operator', '')).upper())
        elif kind == 'NestedExpression':
            nested = True
            inner = flatten(item.get('expressions'))
            conditions += inner['conditions']; conjunctions |= inner['conjunctions']; other += inner['other']
            for key, value in inner['static'].items(): static[key] = static.get(key, 0) + value
        elif kind in STATIC_TYPES:
            field, label = STATIC_TYPES[kind]
            values = item.get(field)
            static[label] = static.get(label, 0) + (len(values) if isinstance(values, list) else 1)
        else:
            other += 1
    return {'conditions': conditions, 'conjunctions': conjunctions, 'static': static, 'other': other, 'nested': nested}


def summary(evidence, expression):
    from .approval_modes import membership_type
    kind = {'static': 'Static', 'dynamic': 'Dynamic', 'mixed': 'Mixed (static and dynamic)',
            'container': 'Antrea/Kubernetes', 'unknown': 'Unrecognised'}.get(membership_type(evidence), 'Unrecognised')
    if not expression:
        return kind + ' · no membership criteria saved'
    parts = flatten(expression)
    result = [kind]
    conditions = parts['conditions']
    if conditions:
        tags = sum(1 for c in conditions if c.get('key') == 'Tag')
        types = sorted({str(c.get('member_type') or 'Unknown') for c in conditions})
        text = f"{len(conditions)} condition{'s' if len(conditions) != 1 else ''}"
        text += f" ({tags} tag)" if tags and tags != len(conditions) else ' on tags' if tags else ''
        text += ' for ' + ', '.join(types)
        if parts['conjunctions']:
            text += ' combined with ' + ' and '.join(sorted(parts['conjunctions']))
        if parts['nested']:
            text += ', nested'
        result.append(text)
    if parts['static']:
        result.append(', '.join(f"{count} {label}{'es' if count != 1 and label.endswith('address') else 's' if count != 1 else ''}"
                                for label, count in sorted(parts['static'].items())))
    else:
        result.append('no static members')
    if parts['other']:
        result.append(f"{parts['other']} other criteria")
    return ' · '.join(result)


def evaluable(condition):
    """(scope, tag, operator) for a VM tag condition this application can evaluate, else None."""
    if condition.get('member_type') != 'VirtualMachine' or condition.get('key') != 'Tag':
        return None
    operator = str(condition.get('operator') or '').upper()
    if operator not in EVALUATED or str(condition.get('scope_operator') or 'EQUALS').upper() != 'EQUALS':
        return None
    parts = tag_condition_parts(condition.get('value'))
    return (parts[0].casefold(), parts[1].casefold(), operator) if parts else None


def matches(tags, rule):
    scope, tag, operator = rule
    return any((not scope or item[0] == scope) and (not tag or tag_matches(operator, item[1], tag)) for item in tags)


def tag_conditions(snapshot_id, expression):
    """Per-condition VM counts from the saved VM inventory; None when there is nothing to evaluate."""
    if not snapshot_id or not expression:
        return None
    parts = flatten(expression)
    tag_rows = [c for c in parts['conditions'] if c.get('member_type') == 'VirtualMachine' and c.get('key') == 'Tag']
    if not tag_rows:
        return None
    from .approval_evidence import display
    vms = []
    for tags in SnapshotRecord.objects.filter(snapshot_id=snapshot_id, view='vms').values_list('data__tags', flat=True)[:VM_LIMIT]:
        vms.append([(str(t.get('scope') or '').casefold(), str(t.get('tag') or '').casefold())
                    for t in tags or [] if isinstance(t, dict)])
    if not vms:
        return {'available': False, 'rows': [], 'combined': None,
                'combined_note': 'The VM inventory was not retained in this collection.'}
    rows, rules = [], []
    for condition in tag_rows:
        rule = evaluable(condition)
        rules.append(rule)
        count = sum(1 for tags in vms if matches(tags, rule)) if rule else None
        rows.append({'text': display(condition), 'count': count,
                     'note': '' if rule else 'Operator or value not evaluated by this application.'})
    combined, note = None, ''
    if parts['conjunctions'] - {'AND'} or parts['static'] or parts['other'] or len(tag_rows) != len(parts['conditions']):
        note = 'Not computed: the definition also uses OR, static members or non-tag criteria.'
    elif None in rules:
        note = 'Not computed: one or more conditions could not be evaluated.'
    else:
        combined = sum(1 for tags in vms if all(matches(tags, rule) for rule in rules))
    return {'available': True, 'rows': rows, 'combined': combined, 'combined_note': note, 'vm_total': len(vms)}
