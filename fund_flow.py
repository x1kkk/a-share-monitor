"""Main-board fund rankings from the existing quote cycle; no upstream requests."""
from __future__ import annotations

import json
import logging
import math
import re
import time
from datetime import datetime
from pathlib import Path

from config import SHANGHAI
from pre_market import save_json

log = logging.getLogger(__name__)
SCOPE = "沪深主板（00/60，不含 ST）"
FLOW_NOTE = "snapshot_estimate 为现有行情快照估算资金，不是逐笔主力成交统计。"


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def summarize(inflows, outflows):
    incoming = sum(row['main_inflow'] for row in inflows)
    outgoing = sum(row['main_inflow'] for row in outflows)
    gross = incoming + abs(outgoing)
    share = round(incoming / gross * 100, 1) if gross else None
    return {'inflow_total': incoming, 'outflow_total': outgoing,
            'net_diff': incoming + outgoing, 'dual_gross': gross,
            'inflow_share_pct': share,
            'outflow_share_pct': round(100.0 - share, 1) if share is not None else None}


def build_top20(quotes, now, *, revision=0, mode='live', phase='live', industries=None):
    now = now.astimezone(SHANGHAI)
    valid = []
    for q in quotes:
        if (not re.fullmatch(r'(?:00|60)[0-9]{4}', q.code) or 'ST' in q.name.upper()
                or not finite(q.main_inflow) or q.main_inflow == 0
                or not finite(q.amount) or q.amount <= 0
                or not finite(q.volume) or q.volume <= 0):
            continue
        industry = (industries or {}).get(q.code)
        if isinstance(industry, dict):
            industry = industry.get('industry')
        valid.append({'code': q.code, 'name': q.name, 'industry': industry or q.industry or None,
                      'main_inflow': q.main_inflow,
                      'change_pct': q.pct if finite(q.pct) else None,
                      'price': q.price if finite(q.price) else None,
                      'amount': q.amount, 'flow_source': q.flow_source or None})
    incoming = sorted((r for r in valid if r['main_inflow'] > 0),
                      key=lambda r: (-r['main_inflow'], -r['amount'], r['code']))[:20]
    outgoing = sorted((r for r in valid if r['main_inflow'] < 0),
                      key=lambda r: (r['main_inflow'], -r['amount'], r['code']))[:20]
    for rows in (incoming, outgoing):
        for rank, row in enumerate(rows, 1):
            row.update(rank=rank, bar_ratio=abs(row['main_inflow']) / abs(rows[0]['main_inflow']))
    estimated = sum(r['flow_source'] == 'snapshot_estimate' for r in valid)
    return {'meta': {'mode': mode, 'phase': phase,
                     'title_label': '收盘资金' if phase == 'closed' else '实时资金',
                     'trade_date': now.date().isoformat(), 'as_of': now.isoformat(),
                     'revision': revision, 'scope_label': SCOPE,
                     'estimated_count': estimated, 'eligible_count': len(valid),
                     'ranked_estimated_count': sum(r['flow_source'] == 'snapshot_estimate'
                                                 for r in incoming + outgoing),
                     'flow_note': FLOW_NOTE if estimated else None, 'is_stale': False},
            'summary': summarize(incoming, outgoing),
            'inflow_top20': incoming, 'outflow_top20': outgoing}


def valid_snapshot(value):
    """Reject structurally corrupt caches instead of serving invented zero values."""
    try:
        meta = value['meta']
        if (meta['mode'] != 'live' or meta['phase'] not in {'live', 'closed', 'waiting'}
                or type(meta['revision']) is not int or meta['revision'] < 0
                or type(meta['estimated_count']) is not int or meta['estimated_count'] < 0
                or type(meta['is_stale']) is not bool
                or not isinstance(meta['title_label'], str)
                or not isinstance(meta['scope_label'], str)):
            return False
        stamp = datetime.fromisoformat(meta['as_of'])
        if (stamp.tzinfo is None or stamp.astimezone(SHANGHAI).date().isoformat() != meta['trade_date']
                or (meta['phase'] == 'closed' and
                    stamp.astimezone(SHANGHAI).strftime('%H:%M:%S') != '15:00:00')):
            return False
        seen = set()
        for key, direction in (('inflow_top20', 1), ('outflow_top20', -1)):
            rows = value[key]
            if not isinstance(rows, list) or len(rows) > 20:
                return False
            for rank, row in enumerate(rows, 1):
                if (not re.fullmatch(r'(?:00|60)[0-9]{4}', row['code']) or row['code'] in seen
                        or not isinstance(row['name'], str) or 'ST' in row['name'].upper()
                        or type(row['rank']) is not int or row['rank'] != rank or not finite(row['main_inflow'])
                        or row['main_inflow'] * direction <= 0
                        or not finite(row['amount']) or row['amount'] <= 0
                        or any(row[field] is not None and not finite(row[field])
                               for field in ('price', 'change_pct'))
                        or (row['industry'] is not None and not isinstance(row['industry'], str))
                        or (row['flow_source'] is not None and not isinstance(row['flow_source'], str))
                        or not finite(row['bar_ratio'])
                        or row['bar_ratio'] != abs(row['main_inflow']) / abs(rows[0]['main_inflow'])):
                    return False
                seen.add(row['code'])
            if rows != sorted(rows, key=lambda r: (-direction * r['main_inflow'], -r['amount'], r['code'])):
                return False
        expected = summarize(value['inflow_top20'], value['outflow_top20'])
        return (all(v is None or finite(v) for v in expected.values())
                and value['summary'] == expected)
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, ZeroDivisionError):
        return False


class FundFlowService:
    def __init__(self, path: Path, mock_mode=False):
        self.path = Path(path)
        self.mock_mode = mock_mode
        self.save_at = 0.0
        self.dirty = False
        self.latest_closed = None
        self.snapshot = build_top20([], datetime.now(SHANGHAI), mode='mock' if mock_mode else 'live',
                                    phase='waiting')
        self.snapshot['meta'].update(as_of=None, trade_date=None, is_stale=True, title_label='等待资金行情')
        if mock_mode:
            return
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            if data.get('version') != 1 or not valid_snapshot(data.get('snapshot')):
                raise ValueError('invalid fund-flow cache')
            self.snapshot = data['snapshot']
            closed = data.get('latest_closed')
            if closed is not None:
                if not valid_snapshot(closed) or closed['meta']['phase'] != 'closed':
                    raise ValueError('invalid closing fund-flow cache')
                self.latest_closed = closed
            elif self.snapshot['meta']['phase'] == 'closed':
                self.latest_closed = self.snapshot
            revision = self.snapshot['meta']['revision']
            now = datetime.now(SHANGHAI)
            current = (self.snapshot['meta']['trade_date'] == now.date().isoformat()
                       and 555 <= now.hour * 60 + now.minute < 900)
            if self.latest_closed and not current:
                self.snapshot = {**self.latest_closed,
                                 'meta': {**self.latest_closed['meta'], 'revision': revision}}
            # A restored close may differ from the last live response. Publish a
            # fresh revision even when the disk snapshot was already closed.
            self.snapshot = {**self.snapshot,
                             'meta': {**self.snapshot['meta'], 'revision': self.next_revision()}}
            if self.snapshot['meta']['phase'] != 'closed':
                self.mark_stale(waiting=True)
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, AttributeError):
            log.warning('忽略无效的主力资金缓存', exc_info=True)
            self.latest_closed = None
            self.snapshot = build_top20([], datetime.now(SHANGHAI), phase='waiting')
            self.snapshot['meta'].update(as_of=None, trade_date=None, is_stale=True, title_label='等待资金行情')

    def read(self, now=None):
        now = now or datetime.now(SHANGHAI)
        meta = self.snapshot['meta']
        if (meta['phase'] == 'live' and meta['as_of']
                and (now - datetime.fromisoformat(meta['as_of'])).total_seconds() > 60):
            self.mark_stale()
        return self.snapshot

    def pause(self):
        return self.snapshot if self.snapshot['meta']['phase'] == 'closed' else self.mark_stale(waiting=True)

    def mark_stale(self, *, waiting=False):
        meta = self.snapshot['meta']
        changes = {'is_stale': True}
        if waiting and meta['phase'] != 'closed':
            changes.update(phase='waiting', title_label='最近有效资金 · 待验证收盘')
        if any(meta.get(key) != value for key, value in changes.items()):
            self.snapshot = {**self.snapshot, 'meta': {**meta, **changes, 'revision': self.next_revision()}}
        return self.snapshot

    def next_revision(self):
        # Milliseconds fit JavaScript's safe integer range and survive an ordinary restart.
        return max(self.snapshot['meta']['revision'] + 1, time.time_ns() // 1_000_000)

    def retry_persist(self, *, force=False):
        if self.mock_mode or not self.dirty or (not force and time.monotonic() < self.save_at):
            return
        self.save_at = time.monotonic() + 60
        try:
            save_json(self.path, {'version': 1, 'snapshot': self.snapshot, 'latest_closed': self.latest_closed})
            self.dirty = False
        except OSError:
            log.exception('主力资金快照保存失败；保留内存结果，60秒后重试')

    def update(self, quotes, now, *, phase='live', industries=None, source_as_of=None):
        if phase not in {'live', 'closed'}:
            raise ValueError('fund-flow phase must be live or closed')
        if phase == 'closed' and now.astimezone(SHANGHAI).strftime('%H:%M:%S') != '15:00:00':
            raise ValueError('a verified 15:00 timestamp is required for closing funds')
        meta = self.snapshot['meta']
        if meta['as_of']:
            previous = datetime.fromisoformat(meta['as_of'])
            if (now < previous or (not self.mock_mode and meta['phase'] == 'closed'
                                   and now.astimezone(SHANGHAI).date() == previous.date()
                                   and phase == 'live')):
                return self.snapshot
        current = build_top20(quotes, now, revision=self.next_revision(),
                              mode='mock' if self.mock_mode else 'live', phase=phase, industries=industries)
        if source_as_of is not None:
            current['meta']['source_as_of'] = source_as_of.astimezone(SHANGHAI).isoformat()
        if not current['inflow_top20'] and not current['outflow_top20']:
            return self.mark_stale(waiting=phase == 'closed')
        self.snapshot = current
        if phase == 'closed':
            self.latest_closed = current
        self.dirty = not self.mock_mode
        self.retry_persist(force=phase == 'closed')
        return self.snapshot
