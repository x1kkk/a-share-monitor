"""Fund-flow integration never fetches on GET or enters the main WS frame."""
import asyncio
import json
import tempfile
import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

import main
from config import SHANGHAI, Settings
from fetcher import Simulator, demo_seed
from pre_market import MarketCalendar


class FundFlowIntegration(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'watchlist.json'
        self.now = datetime(2026, 11, 18, 10, tzinfo=SHANGHAI)
        self.monitor = main.Monitor(None, Settings(), watchlist_path=self.path)
        self.monitor.calendar = MarketCalendar(
            sessions=[date(2026, 11, d) for d in (17, 18, 19, 20, 23)],
            loaded_for=self.now.date(), error=None)
        self.quote = replace(demo_seed()[0], main_inflow=5e8, industry='银行',
                             source_ts=self.now.timestamp(), listed=self.now.date())

    async def test_get_is_authenticated_cached_and_never_fetches(self):
        self.monitor.capture_fund_flow([self.quote], self.now)
        self.monitor.fetcher.fetch_market = AsyncMock(side_effect=AssertionError('GET fetched market'))
        with patch.object(main.app.state, 'monitor', self.monitor, create=True), \
                patch.object(main, 'settings', replace(Settings(), api_token='test-token')):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://test') as client:
                self.assertEqual((await client.get('/api/fund-flow/top20')).status_code, 401)
                response = await client.get('/api/fund-flow/top20', headers={'Authorization': 'Bearer test-token'})
                self.assertEqual(response.status_code, 200)
                payload = response.json()
                self.assertEqual(set(payload), {'meta', 'summary', 'inflow_top20', 'outflow_top20'})
                self.assertTrue({'mode', 'phase', 'title_label', 'trade_date', 'as_of', 'revision',
                                 'scope_label', 'estimated_count', 'is_stale'} <= payload['meta'].keys())
                self.assertEqual(payload['inflow_top20'][0]['industry'], '银行')
                self.assertEqual(payload['inflow_top20'][0]['change_pct'], self.quote.pct)
                self.assertNotIn('fund_flow_top20', self.monitor.snapshot)
        self.monitor.fetcher.fetch_market.assert_not_called()

    async def test_full_market_does_not_inherit_listing_maturity_filter(self):
        self.monitor.capture_fund_flow([self.quote], self.now)
        self.assertEqual(self.monitor.fund_flow.read()['inflow_top20'][0]['code'], self.quote.code)

    async def test_verified_close_is_frozen_once_and_survives_restart(self):
        close = self.now.replace(hour=15)
        # A stock whose last trade occurred earlier the same day is still valid.
        quiet = replace(self.quote, code='000001', main_inflow=-2e8)
        self.monitor.capture_fund_flow([replace(self.quote, source_ts=close.timestamp()), quiet], close)
        saved = self.monitor.fund_flow.read()
        self.assertEqual(saved['meta']['phase'], 'closed')
        self.assertEqual(saved['meta']['as_of'], close.isoformat())
        self.assertEqual(len(saved['outflow_top20']), 1)
        revision = saved['meta']['revision']
        self.monitor.capture_fund_flow([self.quote], close + timedelta(minutes=1))
        self.assertEqual(self.monitor.fund_flow.read()['meta']['revision'], revision)
        recovered = main.Monitor(None, Settings(), watchlist_path=self.path)
        self.assertEqual(recovered.fund_flow.read()['meta']['phase'], 'closed')
        self.assertEqual(recovered.fund_flow.read()['summary'], saved['summary'])
        for stamp in (close + timedelta(hours=1), close + timedelta(days=3),
                      close + timedelta(days=1, hours=-7)):
            self.monitor.calendar.loaded_for = stamp.date()
            self.monitor.capture_fund_flow([], stamp)
            self.assertEqual(self.monitor.fund_flow.read()['meta']['phase'], 'closed')
            self.assertEqual(self.monitor.fund_flow.read()['meta']['as_of'], close.isoformat())

    async def test_lunch_and_unverified_close_never_forge_1500(self):
        self.monitor.capture_fund_flow([self.quote], self.now)
        lunch = self.now.replace(hour=12)
        self.monitor.capture_fund_flow([self.quote], lunch)
        self.assertEqual(self.monitor.fund_flow.read()['meta']['phase'], 'waiting')
        close = self.now.replace(hour=15)
        self.monitor.capture_fund_flow([self.quote], close)
        saved = self.monitor.fund_flow.read()
        self.assertNotEqual(saved['meta']['phase'], 'closed')
        self.assertEqual(saved['meta']['as_of'], self.now.isoformat())
        self.assertTrue(saved['meta']['is_stale'])

    async def test_after_hours_provider_timestamp_uses_same_exchange_date(self):
        close = self.now.replace(hour=15)
        provider = self.now.replace(hour=16, minute=15)
        quote = replace(self.quote, source_ts=provider.timestamp())
        # An apparently future publication cannot prove a close at 15:01.
        self.monitor.capture_fund_flow([quote], close + timedelta(minutes=1))
        self.assertNotEqual(self.monitor.fund_flow.read()['meta']['phase'], 'closed')
        self.monitor.capture_fund_flow([quote], provider + timedelta(hours=1))
        saved = self.monitor.fund_flow.read()
        self.assertEqual(saved['meta']['phase'], 'closed')
        self.assertEqual(saved['meta']['as_of'], close.isoformat())
        self.assertEqual(saved['meta']['source_as_of'], provider.isoformat())
        recovered = main.Monitor(None, Settings(), watchlist_path=self.path)
        self.assertEqual(recovered.fund_flow.read()['meta']['source_as_of'], provider.isoformat())
        # A following day's quote must not be relabeled as the prior close.
        recovered.calendar = self.monitor.calendar
        recovered.fund_flow = main.FundFlowService(self.path.parent / 'cross-date-cache.json')
        recovered.capture_fund_flow([replace(quote, source_ts=(provider + timedelta(days=1)).timestamp())],
                                    provider + timedelta(hours=2))
        self.assertIsNone(recovered.fund_flow.read()['meta']['as_of'])
        self.assertNotEqual(recovered.fund_flow.read()['meta']['phase'], 'closed')

    async def test_live_collection_updates_fund_flow_before_pool_filter(self):
        self.monitor.initialize = AsyncMock()
        self.monitor.fetcher.fetch_market = AsyncMock(return_value=[self.quote])
        self.monitor.cfg = replace(self.monitor.cfg, poll_seconds=.01)
        queue = asyncio.Queue()
        self.monitor.clients.add(queue)
        with patch('main.datetime') as clock:
            clock.now.return_value = self.now
            clock.fromtimestamp.side_effect = datetime.fromtimestamp
            task = asyncio.create_task(self.monitor.poll())
            try:
                await asyncio.wait_for(queue.get(), timeout=1)
                self.assertEqual(self.monitor.fund_flow.read(self.now)['inflow_top20'][0]['code'], self.quote.code)
                self.assertFalse(self.monitor.fund_flow.read(self.now)['meta']['is_stale'])
                self.assertNotIn('inflow_top20', self.monitor.snapshot)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def test_mock_has_dynamic_dual_top20_and_never_overwrites_real_cache(self):
        path = self.path.parent / 'fund_flow_cache.json'
        path.write_text('existing real cache', encoding='utf-8')
        monitor = main.Monitor(None, replace(Settings(), mock_mode=True), watchlist_path=self.path)
        simulator = Simulator(demo_seed(), monitor.cfg, 'synthetic_demo_snapshot')
        first, _ = simulator.step(self.now)
        monitor.capture_fund_flow(first, self.now)
        initial = json.loads(json.dumps(monitor.fund_flow.read()))
        self.assertEqual((len(initial['inflow_top20']), len(initial['outflow_top20'])), (20, 20))
        self.assertTrue(any(r['change_pct'] > 0 for r in initial['outflow_top20']))
        self.assertEqual(initial['meta']['mode'], 'mock')
        later, _ = simulator.step(self.now + timedelta(seconds=2))
        monitor.capture_fund_flow(later, self.now + timedelta(seconds=2))
        self.assertNotEqual(initial['summary']['inflow_share_pct'], monitor.fund_flow.read()['summary']['inflow_share_pct'])
        self.assertEqual(path.read_text(encoding='utf-8'), 'existing real cache')


if __name__ == '__main__':
    unittest.main()
