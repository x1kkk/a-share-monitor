"""Fund rankings and their restart-safe close cache (no network)."""
import copy
import json
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from config import SHANGHAI
from fetcher import demo_seed
from fund_flow import FundFlowService, build_top20, valid_snapshot


NOW = datetime(2026, 12, 1, 10, tzinfo=SHANGHAI)


def quote(code='600000', flow=1e8, **fields):
    return replace(demo_seed()[0], code=code, name='测试股票', main_inflow=flow,
                   amount=2e8, volume=10000, **fields)


class FundFlowAggregationChecks(unittest.TestCase):
    def test_pure_main_board_st_and_inactive_filters(self):
        good = [quote('600000'), quote('000001', -1e8)]
        bad = [quote(code) for code in ('300001', '301001', '688001', '800001',
                                       '400001', '920001', '60000', '60abcd')]
        bad += [replace(quote(), code=f'6000{i:02}', name=name)
                for i, name in enumerate(('ST测试', '*ST测试', 'st测试', '*sT测试'))]
        bad += [replace(quote(), **fields) for fields in (
            {'main_inflow': None}, {'main_inflow': 0}, {'main_inflow': float('nan')},
            {'main_inflow': float('inf')}, {'amount': 0}, {'amount': -1},
            {'volume': 0}, {'volume': -1}, {'volume': None}, {'amount': float('nan')})]
        result = build_top20(good + bad, NOW)
        self.assertEqual([r['code'] for r in result['inflow_top20']], ['600000'])
        self.assertEqual([r['code'] for r in result['outflow_top20']], ['000001'])
        self.assertEqual(result['meta']['eligible_count'], 2)

    def test_top20_ties_totals_and_each_board_uses_own_leader(self):
        incoming = [quote(f'600{i:03}', (i + 1) * 1e7) for i in range(24)]
        outgoing = [quote(f'000{i:03}', -(i + 1) * 2e7) for i in range(24)]
        incoming += [replace(quote('601001', 24e7), amount=3e8),
                     replace(quote('601000', 24e7), amount=3e8)]
        outgoing += [replace(quote('001001', -48e7), amount=4e8),
                     replace(quote('001000', -48e7), amount=4e8)]
        result = build_top20(incoming + outgoing, NOW, revision=17)
        first, second = result['inflow_top20'], result['outflow_top20']
        self.assertEqual((len(first), len(second)), (20, 20))
        self.assertEqual([r['code'] for r in first[:3]], ['601000', '601001', '600023'])
        self.assertEqual([r['code'] for r in second[:3]], ['001000', '001001', '000023'])
        self.assertEqual([r['rank'] for r in first], list(range(1, 21)))
        summary = result['summary']
        self.assertEqual(summary['inflow_total'], sum(r['main_inflow'] for r in first))
        self.assertEqual(summary['outflow_total'], sum(r['main_inflow'] for r in second))
        self.assertEqual(summary['net_diff'], summary['inflow_total'] + summary['outflow_total'])
        self.assertEqual(summary['dual_gross'], summary['inflow_total'] - summary['outflow_total'])
        self.assertEqual(summary['inflow_share_pct'] + summary['outflow_share_pct'], 100.0)
        for rows in (first, second):
            self.assertEqual(rows[0]['bar_ratio'], 1.0)
            for row in rows:
                self.assertEqual(row['bar_ratio'], abs(row['main_inflow'] / rows[0]['main_inflow']))
        self.assertEqual(result['meta']['revision'], 17)

    def test_nulls_industry_fallback_and_estimate_scope_are_explicit(self):
        rows = [quote(f'600{i:03}', i + 1, flow_source='snapshot_estimate', industry='通信设备')
                for i in range(21)]
        rows[-1] = replace(rows[-1], price=None, pct=None, industry='')
        result = build_top20(rows, NOW, industries={'600019': {'industry': '元件'}})
        self.assertEqual(result['meta']['estimated_count'], 21)
        self.assertEqual(result['meta']['ranked_estimated_count'], 20)
        self.assertIn('不是逐笔', result['meta']['flow_note'])
        first, second, third = result['inflow_top20'][:3]
        self.assertIsNone(first['industry'])
        self.assertIsNone(first['price'])
        self.assertIsNone(first['change_pct'])
        self.assertEqual(second['industry'], '元件')
        self.assertEqual(third['industry'], '通信设备')
        self.assertTrue(valid_snapshot(result))

    def test_empty_and_one_sided_ratios(self):
        empty = build_top20([], NOW)
        self.assertEqual(empty['summary']['dual_gross'], 0)
        self.assertIsNone(empty['summary']['inflow_share_pct'])
        self.assertIsNone(empty['summary']['outflow_share_pct'])
        self.assertEqual(build_top20([quote()], NOW)['summary']['inflow_share_pct'], 100.0)
        self.assertEqual(build_top20([quote(flow=-1)], NOW)['summary']['outflow_share_pct'], 100.0)


class FundFlowPersistenceChecks(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'fund_flow_cache.json'
        self.service = FundFlowService(self.path)
        self.close = NOW.replace(hour=15)

    def assert_restored(self, actual, previous):
        self.assertGreater(actual['meta']['revision'], previous['meta']['revision'])
        self.assertEqual({**actual, 'meta': {**actual['meta'], 'revision': previous['meta']['revision']}},
                         previous)

    def test_verified_close_atomic_save_restart_and_revision(self):
        with patch('pre_market.os.fsync', wraps=__import__('os').fsync) as sync:
            result = self.service.update([quote(), quote('000001', -5e7)], self.close, phase='closed')
        sync.assert_called_once()
        self.assertEqual(result['meta']['as_of'], '2026-12-01T15:00:00+08:00')
        saved = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual(saved['snapshot'], result)
        self.assertEqual(saved['latest_closed'], result)
        self.assertEqual(list(self.path.parent.glob('.market-*.tmp')), [])
        restored = FundFlowService(self.path)
        self.assert_restored(restored.read(), result)
        next_day = self.close + timedelta(days=1)
        updated = restored.update([quote(flow=3e8)], next_day.replace(hour=10))
        self.assertGreater(updated['meta']['revision'], result['meta']['revision'])

    def test_failed_replace_preserves_prior_disk_and_new_in_memory(self):
        old = self.service.update([quote()], self.close, phase='closed')
        old_disk = self.path.read_bytes()
        with patch('pre_market.os.replace', side_effect=OSError('disk unavailable')):
            with self.assertLogs('fund_flow', level='ERROR'):
                new = self.service.update([quote(flow=2e8)], self.close, phase='closed')
        self.assertEqual(self.path.read_bytes(), old_disk)
        self.assertEqual(new['summary']['inflow_total'], 2e8)
        self.assertGreater(new['meta']['revision'], old['meta']['revision'])
        self.assertEqual(list(self.path.parent.glob('.market-*.tmp')), [])
        self.assertTrue(self.service.dirty)
        with patch('fund_flow.save_json') as save:
            self.service.retry_persist()
            save.assert_not_called()
        with patch('fund_flow.time.monotonic', return_value=self.service.save_at + 1):
            self.service.retry_persist()
        self.assertFalse(self.service.dirty)
        self.assertEqual(json.loads(self.path.read_text(encoding='utf-8'))['snapshot'], new)

    def test_periodic_live_save_does_not_destroy_last_close(self):
        closing = self.service.update([quote(flow=1e8)], self.close, phase='closed')
        next_open = NOW + timedelta(days=1)
        with patch('fund_flow.time.monotonic', return_value=self.service.save_at + 1):
            live = self.service.update([quote(flow=2e8)], next_open)
        saved = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual(saved['latest_closed'], closing)
        self.assertEqual(saved['snapshot'], live)
        with patch('fund_flow.datetime') as clock:
            clock.now.return_value = next_open.replace(hour=8)
            clock.fromisoformat.side_effect = datetime.fromisoformat
            restored = FundFlowService(self.path)
        self.assertEqual(restored.snapshot['meta']['phase'], 'closed')
        self.assertEqual(restored.snapshot['summary']['inflow_total'], 1e8)
        self.assertGreater(restored.snapshot['meta']['revision'], live['meta']['revision'])

    def test_live_restart_retains_real_timestamp_and_marks_waiting(self):
        live = self.service.update([quote()], NOW)
        with patch('fund_flow.datetime') as clock:
            clock.now.return_value = NOW + timedelta(minutes=1)
            clock.fromisoformat.side_effect = datetime.fromisoformat
            restored = FundFlowService(self.path)
        self.assertEqual(restored.snapshot['meta']['as_of'], live['meta']['as_of'])
        self.assertEqual(restored.snapshot['meta']['phase'], 'waiting')
        self.assertTrue(restored.snapshot['meta']['is_stale'])
        self.assertGreater(restored.snapshot['meta']['revision'], live['meta']['revision'])

    def test_mock_mode_neither_loads_nor_writes_real_cache(self):
        real = self.service.update([quote()], self.close, phase='closed')
        disk = self.path.read_bytes()
        mock = FundFlowService(self.path, mock_mode=True)
        self.assertIsNone(mock.snapshot['meta']['as_of'])
        self.assertEqual(mock.snapshot['meta']['mode'], 'mock')
        mock.update([quote(flow=-1e8)], NOW)
        self.assertEqual(self.path.read_bytes(), disk)
        self.assert_restored(FundFlowService(self.path).snapshot, real)

    def test_corrupt_cache_and_wrong_mode_are_ignored(self):
        good = self.service.update([quote()], self.close, phase='closed')
        invalids = ['{broken', 'null', '[]', json.dumps({'version': 1, 'snapshot': {}})]
        for mutate in (
            lambda v: v['meta'].update(mode='mock'),
            lambda v: v['meta'].update(as_of='2026-12-01T10:00:00+08:00'),
            lambda v: v['meta'].update(trade_date='2026-12-02'),
            lambda v: v['summary'].update(inflow_total=0),
            lambda v: v['inflow_top20'][0].update(main_inflow=float('nan')),
            lambda v: v['inflow_top20'][0].update(bar_ratio=2),
            lambda v: v['inflow_top20'][0].update(code='300001'),
            lambda v: v['inflow_top20'][0].update(name='*st测试'),
        ):
            value = copy.deepcopy(good)
            mutate(value)
            invalids.append(json.dumps({'version': 1, 'snapshot': value}))
        for data in invalids:
            with self.subTest(data=data[:50]):
                self.path.write_text(data, encoding='utf-8')
                with self.assertLogs('fund_flow', level='WARNING'):
                    restored = FundFlowService(self.path)
                self.assertIsNone(restored.snapshot['meta']['as_of'])
                self.assertEqual(restored.snapshot['inflow_top20'], [])

    def test_stale_pause_and_empty_input_keep_last_valid_data(self):
        live = self.service.update([quote()], NOW)
        self.assertFalse(self.service.read(NOW + timedelta(seconds=59))['meta']['is_stale'])
        stale = self.service.read(NOW + timedelta(seconds=61))
        self.assertTrue(stale['meta']['is_stale'])
        self.assertGreater(stale['meta']['revision'], live['meta']['revision'])
        self.assertIs(self.service.read(NOW + timedelta(seconds=62)), stale)
        paused = self.service.pause()
        self.assertEqual(paused['meta']['phase'], 'waiting')
        self.assertEqual(paused['meta']['as_of'], NOW.isoformat())
        self.service.update([replace(quote(), main_inflow=None)], self.close, phase='closed')
        self.assertEqual(self.service.snapshot['meta']['phase'], 'waiting')
        self.assertEqual(self.service.snapshot['summary']['inflow_total'], 1e8)

    def test_close_cannot_be_backdated_and_late_old_data_cannot_replace_new(self):
        with self.assertRaises(ValueError):
            self.service.update([quote()], NOW, phase='closed')
        closed = self.service.update([quote()], self.close, phase='closed')
        self.assertIs(self.service.pause(), closed)
        self.assertIs(self.service.update([quote(flow=9e8)], NOW), closed)
        self.assertIs(self.service.update([quote(flow=9e8)], self.close + timedelta(minutes=1)), closed)
        next_live = self.service.update([quote(flow=2e8)], NOW + timedelta(days=1))
        self.assertIs(self.service.update([quote()], self.close, phase='closed'), next_live)

    def test_live_persistence_is_throttled_but_revisions_survive_restart(self):
        with patch('fund_flow.time.time_ns', return_value=1000000000):
            first = self.service.update([quote()], NOW)
            self.assertEqual(first['meta']['revision'], 1000)
            with patch('fund_flow.save_json') as save:
                second = self.service.update([quote(flow=2e8)], NOW + timedelta(seconds=2))
                save.assert_not_called()
                self.assertEqual(second['meta']['revision'], 1001)
        with patch('fund_flow.datetime') as clock:
            clock.now.return_value = NOW + timedelta(seconds=3)
            clock.fromisoformat.side_effect = datetime.fromisoformat
            with patch('fund_flow.time.time_ns', return_value=2000000000):
                restarted = FundFlowService(self.path)
        self.assertGreater(restarted.snapshot['meta']['revision'], second['meta']['revision'])


if __name__ == '__main__':
    unittest.main()
