"""Members tab, live member changes, VM tag condition counts and the definition summary."""
from contextlib import contextmanager
from unittest.mock import Mock, patch
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import approval_evidence as evidence, approval_live as live
from . import membership_insight as insight
from .deletion import clean
from .models import Environment, Finding, Snapshot, SnapshotRecord

PATH = '/infra/domains/default/groups/vdi'
TAG = lambda value, operator='EQUALS': {'resource_type': 'Condition', 'member_type': 'VirtualMachine', 'key': 'Tag',
                                         'operator': operator, 'value': value}
AND = {'resource_type': 'ConjunctionOperator', 'conjunction_operator': 'AND'}
OR = {'resource_type': 'ConjunctionOperator', 'conjunction_operator': 'OR'}


def vm(name, *tags):
    return {'name': name, 'path': '/vm/' + name, 'tags': [{'scope': s, 'tag': t} for s, t in tags]}


@override_settings(STORAGES={'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}})
class MembershipInsightTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user('member-reviewer', is_staff=True)
        self.env = Environment.objects.create(name='Members', slug='members', manager='https://nsx.example')
        self.snapshot = Snapshot.objects.create(environment=self.env, generated_at=timezone.now(), report={}, summary={})
        self.ordinal = 0
        self.client.force_login(self.user)

    def record(self, view, data):
        self.ordinal += 1
        return SnapshotRecord.objects.create(snapshot=self.snapshot, ordinal=self.ordinal, view=view, name=data.get('name', 'x'),
            sort_name=data.get('name', 'x'), compact={'path': data.get('path', ''), 'name': data.get('name', 'x')}, data=data,
            columns=[], sort_values={}, search_basic='', search_evidence='')

    def group(self, expression, vms_status='complete', vm_items=None, membership='nonempty'):
        obj = {'resource_type': 'Group', 'path': PATH, 'id': 'vdi', 'unique_id': 'uid', '_create_time': 1, 'expression': expression}
        self.obj = obj
        self.record('inventory', {'name': 'vdi', 'kind': 'group', 'path': PATH, 'membership': membership, 'resolved_membership': {
            'version': 1, 'endpoints': {
                'virtual-machines': {'status': vms_status, 'items': vm_items or [], 'notes': ['Saved note.'], 'reported_count': None},
                'ip-addresses': {'status': 'not_collected', 'items': [], 'notes': []},
                'logical-switches': {'status': 'not_applicable', 'items': [], 'notes': []}}}})
        now = timezone.now()
        return Finding.objects.create(environment=self.env, snapshot=self.snapshot, kind='unused', path=PATH, name='vdi',
            present=True, qualification='eligible', first_seen=now, last_seen=now, evaluated_at=now,
            evidence={'configuration': clean(obj), 'unique_id': 'uid', 'created_at': 1, 'membership': membership, 'referenced_by': []})

    def members(self, *names):
        return [{'identity': '/vm/' + n, 'name': n, 'path': '/vm/' + n} for n in names]

    def test_saved_members_counts_tabs_and_endpoint(self):
        finding = self.group([TAG('app|orion')], vm_items=self.members(*[f'vm-{i:02}' for i in range(30)]))
        data = evidence.saved(finding)
        facts = dict(data['facts'])
        self.assertEqual(facts['Resolved member counts'], 'VMs 30 · IP addresses not collected')
        self.assertEqual(facts['Definition'], 'Dynamic · 1 condition on tags for VirtualMachine · no static members')
        keys = [s['key'] for s in data['sections']]
        self.assertIn('virtual-machines', keys)
        self.assertNotIn('logical-switches', keys)  # not applicable categories are not offered
        url = reverse('finding-members', args=[self.env.pk, finding.pk])
        first = self.client.get(url, {'section': 'virtual-machines', 'page': 1}).json()
        self.assertEqual((first['count'], len(first['items']), first['items'][0]['name']), (30, 5, 'vm-25'))
        search = self.client.get(url, {'section': 'virtual-machines', 'q': 'VM-07'}).json()
        self.assertEqual([i['name'] for i in search['items']], ['vm-07'])
        self.assertEqual(self.client.get(url, {'section': 'nonsense'}).json()['count'], 0)
        self.assertEqual(self.client.get(url, {'page': 'x'}).status_code, 400)
        page = self.client.get(reverse('finding-detail', args=[self.env.pk, finding.pk]))
        self.assertContains(page, 'data-members-url="' + url + '"')

    def test_partial_members_are_not_presented_as_a_count(self):
        finding = self.group([TAG('app|orion')], vms_status='partial', vm_items=self.members('a', 'b'))
        self.assertEqual(dict(evidence.saved(finding)['facts'])['Resolved member counts'],
                         'VMs at least 2 (partial) · IP addresses not collected')

    def test_tag_condition_counts_explain_an_empty_group(self):
        for name, tags in [('a', [('env', 'prod'), ('app', 'web')]), ('b', [('env', 'prod')]), ('c', [('app', 'web')]), ('d', [])]:
            self.record('vms', vm(name, *tags))
        finding = self.group([TAG('env|prod'), AND, TAG('app|WEB'), AND, TAG('tier|db')], membership='empty')
        result = evidence.saved(finding)['membership']['conditions']
        self.assertEqual([r['count'] for r in result['rows']], [2, 2, 0])
        self.assertEqual((result['combined'], result['vm_total']), (0, 4))
        page = self.client.get(reverse('finding-detail', args=[self.env.pk, finding.pk]))
        self.assertContains(page, 'VM tag conditions in the saved inventory')
        self.assertContains(page, 'These VMs are not group members')
        self.assertContains(page, 'No VM in the saved inventory matches this condition.')

    def test_combined_count_only_for_and_of_evaluable_tag_conditions(self):
        self.record('vms', vm('a', ('env', 'prod')))
        ok = insight.tag_conditions(self.snapshot.pk, [TAG('env|prod'), AND, TAG('|prod', 'STARTSWITH')])
        self.assertEqual(ok['combined'], 1)
        unscoped = insight.tag_conditions(self.snapshot.pk, [TAG('prod')])
        self.assertEqual(unscoped['rows'][0]['count'], 1)  # an unscoped value matches the tag in any scope
        with_or = insight.tag_conditions(self.snapshot.pk, [TAG('env|prod'), OR, TAG('env|test')])
        self.assertIsNone(with_or['combined'])
        self.assertIn('OR', with_or['combined_note'])
        odd = insight.tag_conditions(self.snapshot.pk, [TAG('env|prod', 'NOTEQUALS')])
        self.assertIsNone(odd['rows'][0]['count'])
        self.assertIsNone(odd['combined'])
        self.assertIsNone(insight.tag_conditions(self.snapshot.pk, [{'resource_type': 'IPAddressExpression', 'ip_addresses': ['10.0.0.1']}]))

    def test_missing_vm_inventory_is_unavailable_not_zero(self):
        result = insight.tag_conditions(self.snapshot.pk, [TAG('env|prod')])
        self.assertFalse(result['available'])
        self.assertIsNone(result['combined'])

    def test_definition_summary(self):
        nested = {'resource_type': 'NestedExpression', 'expressions': [TAG('a|b'), OR, TAG('c|d')]}
        evidence_of = lambda expression: {'configuration': {'expression': expression}}
        self.assertEqual(insight.summary(evidence_of([nested]), [nested]),
                         'Dynamic · 2 conditions on tags for VirtualMachine combined with OR, nested · no static members')
        static = [{'resource_type': 'IPAddressExpression', 'ip_addresses': ['10.0.0.1', '10.0.0.2']}, OR,
                  {'resource_type': 'PathExpression', 'paths': ['/a']}]
        self.assertEqual(insight.summary(evidence_of(static), static), 'Static · 2 IP addresses, 1 member path')
        self.assertEqual(insight.summary({}, []), 'Unrecognised · no membership criteria saved')

    def run_live(self, finding, rows):
        from .models import FindingLiveCheck
        FindingLiveCheck.objects.create(finding=finding, requested_by=self.user, status='queued', requested_at=timezone.now(),
                                        snapshot_id_text=str(finding.snapshot_id), revision=finding.revision, result={})
        check = live.claim()
        client = Mock(inventory_warnings=[])
        client.get.return_value = self.obj
        client.items.side_effect = lambda path: rows if path.endswith('/members/virtual-machines') else []

        @contextmanager
        def connection(env): yield client
        with patch('inventory.deletion.connection', connection), patch('inventory.collector.objects', return_value=[]), \
                patch('inventory.collector.verified_configuration_search', return_value=([self.obj], {'mode': 'all_types'})), \
                patch('inventory.collector.collect_references', return_value={PATH: []}):
            live.run(check.pk)
        check.refresh_from_db()
        return check

    def test_live_check_marks_added_and_removed_members(self):
        finding = self.group([TAG('app|orion')], vm_items=self.members('kept', 'gone'))
        check = self.run_live(finding, [{'display_name': 'kept', 'path': '/vm/kept'}, {'display_name': 'new', 'path': '/vm/new'}])
        self.assertEqual(check.result['member_diff']['virtual-machines'], {'compared': True, 'added': 1, 'removed': 1})
        listed = check.result['lists']['virtual-machines']
        self.assertEqual([(i.get('name') or i.get('display_name'), i.get('_change')) for i in listed],
                         [('gone', 'removed'), ('new', 'added'), ('kept', None)])

    def test_live_check_does_not_compare_against_a_partial_saved_list(self):
        finding = self.group([TAG('app|orion')], vms_status='partial', vm_items=self.members('kept'))
        check = self.run_live(finding, [{'display_name': 'new', 'path': '/vm/new'}])
        self.assertEqual(check.result['member_diff']['virtual-machines'], {'compared': False, 'saved_status': 'partial'})
        self.assertNotIn('_change', check.result['lists']['virtual-machines'][0])
