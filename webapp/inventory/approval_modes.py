"""Approval requirements: attribute rules first, then category override, then workspace default.

Rules only read saved finding evidence (group/rule/policy configuration, references
and action), so evaluating them never issues an NSX request. A condition whose
attribute is missing or unrecognised does not match: an unknown object never
qualifies for a lenient rule.
"""
CATEGORIES = {'groups': ('Groups (including VDI)', ('unused', 'empty_group', 'membership')),
              'services': ('Custom services', ('unused_service',)),
              'rules': ('Firewall rules', ('zero_hits', 'stale_hits', 'disabled', 'statistics')),
              'policies': ('Firewall policies', ('empty_policy', 'policy'))}
RULE_SCOPES = ('groups', 'rules', 'policies')
MEMBERSHIP_TYPES = [('static', 'Static (explicit IPs, MACs, objects or segments)'),
                    ('dynamic', 'Dynamic (tag or attribute conditions)'),
                    ('mixed', 'Mixed, nested groups or extended expressions'),
                    ('container', 'Antrea / Kubernetes'),
                    ('unknown', 'Unrecognised definition')]
ACTIONS = [('ALLOW', 'Allow'), ('DROP', 'Drop'), ('REJECT', 'Reject'), ('JUMP_TO_APPLICATION', 'Jump to application')]
CATEGORY_NAMES = [('Ethernet', 'Ethernet'), ('Emergency', 'Emergency'), ('Infrastructure', 'Infrastructure'),
                  ('Environment', 'Environment'), ('Application', 'Application')]
CONTAINER_MEMBER_TYPES = {'Pod', 'Namespace', 'Service', 'Cluster'}


def category(kind):
    return next((key for key, (_, kinds) in CATEGORIES.items() if kind in kinds), None)


def fallback(kind, policy):
    key = category(kind)
    return (getattr(policy, key + '_approvals', 0) if key else 0) or policy.required_approvals


def fallback_source(kind, policy):
    key = category(kind)
    return CATEGORIES[key][0] + ' override' if key and getattr(policy, key + '_approvals', 0) else 'Workspace default'


def active_rules(policy):
    """Enabled rules and VDI policies, cached on the settings object for one evaluation pass."""
    cached = getattr(policy, '_approval_rules', None)
    if cached is None:
        from .models import ApprovalRule
        cached = list(ApprovalRule.objects.filter(enabled=True).order_by('pk'))
        policy._approval_rules = cached
    return cached


def vdi_policies(policy):
    cached = getattr(policy, '_approval_vdi', None)
    if cached is None:
        from .models import TransientEmptinessPolicy
        cached = list(TransientEmptinessPolicy.objects.filter(enabled=True).order_by('pk'))
        policy._approval_vdi = cached
    return cached


def membership_type(evidence):
    config = evidence.get('configuration') if isinstance(evidence.get('configuration'), dict) else {}
    definition = config if 'expression' in config else (evidence.get('membership_definition') or {}).get('definition')
    if not isinstance(definition, dict) or not isinstance(definition.get('expression'), list):
        return 'unknown'
    types = config.get('group_type') or []
    types = [types] if isinstance(types, str) else types if isinstance(types, list) else []
    if any(str(value).casefold() == 'antrea' for value in types):
        return 'container'
    found = {'dynamic': False, 'static': False, 'nested': False, 'unknown': False, 'container': False}

    def visit(value):
        if isinstance(value, list):
            for child in value:
                visit(child)
            return
        if not isinstance(value, dict):
            found['unknown'] = True
            return
        kind = value.get('resource_type')
        if str(value.get('member_type', '')) in CONTAINER_MEMBER_TYPES:
            found['container'] = True
        if kind == 'Condition':
            found['dynamic'] = True
        elif kind == 'PathExpression':
            paths = value.get('paths') if isinstance(value.get('paths'), list) else []
            if any('/groups/' in str(path) for path in paths):
                found['nested'] = True
            if any('/groups/' not in str(path) for path in paths):
                found['static'] = True
        elif kind in ('IPAddressExpression', 'MACAddressExpression', 'ExternalIDExpression'):
            found['static'] = True
        elif kind == 'NestedExpression':
            visit(value.get('expressions', []))
        elif kind != 'ConjunctionOperator':
            found['unknown'] = True
    visit(definition['expression'])
    if found['container']:
        return 'container'
    if found['unknown']:
        return 'unknown'
    if definition.get('extended_expression') or found['nested'] or (found['dynamic'] and found['static']):
        return 'mixed'
    if found['dynamic']:
        return 'dynamic'
    # No criteria: an explicit (empty) membership list.
    return 'static'


def _any_scope(values):
    return not values or any(str(value).upper() == 'ANY' or str(value).endswith('/ANY') for value in values)


def applied_to(kind, evidence):
    config = evidence.get('configuration') if isinstance(evidence.get('configuration'), dict) else {}
    if category(kind) == 'policies':
        scope = config.get('scope')
        return None if scope is not None and not isinstance(scope, list) else 'any' if _any_scope(scope) else 'specific'
    rule = config.get('rule') if isinstance(config.get('rule'), dict) else None
    parent = config.get('policy') if isinstance(config.get('policy'), dict) else {}
    scope = rule.get('scope') if rule is not None else evidence.get('scope')
    if scope is not None and not isinstance(scope, list):
        return None
    if not _any_scope(scope):
        return 'specific'
    # A rule with ANY Applied To inherits the policy's Applied To.
    policy_scope = parent.get('scope')
    return 'specific' if isinstance(policy_scope, list) and not _any_scope(policy_scope) else 'any'


def rule_category(kind, evidence):
    config = evidence.get('configuration') if isinstance(evidence.get('configuration'), dict) else {}
    if category(kind) == 'policies':
        return config.get('category')
    parent = config.get('policy') if isinstance(config.get('policy'), dict) else {}
    return parent.get('category')


def rule_action(evidence):
    config = evidence.get('configuration') if isinstance(evidence.get('configuration'), dict) else {}
    rule = config.get('rule') if isinstance(config.get('rule'), dict) else {}
    return rule.get('action') or evidence.get('action')


def usage(evidence):
    if evidence.get('referenced_by'):
        return 'used'
    return 'unused' if evidence.get('usage') == 'unused_candidate' else 'used'


def vdi_matches(evidence, environment_id, policies):
    from .transient import condition_scope
    scope = evidence.get('_membership_scope') or condition_scope(evidence)
    if not scope:
        return set()
    return {p.pk for p in policies if p.tag_scope == scope and p.environment_id in (None, environment_id)}


def matches(rule, kind, evidence, environment_id=None, policy=None, ignore_kind=False):
    evidence = evidence if isinstance(evidence, dict) else {}
    scope = category(kind)
    if rule.applies_to != scope:
        return False
    if rule.finding_kinds and not ignore_kind and kind not in rule.finding_kinds:
        return False
    if scope == 'groups':
        if rule.membership_types and membership_type(evidence) not in rule.membership_types:
            return False
        if rule.usage and usage(evidence) != rule.usage:
            return False
        if rule.vdi_match:
            matched = vdi_matches(evidence, environment_id, vdi_policies(policy) if policy is not None else [])
            if rule.vdi_match == 'none' and matched:
                return False
            if rule.vdi_match == 'any' and not matched:
                return False
            if rule.vdi_match == 'selected' and not matched & {int(i) for i in rule.vdi_policy_ids if str(i).isdigit()}:
                return False
    if scope == 'rules' and rule.actions and rule_action(evidence) not in rule.actions:
        return False
    if scope in ('rules', 'policies'):
        if rule.categories and rule_category(kind, evidence) not in rule.categories:
            return False
        if rule.applied_to and applied_to(kind, evidence) != rule.applied_to:
            return False
    return True


def decide(kind, policy, evidence=None, environment_id=None, rules=None, ignore_kind=False):
    rules = active_rules(policy) if rules is None else rules
    matched = [rule for rule in rules if rule.enabled and matches(rule, kind, evidence or {}, environment_id, policy, ignore_kind)]
    if not matched:
        return {'approvals': fallback(kind, policy), 'rules': [], 'deciding': [], 'source': fallback_source(kind, policy)}
    approvals = max(rule.required_approvals for rule in matched)
    deciding = [rule for rule in matched if rule.required_approvals == approvals]
    return {'approvals': approvals, 'rules': matched, 'deciding': deciding,
            'source': 'Approval rule: ' + ', '.join(rule.name for rule in deciding)}


def required(kind, policy, evidence=None, environment_id=None):
    return decide(kind, policy, evidence, environment_id)['approvals']


def for_finding(finding, policy):
    return required(finding.kind, policy, finding.evidence, finding.environment_id)


def rule_floor(kind, policy, evidence, environment_id=None):
    """Strictest matching approval rule, or 0. Default and category changes keep their
    existing timing (assignment, reopen or saving approval settings); rules are rechecked."""
    result = decide(kind, policy, evidence, environment_id)
    return result['approvals'] if result['rules'] else 0


def finding_floor(finding, policy):
    return rule_floor(finding.kind, policy, finding.evidence, finding.environment_id)


def batch_blockers(kind, policy, evidence=None, environment_id=None):
    """Names of matching rules that require findings to be approved one at a time."""
    return [rule.name for rule in decide(kind, policy, evidence, environment_id)['rules'] if not rule.batch_approval]


def source(kind, policy, evidence=None, environment_id=None):
    return decide(kind, policy, evidence, environment_id)['source']


def execution_modes(kind, policy, evidence=None, environment_id=None, ignore_kind=False):
    """Every matching rule's execution setting applies; callers intersect them."""
    result = decide(kind, policy, evidence, environment_id, ignore_kind=ignore_kind)
    return [rule.execution_mode for rule in result['rules'] if rule.execution_mode]


def cleanup_requirement(plan, policy, environment_id=None):
    """Rule changes in a reference-cleanup plan: rules match regardless of finding type (stricter)."""
    best = 0
    for change in plan or []:
        before = change.get('before') if isinstance(change.get('before'), dict) else {}
        evidence = {'action': before.get('action'), 'scope': before.get('scope'),
                    'configuration': {'rule': before, 'policy': change.get('policy') or {}}}
        result = decide('disabled', policy, evidence, environment_id, ignore_kind=True)
        if result['rules']:
            best = max(best, result['approvals'])
    return best


def cleanup_execution_modes(plan, policy, environment_id=None):
    modes = []
    for change in plan or []:
        before = change.get('before') if isinstance(change.get('before'), dict) else {}
        evidence = {'action': before.get('action'), 'scope': before.get('scope'),
                    'configuration': {'rule': before, 'policy': change.get('policy') or {}}}
        modes += execution_modes('disabled', policy, evidence, environment_id, ignore_kind=True)
    return modes


def open_findings():
    from .models import Finding
    return (Finding.objects.exclude(workflow_state__in=['rejected', 'decommissioned'])
            .only('id', 'kind', 'path', 'name', 'environment_id', 'required_approvals', 'evidence', 'workflow_state', 'approvals'))


def preview(policy):
    from .execution_policy import mode, MODES
    rules = active_rules(policy)
    counts = {key: 0 for key in CATEGORIES}
    by_scope = {key: 0 for key in CATEGORIES}
    for rule in rules:
        by_scope[rule.applies_to] = by_scope.get(rule.applies_to, 0) + 1
    from .models import Finding
    for key, (_, kinds) in CATEGORIES.items():
        if by_scope.get(key):
            for finding in open_findings().filter(kind__in=kinds).iterator(chunk_size=500):
                counts[key] += for_finding(finding, policy) != finding.required_approvals
        else:
            counts[key] = (Finding.objects.filter(kind__in=kinds).exclude(workflow_state__in=['rejected', 'decommissioned'])
                           .exclude(required_approvals=fallback(kinds[0], policy)).count())
    result = []
    for key, (label, kinds) in CATEGORIES.items():
        effective = fallback(kinds[0], policy)
        result.append({'label': label, 'effective': 'Single approval' if effective == 1 else 'Four-eyes',
                       'source': fallback_source(kinds[0], policy), 'count': counts[key], 'rules': by_scope.get(key, 0),
                       'execution': dict(MODES)[mode(kinds[0], policy)]})
    return result


def rule_preview(policy, candidate, replace_pk=None, delete=False, limit=15):
    """Effect of adding, changing or deleting one rule on open findings; read-only."""
    current = active_rules(policy)
    proposed = [rule for rule in current if rule.pk != replace_pk]
    if not delete and candidate.enabled:
        proposed.append(candidate)
    scope_kinds = CATEGORIES[candidate.applies_to][1]
    summary = {'matched': 0, 'changed': 0, 'lowered': 0, 'raised': 0, 'reset': 0, 'overruled': 0, 'samples': []}
    for finding in open_findings().filter(kind__in=scope_kinds).select_related('environment').iterator(chunk_size=500):
        before = finding.required_approvals
        after = decide(finding.kind, policy, finding.evidence, finding.environment_id, rules=proposed)
        hit = matches(candidate, finding.kind, finding.evidence, finding.environment_id, policy)
        summary['matched'] += hit
        if hit and not delete and after['approvals'] != candidate.required_approvals:
            summary['overruled'] += 1
        if after['approvals'] == before:
            continue
        summary['changed'] += 1
        summary['lowered' if after['approvals'] < before else 'raised'] += 1
        summary['reset'] += bool(finding.approvals)
        if len(summary['samples']) < limit:
            summary['samples'].append({'name': finding.name, 'path': finding.path, 'environment': finding.environment.name,
                                       'kind': finding.kind, 'before': before, 'after': after['approvals'],
                                       'has_approvals': bool(finding.approvals), 'source': after['source']})
    return summary
