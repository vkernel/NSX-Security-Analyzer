"""No new hits: cumulative counters that stop increasing between full collections."""
import copy
from datetime import datetime, timedelta, timezone as dt_timezone
from unittest.mock import Mock, patch

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from .collector import counter_change, counter_values, retain_hit_history
from .finding_workflow import relevant_evidence_error
from .findings import candidates, synchronize
from .history import analyze
from .models import Environment, Finding, FindingPolicy, Snapshot
from .test_foundations import report as base_report

START = datetime(2026, 12, 1, tzinfo=dt_timezone.utc)
PATH = '/infra/domains/default/security-policies/p/rules/legacy'


def rule(hits, at, **extra):
    row = {'path': PATH, 'name': 'Legacy', 'rule_id': 7, 'policy_rule_id': 'legacy', 'unique_id': 'u-1',
           'created_at': 10, 'configuration_fingerprint': 'cfg-1', 'disabled': False,
           'hit_status': 'traffic_recorded' if hits else 'zero_hits', 'hit_count': hits,
           'statistics_checked_at': at.isoformat(),
           'statistics': [{'enforcement_point': 'ep1', 'hit_count': hits, 'packet_count': hits * 3}]}
    row.update(extra)
    return row


def collected(*rows, at, testing=False):
    return {'manager': 'nsx.example', 'generated_at': at.isoformat(), 'testing': testing, 'dfw': {'rules': list(rows)}}


def chain(*steps):
    """Run retain_hit_history over successive collections; return the last rule row."""
    previous = None
    for index, (hits, extra) in enumerate(steps):
        at = START + timedelta(hours=6 * index)
        current = collected(rule(hits, at, **extra), at=at)
        retain_hit_history(current, previous)
        previous = current
    return previous['dfw']['rules'][0]


class CounterComparisonTests(SimpleTestCase):
    def test_counter_change_is_per_enforcement_point_and_conservative(self):
        before = {'ep1': {'hit_count': 5, 'packet_count': 9}}
        self.assertEqual(counter_change(before, {'ep1': {'hit_count': 5, 'packet_count': 9}}), 'unchanged')
        self.assertEqual(counter_change(before, {'ep1': {'hit_count': 5, 'packet_count': 10}}), 'increased')
        self.assertEqual(counter_change(before, {'ep1': {'hit_count': 4, 'packet_count': 99}}), 'decreased')
        self.assertEqual(counter_change(before, {'ep2': {'hit_count': 5, 'packet_count': 9}}), 'unknown')
        self.assertEqual(counter_change(before, {'ep1': {'hit_count': 5}}), 'unknown')
        self.assertEqual(counter_change(None, before), 'unknown')
        self.assertIsNone(counter_values({'hit_status': 'unknown', 'statistics': [{'enforcement_point': 'ep1', 'hit_count': 1}]}))
        self.assertIsNone(counter_values({'hit_status': 'traffic_recorded', 'statistics': [{'enforcement_point': 'ep1', 'hit_count': -1}]}))

    def test_unchanged_counters_carry_their_start_and_last_increase(self):
        row = chain((3, {}), (5, {}), (5, {}), (5, {}))
        self.assertEqual(row['hit_trend'], 'unchanged')
        # Counters had these values since the check that first returned them.
        self.assertEqual(row['counters_unchanged_since'], (START + timedelta(hours=6)).isoformat())
        self.assertEqual(row['last_increase_observation'], {'after': START.isoformat(), 'before': (START + timedelta(hours=6)).isoformat()})

    def test_increases_resets_and_changes_are_never_unchanged(self):
        self.assertEqual(chain((5, {}), (6, {}))['hit_trend'], 'increased')
        self.assertIsNone(chain((5, {}), (6, {}))['counters_unchanged_since'])
        reset = chain((5, {}), (2, {}))
        self.assertEqual((reset['hit_trend'], reset['last_increase_observation']), ('decreased', None))
        self.assertEqual(chain((5, {}), (5, {'configuration_fingerprint': 'cfg-2'}))['hit_trend'], 'unknown')
        recreated = chain((3, {}), (5, {}), (5, {'unique_id': 'u-2'}))
        self.assertEqual((recreated['hit_trend'], recreated['last_increase_observation']), ('unknown', None))
        self.assertEqual(chain((5, {}), (5, {'hit_status': 'unknown'}))['hit_trend'], 'unknown')

    def test_repeated_checks_testing_samples_and_first_collections_are_unknown(self):
        first = collected(rule(5, START), at=START)
        retain_hit_history(first, None)
        self.assertEqual(first['dfw']['rules'][0]['hit_trend'], 'unknown')
        later = START + timedelta(hours=6)
        repeated = collected(rule(5, START), at=later)  # Same statistics timestamp: not a fresh check.
        retain_hit_history(repeated, first)
        self.assertEqual(repeated['dfw']['rules'][0]['hit_trend'], 'unknown')
        sample = collected(rule(5, later), at=later, testing=True)
        retain_hit_history(sample, first)
        self.assertEqual(sample['dfw']['rules'][0]['hit_trend'], 'unknown')

    def test_only_enabled_rules_with_traffic_and_unchanged_counters_are_candidates(self):
        stale = chain((5, {}), (5, {}))
        found = {kind: evidence for kind, path, name, evidence in candidates({'dfw': {'rules': [stale]}})}
        self.assertIn('stale_hits', found)
        self.assertEqual(found['stale_hits']['statistics'], stale['statistics'])
        for row in (chain((5, {}), (5, {'disabled': True})), chain((0, {}), (0, {})), chain((5, {}), (6, {}))):
            kinds = [kind for kind, *_ in candidates({'dfw': {'rules': [row]}})]
            self.assertNotIn('stale_hits', kinds)

    def test_approval_requires_fresh_unchanged_counters(self):
        stamp = START + timedelta(hours=6)
        row = chain((5, {}), (5, {}))
        self.assertEqual(relevant_evidence_error('stale_hits', row, None, stamp, 360), '')
        for change in ({'hit_trend': 'increased'}, {'disabled': True}, {'hit_status': 'zero_hits'},
                       {'statistics_checked_at': (stamp - timedelta(days=3)).isoformat()}):
            self.assertIn('No-new-hits approval requires', relevant_evidence_error('stale_hits', dict(row, **change), None, stamp, 360))


@override_settings(STORAGES={'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}})
class NoNewHitsFindingTests(TestCase):
    def setUp(self):
        self.env = Environment.objects.create(name='Trend', slug='trend', manager='https://nsx.example', sync_interval_minutes=1440)
        self.now = timezone.now()
        FindingPolicy.objects.create(stale_hits_days=2, minimum_observations=3)

    def collect(self, day, trend='unchanged'):
        data = base_report()
        stamp = self.now + timedelta(days=day)
        data['dfw']['rules'] = [rule(5, stamp, hit_trend=trend)]
        Snapshot.objects.create(environment=self.env, generated_at=stamp, report=data)
        synchronize(self.env.pk)

    def finding(self):
        return Finding.objects.get(environment=self.env, kind='stale_hits')

    def test_no_new_hits_qualifies_after_its_period_and_new_hits_clear_it(self):
        self.collect(0)
        self.assertEqual(self.finding().qualification, 'observing')
        self.collect(1)
        self.collect(2)
        finding = self.finding()
        self.assertEqual((finding.qualification, finding.observation_count, finding.required_days), ('eligible', 3, 2))
        self.assertEqual(finding.evidence['statistics'][0]['hit_count'], 5)
        self.collect(3, trend='increased')
        self.assertEqual(self.finding().qualification, 'cleared')

    def test_unknown_trend_is_not_a_candidate_and_restarts_nothing_into_eligibility(self):
        self.collect(0)
        self.collect(1, trend='unknown')
        self.assertEqual(self.finding().qualification, 'insufficient')


class NoNewHitsDeletionTests(SimpleTestCase):
    def test_live_counters_must_match_the_approved_counters(self):
        from . import deletion as d
        obj = {'resource_type': 'Rule', 'path': PATH, 'unique_id': 'u-1', '_create_time': 10, 'disabled': False}
        parent = {'scope': ['ANY'], 'category': 'Application', 'sequence_number': 1, 'stateful': True}
        finding = Mock(kind='stale_hits', path=PATH, evidence={
            'unique_id': 'u-1', 'created_at': 10, 'hit_status': 'traffic_recorded',
            'configuration': {'rule': d.clean(obj), 'policy': parent},
            'statistics': [{'enforcement_point': 'ep1', 'hit_count': 5, 'packet_count': 15}]})
        client = Mock(inventory_warnings=[])
        client.get.side_effect = lambda path: obj if path == PATH else parent

        def live(hits, packets=15, point='ep1'):
            return {'hit_status': 'traffic_recorded', 'hit_count': hits,
                    'statistics': [{'enforcement_point': point, 'hit_count': hits, 'packet_count': packets}]}
        with patch.object(d, 'approvals_valid'), patch.object(d.collector, 'objects', return_value=[]), \
             patch.object(d.collector, 'verified_configuration_search', return_value=([obj], {'mode': 'all_types'})), \
             patch.object(d.collector, 'rule_statistics', return_value=live(5)) as stats:
            self.assertEqual(d.validate_live(client, finding), obj)
            for value, message in ((live(6), 'new hits'), (live(5, packets=16), 'new hits'),
                                   (live(4), 'cannot be compared'), (live(5, point='ep2'), 'cannot be compared'),
                                   ({'hit_status': 'unknown', 'hit_count': None, 'statistics': []}, 'cannot be compared')):
                stats.return_value = value
                with self.assertRaisesMessage(ValidationError, message):
                    d.validate_live(client, finding)


class NoNewHitsHistoryTests(TestCase):
    def setUp(self):
        self.environment = Environment.objects.create(name='History', slug='history-trend', manager='https://nsx.example')
        self.end = timezone.now().replace(microsecond=0)

    def save(self, days, hits):
        stamp = self.end - timedelta(days=days)
        Snapshot.objects.create(environment=self.environment, generated_at=stamp,
                                report={'dfw': {'rules': [rule(hits, stamp)], 'errors': []}})

    def result(self):
        return analyze(self.environment, 7, self.end)['rows'][0]

    def test_positive_counters_that_never_rise_are_no_new_hits(self):
        for day in range(8):
            self.save(day, 500)
        row = self.result()
        self.assertEqual((row['status'], row['increases'], row['last_increase']), ('stale', 0, None))

    def test_any_rise_is_new_hits_and_resets_limit_coverage(self):
        for day in range(8):
            self.save(day, 500 if day > 2 else 501)
        row = self.result()
        self.assertEqual((row['status'], row['increases']), ('traffic', 1))
        self.assertEqual(row['last_increase'], self.end - timedelta(days=2))
        Snapshot.objects.all().delete()
        for day in range(8):
            self.save(day, 500 if day > 2 else 400)
        row = self.result()
        self.assertEqual(row['status'], 'stale_limited')
        self.assertIn('1 possible counter reset(s): counters decreased.', row['reasons'])
