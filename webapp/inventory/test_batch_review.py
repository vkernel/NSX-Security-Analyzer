"""Batch approve/reject of similar findings and the Reviews similar-finding groups."""
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .batch_review import compare
from .models import ApprovalRule, AuditEvent, Environment, Finding
from .reviews import parse_similar, similar_key

READY = {'status': 'ready', 'coverage': {}, 'coverage_key': '', 'message': 'ok'}
STATIC = {'expression': [{'resource_type': 'IPAddressExpression', 'ip_addresses': ['10.0.0.1']}]}


@override_settings(STORAGES={'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}})
class BatchReviewTests(TestCase):
    def setUp(self):
        users = get_user_model().objects
        self.owner = users.create_user('batch-owner', is_staff=True)
        self.second = users.create_user('batch-second', is_staff=True)
        self.env = Environment.objects.create(name='Batch', slug='batch', manager='https://nsx.example')
        self.client.force_login(self.owner)
        self.patch = patch('inventory.finding_workflow.approval_readiness', return_value=READY)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def finding(self, name, owner=None, state='owner_review', required=2, evidence=None, reason='Observation period and minimum successful observations satisfied.', **extra):
        now = timezone.now()
        return Finding.objects.create(environment=self.env, kind=extra.pop('kind', 'empty_group'), path='/groups/' + name, name=name,
            owner=owner or self.owner, workflow_state=state, required_approvals=required, present=True, qualification='eligible',
            qualification_reason=reason, evidence=evidence if evidence is not None else {'configuration': STATIC, 'membership': 'empty',
            'usage': 'unused_candidate', 'referenced_by': []}, first_seen=now, last_seen=now, evaluated_at=now, **extra)

    def post(self, rows, action='approve', **extra):
        data = {'action': action, 'return_to': '/my-work/', 'selected': [f'{f.pk}:{f.revision}' for f in rows]}
        data.update(extra)
        return self.client.post(reverse('bulk-actions', args=['findings']), data)

    def test_batch_approval_records_each_finding_with_one_batch_id(self):
        rows = [self.finding('vdi-a'), self.finding('vdi-b')]
        page = self.post(rows)
        self.assertContains(page, '2 of 2 selected findings can be approved')
        self.assertContains(page, 'Shared by all 2')
        for row in rows:
            row.refresh_from_db()
            self.assertEqual(row.workflow_state, 'owner_review')
        done = self.post(rows, confirm='yes', reason='Pool groups checked', reviewed='yes')
        self.assertContains(done, '2 approved')
        batch_ids = set()
        for row in rows:
            row.refresh_from_db()
            self.assertEqual(row.workflow_state, 'second_review')
            decision = row.approvals['owner']
            self.assertEqual(decision['reason'], 'Pool groups checked')
            self.assertEqual(decision['batch']['size'], 2)
            batch_ids.add(decision['batch']['id'])
            self.assertTrue(row.events.filter(details__batch__id=decision['batch']['id']).exists())
        self.assertEqual(len(batch_ids), 1)
        audit = AuditEvent.objects.get(action='finding.batch_decision')
        self.assertEqual(audit.details['decided'], 2)
        detail = self.client.get(reverse('finding-detail', args=[self.env.pk, rows[0].pk]))
        self.assertContains(detail, 'Approved in a batch of 2 findings')

    def test_reason_and_review_confirmation_are_required(self):
        rows = [self.finding('vdi-a')]
        self.assertContains(self.post(rows, confirm='yes', reason='', reviewed='yes'), 'Provide a reason')
        self.assertContains(self.post(rows, confirm='yes', reason='ok'), 'Confirm that you reviewed the evidence')
        rows[0].refresh_from_db()
        self.assertEqual(rows[0].workflow_state, 'owner_review')

    def test_ineligible_findings_are_skipped_not_decided(self):
        dynamic = {'expression': [{'resource_type': 'Condition', 'member_type': 'VirtualMachine', 'key': 'Tag', 'value': 'vdi|a'}]}
        mine = self.finding('mine', evidence={'configuration': dynamic, 'membership': 'empty', 'usage': 'unused_candidate'})
        other = self.finding('other', owner=self.second)
        rule_blocked = self.finding('blocked', evidence={'configuration': {'expression': []}, 'membership': 'empty', 'usage': 'unused_candidate'})
        ApprovalRule.objects.create(name='Empty static', applies_to='groups', finding_kinds=['empty_group'],
                                    membership_types=['static'], usage='unused', required_approvals=2, batch_approval=False)
        page = self.post([mine, other, rule_blocked])
        self.assertContains(page, 'Only the assigned owner can make the first decision')
        self.assertContains(page, 'Approval rule Empty static requires individual review')
        self.assertContains(page, '1 of 3 selected findings can be approved')
        ApprovalRule.objects.all().delete()
        with patch('inventory.finding_workflow.approval_readiness', return_value={**READY, 'status': 'manual'}):
            self.assertContains(self.post([mine]), 'Needs independent manual verification')

    def test_changed_finding_is_skipped_at_confirmation(self):
        row = self.finding('vdi-a')
        selection = f'{row.pk}:{row.revision}'
        Finding.objects.filter(pk=row.pk).update(revision=row.revision + 1)
        response = self.client.post(reverse('bulk-actions', args=['findings']), {'action': 'approve', 'return_to': '/my-work/',
            'selected': [selection], 'confirm': 'yes', 'reason': 'ok', 'reviewed': 'yes'})
        self.assertContains(response, 'Changed since selection')
        row.refresh_from_db()
        self.assertEqual(row.workflow_state, 'owner_review')

    def test_second_approval_batch_requires_a_different_reviewer(self):
        rows = [self.finding('a'), self.finding('b')]
        self.post(rows, confirm='yes', reason='First', reviewed='yes')
        for row in rows: row.refresh_from_db()
        self.assertContains(self.post(rows), 'different reviewer than the owner')
        self.client.force_login(self.second)
        done = self.post(rows, confirm='yes', reason='Independent check', reviewed='yes')
        self.assertContains(done, '2 approved')
        for row in rows:
            row.refresh_from_db()
            self.assertEqual(row.workflow_state, 'ready')
            self.assertEqual(row.approvals['second']['batch']['size'], 2)

    def test_batch_rejection(self):
        rows = [self.finding('a'), self.finding('b')]
        done = self.post(rows, action='reject', confirm='yes', reason='Still in use by pools', reviewed='yes')
        self.assertContains(done, '2 rejected')
        for row in rows:
            row.refresh_from_db()
            self.assertEqual(row.workflow_state, 'rejected')

    def test_differences_are_highlighted(self):
        rows = [{'facts': {'Usage': 'No references found', 'References': '0'}},
                {'facts': {'Usage': 'No references found', 'References': '0'}},
                {'facts': {'Usage': 'Referenced', 'References': '2'}}]
        shared, columns = compare(rows)
        self.assertEqual(shared, [])
        self.assertEqual([c['label'] for c in columns], ['Usage', 'References'])
        self.assertEqual([cell['differs'] for cell in rows[2]['cells']], [True, True])
        self.assertEqual([cell['differs'] for cell in rows[0]['cells']], [False, False])
        page_rows = [self.finding('a'), self.finding('b', evidence={'configuration': STATIC, 'membership': 'empty', 'usage': 'referenced', 'referenced_by': ['/r1']})]
        page = self.post(page_rows)
        self.assertContains(page, 'Differences found')
        self.assertContains(page, 'batch-differs')

    def test_operators_only(self):
        viewer = get_user_model().objects.create_user('batch-viewer')
        self.client.force_login(viewer)
        self.assertEqual(self.post([self.finding('a')]).status_code, 403)


@override_settings(STORAGES={'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}})
class SimilarGroupTests(TestCase):
    VDI = 'Prolonged empty VDI group — Horizon pools: Empty in every qualifying observation.'

    def setUp(self):
        self.user = get_user_model().objects.create_user('similar-reviewer', is_staff=True)
        self.env = Environment.objects.create(name='Similar', slug='similar', manager='https://nsx.example')
        self.client.force_login(self.user)
        now = timezone.now()
        for index, reason in enumerate([self.VDI, self.VDI, self.VDI, 'Observation period satisfied.']):
            Finding.objects.create(environment=self.env, kind='empty_group', path=f'/g/{index}', name=f'grp-{index}',
                present=True, qualification='eligible', qualification_reason=reason, evidence={},
                first_seen=now, last_seen=now, evaluated_at=now)

    def test_keys(self):
        self.assertEqual(similar_key(4, 'empty_group', self.VDI), '4:empty_group:Horizon pools')
        self.assertEqual(similar_key(4, 'zero_hits', 'x'), '4:zero_hits')
        self.assertEqual(parse_similar('4:empty_group:Horizon pools')['vdi'], 'Horizon pools')
        self.assertIsNone(parse_similar('x:empty_group'))
        self.assertIsNone(parse_similar(''))

    def test_reviews_page_groups_and_filters_similar_findings(self):
        page = self.client.get(reverse('my-work'), {'queue': 'unassigned'})
        self.assertContains(page, 'Similar findings')
        self.assertContains(page, 'Prolonged empty VDI group — Horizon pools')
        key = similar_key(self.env.pk, 'empty_group', self.VDI)
        filtered = self.client.get(reverse('my-work'), {'queue': 'unassigned', 'similar': key})
        self.assertContains(filtered, 'Showing similar findings')
        for index in range(3):
            self.assertContains(filtered, f'grp-{index}')
        self.assertNotContains(filtered, 'grp-3')

    def test_finding_page_links_to_similar_findings(self):
        finding = Finding.objects.get(name='grp-0')
        page = self.client.get(reverse('finding-detail', args=[self.env.pk, finding.pk]))
        self.assertContains(page, 'Review 3 similar findings together')
