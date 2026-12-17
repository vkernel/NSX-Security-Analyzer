"""Antrea/Kubernetes groups: pods are members; an empty pod list never establishes emptiness."""
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from .collector import AuditError, CONTAINER_NOTE, container_group
from .group_memberships import read
from .member_collection_budget import DetailBudget
from .models import Environment, Snapshot, SnapshotRecord
from .resolved_membership import ANTREA_NOT_APPLICABLE, POD_EMPTY_NOTE, collect
from .snapshot_index import columns

GROUP = '/infra/domains/default/groups/sz-k8s'
POD = {'resource_type': 'ContainerPod', 'display_name': 'portal-web-0', 'external_id': 'pod-0',
       'namespace': 'portal', 'container_cluster_id': 'cluster-1', 'unexpected': {'nested': True}}


def antrea(**extra):
    return dict({'path': GROUP, 'group_type': ['ANTREA'], 'expression': [
        {'resource_type': 'Condition', 'member_type': 'Pod', 'key': 'Tag', 'operator': 'EQUALS', 'value': 'app|portal'}]}, **extra)


class FakeNSX:
    def __init__(self, pods=(), status=None):
        self.pods, self.status, self.calls = list(pods), status, []

    def get(self, path, params=None):
        endpoint = path.rsplit('/members/', 1)[1]
        self.calls.append(endpoint)
        if endpoint == 'pods' and self.status:
            error = AuditError('pods unavailable')
            error.status_code = self.status
            raise error
        rows = self.pods if endpoint == 'pods' else []
        return {'results': rows, 'result_count': len(rows)}


def gather(client, group):
    return collect(client, group, budget=DetailBudget().group(group['path']))['endpoints']


class ContainerGroupTests(SimpleTestCase):
    def test_detects_antrea_groups_and_kubernetes_member_types_only(self):
        self.assertEqual(container_group(antrea()), 'antrea')
        self.assertEqual(container_group({'group_type': 'Antrea', 'expression': []}), 'antrea')
        nested = {'expression': [{'resource_type': 'NestedExpression', 'expressions': [
            {'resource_type': 'Condition', 'member_type': 'KubernetesNamespace', 'key': 'Name', 'operator': 'EQUALS', 'value': 'x'}]}]}
        self.assertEqual(container_group(nested), 'kubernetes')
        vm = {'expression': [{'resource_type': 'Condition', 'member_type': 'VirtualMachine', 'key': 'Tag', 'operator': 'EQUALS', 'value': 'x'}]}
        self.assertIsNone(container_group(vm))
        self.assertIsNone(container_group({'group_type': ['IPAddress'], 'expression': []}))

    def test_antrea_groups_read_pods_and_mark_vm_and_network_lists_not_applicable(self):
        client = FakeNSX([POD])
        endpoints = gather(client, antrea())
        self.assertEqual(client.calls, ['ip-addresses', 'pods'])
        self.assertEqual(endpoints['pods']['status'], 'complete')
        self.assertEqual(endpoints['pods']['items'], [{'resource_type': 'ContainerPod', 'display_name': 'portal-web-0',
            'external_id': 'pod-0', 'namespace': 'portal', 'container_cluster_id': 'cluster-1',
            'identity': 'pod-0', 'name': 'portal-web-0'}])
        for endpoint in ('virtual-machines', 'logical-ports', 'logical-switches'):
            self.assertEqual(endpoints[endpoint]['status'], 'not_applicable')
            self.assertEqual(endpoints[endpoint]['notes'], [ANTREA_NOT_APPLICABLE])

    def test_empty_pod_list_is_explained_and_unsupported_managers_are_not_supported(self):
        self.assertEqual(gather(FakeNSX(), antrea())['pods']['notes'], [POD_EMPTY_NOTE])
        missing = gather(FakeNSX(status=404), antrea())['pods']
        self.assertEqual(missing['status'], 'not_supported')
        self.assertIn('This NSX Manager does not provide pod member lists for groups.', missing['notes'])
        denied = gather(FakeNSX(status=403), antrea())['pods']
        self.assertEqual(denied['status'], 'unavailable')

    def test_ordinary_groups_do_not_request_pods(self):
        client = FakeNSX([POD])
        group = {'path': GROUP, 'expression': [{'resource_type': 'Condition', 'member_type': 'VirtualMachine',
                                                'key': 'Tag', 'operator': 'EQUALS', 'value': 'x'}]}
        self.assertNotIn('pods', gather(client, group))
        self.assertNotIn('pods', client.calls)

    def test_list_columns_name_the_container_type_and_membership(self):
        row = {'name': 'SZ', 'path': GROUP, 'kind': 'group', 'inventory_type': 'Group', 'usage': 'referenced',
               'membership': 'not_supported', 'container_membership': 'antrea'}
        values = columns('inventory', row, include_evidence=False)
        self.assertEqual(values[1], 'Group (Antrea)')
        self.assertTrue(values[3].startswith('Container membership not checked'))
        self.assertTrue(columns('inventory', dict(row, membership='nonempty'), False)[3].startswith('Has members'))
        self.assertTrue(columns('inventory', dict(row, container_membership=None, membership='not_supported'), False)[3].startswith('Not checked'))


class SavedPodMembersTests(TestCase):
    def test_saved_pods_are_readable_as_a_member_category(self):
        env = Environment.objects.create(name='Pods', slug='pods', manager='https://offline.invalid')
        snapshot = Snapshot.objects.create(environment=env, generated_at=timezone.now(), report={})
        evidence = {'version': 1, 'checked_at': 'now', 'endpoints': gather(FakeNSX([POD]), antrea())}
        SnapshotRecord.objects.create(snapshot=snapshot, ordinal=1, view='inventory', name='SZ', sort_name='SZ',
            compact={'path': GROUP}, data={'kind': 'group', 'path': GROUP, 'resolved_membership': evidence},
            columns=[], sort_values={})
        result = read(snapshot.pk, GROUP, 'pods')
        self.assertEqual(result['status'], 'complete')
        self.assertEqual([item['name'] for item in result['items']], ['portal-web-0'])
        self.assertEqual(read(snapshot.pk, GROUP, 'virtual-machines')['status'], 'not_applicable')
        with self.assertRaises(ValueError):
            read(snapshot.pk, GROUP, 'namespaces')


def documented_page(*namespaces, cluster_id='cluster-uuid-1', cluster_name='k8s-prd'):
    """NSX documents results[] -> cluster[] -> namespaces[] -> pods[] {display_name, id, path}."""
    return {'cluster': [{'cluster_id': cluster_id, 'cluster_name': cluster_name, 'namespaces': [
        {'id': name, 'display_name': name, 'pods': pods} for name, pods in namespaces]}]}


class NestedPodResponseTests(SimpleTestCase):
    """Regression: nested cluster records were parsed as pods ('Member has no stable identity')."""

    def test_documented_nested_pages_are_flattened_with_namespace_and_cluster(self):
        page = documented_page(('shop', [{'id': 'web-0', 'display_name': 'web-0'}, {'id': 'web-1', 'display_name': 'web-1'}]),
                               ('batch', [{'id': 'web-0', 'display_name': 'web-0'}]))
        pods = gather(FakeNSX([page]), antrea())['pods']
        self.assertEqual(pods['status'], 'complete')
        self.assertIsNone(pods['reported_count'])  # result_count counts cluster records, not pods.
        self.assertEqual([(row['name'], row['namespace_name'], row['cluster_name'], row['identity']) for row in pods['items']], [
            ('web-0', 'batch', 'k8s-prd', 'cluster-uuid-1/batch/web-0'),
            ('web-0', 'shop', 'k8s-prd', 'cluster-uuid-1/shop/web-0'),
            ('web-1', 'shop', 'k8s-prd', 'cluster-uuid-1/shop/web-1')])

    def test_example_shape_and_pod_paths_are_accepted(self):
        page = {'cluster_id': 'c-1', 'pods': [{'id': 'p-1', 'display_name': 'api-0', 'path': '/infra/pods/p-1'}]}
        [row] = gather(FakeNSX([page]), antrea())['pods']['items']
        self.assertEqual((row['identity'], row['name'], row['cluster_id']), ('/infra/pods/p-1', 'api-0', 'c-1'))

    def test_clusters_without_pods_are_empty_not_members(self):
        from .collector import membership
        page = documented_page(('shop', []))
        pods = gather(FakeNSX([page]), antrea())['pods']
        self.assertEqual((pods['status'], pods['items'], pods['notes']), ('complete', [], [POD_EMPTY_NOTE]))
        self.assertEqual(membership(FakeNSX([page]), antrea())[0], 'not_supported')
        self.assertEqual(membership(FakeNSX([documented_page(('shop', [{'id': 'web-0'}]))]), antrea())[0], 'nonempty')

    def test_malformed_nested_records_fail_visibly(self):
        for page in ({'cluster': [{'namespaces': [{'id': 'shop', 'pods': [{}]}]}]},
                     {'cluster': [{'namespaces': 'shop'}]}):
            pods = gather(FakeNSX([page]), antrea())['pods']
            self.assertEqual(pods['status'], 'unavailable')
            self.assertTrue(pods['notes'][0].startswith('Membership read failed: '))


class ContainerMembershipDecisionTests(SimpleTestCase):
    def test_pods_prove_membership_but_empty_or_missing_pod_lists_never_prove_emptiness(self):
        from .collector import membership
        self.assertEqual(membership(FakeNSX([POD]), antrea()), ('nonempty', ['Resolved members found: pods']))
        for client in (FakeNSX(), FakeNSX(status=404), FakeNSX(status=403)):
            state, notes = membership(client, antrea())
            self.assertEqual(state, 'not_supported')
            self.assertIn('Membership not assessed as empty.', notes)
        ordinary = FakeNSX([POD])
        group = {'path': GROUP, 'expression': [{'resource_type': 'Condition', 'member_type': 'VirtualMachine',
                                                'key': 'Tag', 'operator': 'EQUALS', 'value': 'x'}]}
        self.assertEqual(membership(ordinary, group)[0], 'empty')
        self.assertNotIn('pods', ordinary.calls)
