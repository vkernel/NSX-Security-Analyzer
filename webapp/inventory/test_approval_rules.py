"""Attribute-based approval rules: matching, precedence, workflow effects and admin pages."""
from datetime import timedelta
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .approval_modes import (applied_to, cleanup_requirement, decide, execution_modes, membership_type, required,
                             rule_preview)
from .models import (ApprovalRule, AuditEvent, Environment, Finding, Snapshot, TransientEmptinessPolicy,
                     WorkspacePolicy)
from .test_foundations import report as base_report

STATIC = {'expression': [{'resource_type': 'IPAddressExpression', 'ip_addresses': ['10.0.0.1']}]}
DYNAMIC = {'expression': [{'resource_type': 'Condition', 'member_type': 'VirtualMachine', 'key': 'Tag',
                           'operator': 'EQUALS', 'value': 'vdi|pool-a'}]}


def group_evidence(config, **extra):
    return {'configuration': config, 'usage': 'unused_candidate', 'referenced_by': [], **extra}


def rule_evidence(action='ALLOW', category='Application', rule_scope=None, policy_scope=None):
    rule = {'action': action, 'scope': rule_scope if rule_scope is not None else ['ANY']}
    return {'action': action, 'scope': rule['scope'],
            'configuration': {'rule': rule, 'policy': {'category': category, 'scope': policy_scope or ['ANY']}}}


def make_rule(**fields):
    fields.setdefault('name', 'Rule')
    fields.setdefault('required_approvals', 1)
    return ApprovalRule(**fields)


class ClassificationTests(SimpleTestCase):
    def test_membership_types(self):
        self.assertEqual(membership_type(group_evidence(STATIC)), 'static')
        self.assertEqual(membership_type(group_evidence(DYNAMIC)), 'dynamic')
        self.assertEqual(membership_type(group_evidence({'expression': []})), 'static')
        nested = {'expression': [{'resource_type': 'PathExpression', 'paths': ['/infra/domains/default/groups/x']}]}
        self.assertEqual(membership_type(group_evidence(nested)), 'mixed')
        both = {'expression': STATIC['expression'] + [{'resource_type': 'ConjunctionOperator', 'conjunction_operator': 'OR'}] + DYNAMIC['expression']}
        self.assertEqual(membership_type(group_evidence(both)), 'mixed')
        self.assertEqual(membership_type(group_evidence({'expression': [], 'group_type': ['ANTREA']})), 'container')
        pods = {'expression': [{'resource_type': 'Condition', 'member_type': 'Pod', 'key': 'Tag', 'value': 'a|b'}]}
        self.assertEqual(membership_type(group_evidence(pods)), 'container')
        self.assertEqual(membership_type(group_evidence({'expression': [{'resource_type': 'IdentityGroupExpression'}]})), 'unknown')
        self.assertEqual(membership_type({}), 'unknown')
        # Older evidence without the full configuration falls back to the saved definition.
        self.assertEqual(membership_type({'membership_definition': {'definition': DYNAMIC}}), 'dynamic')

    def test_applied_to_inherits_policy_scope(self):
        self.assertEqual(applied_to('zero_hits', rule_evidence()), 'any')
        self.assertEqual(applied_to('zero_hits', rule_evidence(policy_scope=['/infra/domains/default/groups/web'])), 'specific')
        self.assertEqual(applied_to('zero_hits', rule_evidence(rule_scope=['/infra/domains/default/groups/web'])), 'specific')
        self.assertEqual(applied_to('empty_policy', {'configuration': {'scope': ['ANY']}}), 'any')


class MatchingTests(TestCase):
    def setUp(self):
        self.env = Environment.objects.create(name='Rules', slug='rules', manager='https://nsx.example')
        self.settings = WorkspacePolicy(required_approvals=2, groups_approvals=2)

    def decide(self, kind, evidence, *rules):
        self.settings._approval_rules = list(rules)
        return decide(kind, self.settings, evidence, self.env.pk)

    def test_rules_override_category_and_strictest_wins(self):
        lenient = make_rule(name='Static unused', applies_to='groups', membership_types=['static'], usage='unused')
        self.assertEqual(self.decide('unused', group_evidence(STATIC), lenient)['approvals'], 1)
        self.assertEqual(self.decide('unused', group_evidence(DYNAMIC), lenient)['approvals'], 2)
        strict = make_rule(name='Any group', applies_to='groups', required_approvals=2)
        result = self.decide('unused', group_evidence(STATIC), lenient, strict)
        self.assertEqual(result['approvals'], 2)
        self.assertEqual(result['source'], 'Approval rule: Any group')
        lenient.enabled = False
        self.assertEqual(self.decide('unused', group_evidence(STATIC), lenient)['source'], 'Groups (including VDI) override')

    def test_unknown_usage_counts_as_used_and_kinds_filter(self):
        unused = make_rule(applies_to='groups', usage='unused')
        used = make_rule(applies_to='groups', usage='used', required_approvals=2)
        self.settings.groups_approvals = 1
        self.assertEqual(self.decide('empty_group', group_evidence(STATIC, usage='unknown'), unused)['approvals'], 1)
        self.assertFalse(self.decide('empty_group', group_evidence(STATIC, usage='unknown'), unused)['rules'])
        self.assertTrue(self.decide('empty_group', group_evidence(STATIC, usage='unknown'), used)['rules'])
        self.assertTrue(self.decide('empty_group', group_evidence(STATIC, referenced_by=['/r']), used)['rules'])
        kinds = make_rule(applies_to='groups', finding_kinds=['empty_group'])
        self.assertFalse(self.decide('unused', group_evidence(STATIC), kinds)['rules'])
        self.assertTrue(self.decide('empty_group', group_evidence(STATIC), kinds)['rules'])
        self.assertFalse(self.decide('zero_hits', rule_evidence(), kinds)['rules'])

    def test_vdi_conditions(self):
        pool = TransientEmptinessPolicy.objects.create(name='Pools', tag_scope='vdi', reason='VDI')
        other = TransientEmptinessPolicy.objects.create(name='Other', tag_scope='other', reason='x')
        scoped = TransientEmptinessPolicy.objects.create(name='Elsewhere', tag_scope='vdi', reason='x',
            environment=Environment.objects.create(name='B', slug='b', manager='https://b.example'))
        any_vdi = make_rule(applies_to='groups', vdi_match='any')
        selected = make_rule(applies_to='groups', vdi_match='selected', vdi_policy_ids=[pool.pk])
        wrong = make_rule(applies_to='groups', vdi_match='selected', vdi_policy_ids=[other.pk, scoped.pk])
        none = make_rule(applies_to='groups', vdi_match='none')
        evidence = group_evidence(DYNAMIC)
        self.assertTrue(self.decide('empty_group', evidence, any_vdi)['rules'])
        self.assertTrue(self.decide('empty_group', evidence, selected)['rules'])
        self.assertFalse(self.decide('empty_group', evidence, wrong)['rules'])
        self.assertFalse(self.decide('empty_group', evidence, none)['rules'])
        self.assertTrue(self.decide('empty_group', group_evidence(STATIC), none)['rules'])
        # A deleted policy never broadens a "selected" rule.
        pool.delete()
        self.settings._approval_vdi = None
        self.assertFalse(self.decide('empty_group', evidence, selected)['rules'])

    def test_firewall_conditions_and_missing_values(self):
        drop = make_rule(name='Blocking', applies_to='rules', actions=['DROP', 'REJECT'], required_approvals=2)
        app = make_rule(name='App disabled', applies_to='rules', finding_kinds=['disabled'], categories=['Application'])
        whole = make_rule(name='Whole DFW', applies_to='rules', applied_to='any', required_approvals=2)
        self.settings.required_approvals = 2
        self.assertEqual(self.decide('disabled', rule_evidence(), app)['approvals'], 1)
        self.assertEqual(self.decide('disabled', rule_evidence('DROP'), app, drop)['approvals'], 2)
        self.assertEqual(self.decide('disabled', rule_evidence(category='Emergency'), app)['source'], 'Workspace default')
        self.assertTrue(self.decide('zero_hits', rule_evidence(), whole)['rules'])
        self.assertFalse(self.decide('zero_hits', rule_evidence(policy_scope=['/g']), whole)['rules'])
        # Missing attributes never match a condition.
        self.assertFalse(self.decide('disabled', {}, app)['rules'])
        policy_rule = make_rule(applies_to='policies', categories=['Application'])
        self.assertTrue(self.decide('empty_policy', {'configuration': {'category': 'Application'}}, policy_rule)['rules'])
        self.assertFalse(self.decide('zero_hits', rule_evidence(), policy_rule)['rules'])

    def test_execution_modes_and_cleanup_requirement(self):
        rule = make_rule(applies_to='rules', actions=['DROP'], required_approvals=2, execution_mode='approvers')
        self.settings._approval_rules = [rule]
        self.assertEqual(execution_modes('zero_hits', self.settings, rule_evidence('DROP')), ['approvers'])
        self.assertEqual(execution_modes('zero_hits', self.settings, rule_evidence('ALLOW')), [])
        plan = [{'before': {'action': 'DROP', 'scope': ['ANY']}, 'policy': {'category': 'Application'}}]
        self.assertEqual(cleanup_requirement(plan, self.settings), 2)
        self.assertEqual(cleanup_requirement([{'before': {'action': 'ALLOW'}, 'policy': {}}], self.settings), 0)


@override_settings(STORAGES={'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}})
class WorkflowTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser('rules-admin', password='test-only')
        self.env = Environment.objects.create(name='Flow', slug='flow', manager='https://nsx.example')
        self.now = timezone.now()
        WorkspacePolicy.objects.create(pk=1, required_approvals=2)

    def finding(self, kind='unused', evidence=None, **fields):
        fields.setdefault('workflow_state', 'unassigned')
        return Finding.objects.create(environment=self.env, kind=kind, path='/' + kind + str(Finding.objects.count()), name=kind,
            evidence=evidence if evidence is not None else group_evidence(STATIC), first_seen=self.now, last_seen=self.now,
            evaluated_at=self.now, **fields)

    def collect(self, config, day=0):
        data = base_report()
        data['objects'][0]['configuration'] = config
        Snapshot.objects.create(environment=self.env, generated_at=self.now + timedelta(days=day), report=data)
        from .findings import synchronize
        synchronize(self.env.pk)
        return Finding.objects.get(environment=self.env, kind='unused')

    def test_collection_uses_rules_and_follows_evidence_until_a_decision(self):
        ApprovalRule.objects.create(name='Static', applies_to='groups', membership_types=['static'], required_approvals=1)
        finding = self.collect(STATIC)
        self.assertEqual(finding.required_approvals, 1)
        finding = self.collect(DYNAMIC, day=1)
        self.assertEqual(finding.required_approvals, 2)

    def test_ready_finding_restarts_when_rules_become_stricter_at_collection(self):
        finding = self.collect(STATIC)
        finding.required_approvals = 1
        finding.owner = self.admin
        finding.workflow_state = 'ready'
        finding.approvals = {'owner': {'actor_id': str(self.admin.pk)}}
        finding.save()
        ApprovalRule.objects.create(name='Strict', applies_to='groups', required_approvals=2)
        WorkspacePolicy.objects.filter(pk=1).update(groups_approvals=1)
        finding = self.collect(STATIC, day=1)
        self.assertEqual(finding.required_approvals, 2)
        self.assertEqual(finding.workflow_state, 'owner_review')
        self.assertEqual(finding.approvals, {})
        self.assertTrue(finding.events.filter(details__action='approval_invalidated').exists())

    def test_deletion_check_blocks_outdated_single_approval(self):
        from .deletion import approvals_valid
        finding = self.finding(owner=self.admin, workflow_state='ready', required_approvals=1,
                               approvals={'owner': {'actor_id': str(self.admin.pk)}})
        ApprovalRule.objects.create(name='Strict', applies_to='groups', required_approvals=2)
        from unittest.mock import patch
        with patch('inventory.deletion.approval_readiness', return_value={'status': 'ready'}), \
                self.assertRaisesMessage(ValidationError, 'Current approval rules require four-eyes'):
            approvals_valid(finding)

    def test_first_approval_records_stricter_current_requirement(self):
        from unittest.mock import patch
        from .finding_workflow import decide as review_decide
        finding = self.finding(owner=self.admin, workflow_state='owner_review', required_approvals=1)
        ApprovalRule.objects.create(name='Strict', applies_to='groups', required_approvals=2)
        with patch('inventory.finding_workflow.approval_readiness', return_value={'status': 'ready', 'coverage': {}, 'coverage_key': ''}):
            review_decide(finding, self.admin, 'approve', 'Checked')
        finding.refresh_from_db()
        self.assertEqual((finding.required_approvals, finding.workflow_state), (2, 'second_review'))

    def test_preview_counts_without_saving(self):
        self.finding(required_approvals=2, owner=self.admin, workflow_state='second_review',
                     approvals={'owner': {'actor_id': str(self.admin.pk)}})
        self.finding(evidence=group_evidence(DYNAMIC), required_approvals=2)
        settings = WorkspacePolicy.objects.get(pk=1)
        summary = rule_preview(settings, make_rule(name='Static', applies_to='groups', membership_types=['static']))
        self.assertEqual((summary['matched'], summary['changed'], summary['lowered'], summary['reset']), (1, 1, 1, 1))
        self.assertEqual(summary['samples'][0]['after'], 1)
        self.assertFalse(ApprovalRule.objects.exists())


@override_settings(STORAGES={'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}})
class AdminPageTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser('rules-page-admin', password='test-only')
        self.env = Environment.objects.create(name='Page', slug='page', manager='https://nsx.example')
        now = timezone.now()
        self.row = Finding.objects.create(environment=self.env, kind='unused', path='/g', name='grp-static',
            evidence=group_evidence(STATIC), owner=self.admin, workflow_state='second_review', required_approvals=2,
            approvals={'owner': {'actor_id': str(self.admin.pk)}}, first_seen=now, last_seen=now, evaluated_at=now)
        self.client.force_login(self.admin)

    def payload(self, **extra):
        data = {'name': 'Static groups', 'enabled': 'on', 'applies_to': 'groups', 'membership_types': ['static'],
                'required_approvals': 1, 'execution_mode': '', 'usage': '', 'vdi_match': '', 'applied_to': ''}
        data.update(extra)
        return data

    def test_preview_then_save_then_delete(self):
        url = reverse('approval-rule-new')
        response = self.client.post(url, self.payload(action='preview'))
        self.assertContains(response, 'Preview changes')
        self.assertContains(response, 'grp-static')
        self.assertFalse(ApprovalRule.objects.exists())
        self.assertEqual(self.client.post(url, self.payload(action='save')).status_code, 302)
        rule = ApprovalRule.objects.get()
        self.assertEqual(rule.updated_by, self.admin)
        self.row.refresh_from_db()
        self.assertEqual((self.row.required_approvals, self.row.approvals, self.row.workflow_state), (1, {}, 'owner_review'))
        self.assertTrue(AuditEvent.objects.filter(action='approvalrule.created').exists())
        listing = self.client.get(reverse('review-approvals'))
        self.assertContains(listing, 'Static groups')
        self.assertContains(listing, 'Membership: Static')
        detail = self.client.get(reverse('finding-detail', args=[self.env.pk, self.row.pk]))
        self.assertContains(detail, 'Approval rule:')
        self.assertContains(detail, reverse('approval-rule', args=[rule.pk]))
        edit = reverse('approval-rule', args=[rule.pk])
        self.assertContains(self.client.post(edit, {'action': 'delete-preview'}), 'Preview: delete this rule')
        self.assertTrue(ApprovalRule.objects.exists())
        self.assertEqual(self.client.post(edit, {'action': 'delete'}).status_code, 302)
        self.assertFalse(ApprovalRule.objects.exists())
        self.row.refresh_from_db()
        self.assertEqual(self.row.required_approvals, 2)
        self.assertTrue(AuditEvent.objects.filter(action='approvalrule.deleted').exists())

    def test_conditions_must_fit_the_object_type(self):
        response = self.client.post(reverse('approval-rule-new'), self.payload(applies_to='rules', action='save'))
        self.assertContains(response, 'This condition does not apply to the selected object type')
        response = self.client.post(reverse('approval-rule-new'), self.payload(finding_kinds=['zero_hits'], action='save'))
        self.assertContains(response, 'Choose finding types for groups only')
        response = self.client.post(reverse('approval-rule-new'), self.payload(vdi_match='selected', action='save'))
        self.assertContains(response, 'Select at least one VDI policy')
        self.assertFalse(ApprovalRule.objects.exists())

    def test_administrator_only(self):
        operator = get_user_model().objects.create_user('rules-operator', is_staff=True)
        self.client.force_login(operator)
        self.assertEqual(self.client.get(reverse('approval-rule-new')).status_code, 403)
        self.assertEqual(self.client.post(reverse('approval-rule-new'), self.payload(action='save')).status_code, 403)
        self.assertFalse(ApprovalRule.objects.exists())
