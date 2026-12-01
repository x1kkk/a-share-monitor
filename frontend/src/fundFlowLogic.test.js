import test from 'node:test'
import assert from 'node:assert/strict'
import { signedMoney, changeClass, shareText, asOfTime, fundFlowRoute, gaugeMetrics, barWidth, pollDelay } from './fundFlowLogic.js'

test('fund flow money preserves signs, units, actual zero and unknown values', () => {
  assert.equal(signedMoney(7731000000), '+77.31亿')
  assert.equal(signedMoney(-520000000), '-5.20亿')
  assert.equal(signedMoney(12345), '+1.23万')
  assert.equal(signedMoney(-12345), '-1.23万')
  assert.equal(signedMoney(42), '+42.00')
  assert.equal(signedMoney(0), '0.00')
  for (const value of [null, undefined, NaN, Infinity, '', false]) assert.equal(signedMoney(value), '--')
})
test('daily change has its own color even when main flow is opposite', () => {
  const outflowButUp = { main_inflow: -520000000, change_pct: 8.66 }
  assert.equal(changeClass(outflowButUp.main_inflow), 'flow-down')
  assert.equal(changeClass(outflowButUp.change_pct), 'flow-up')
  assert.equal(changeClass(-0.01), 'flow-down')
  for (const value of [0, null, undefined]) assert.equal(changeClass(value), 'flow-flat')
})
test('semicircle arcs and pointer match 0, 50, 100 percent and missing shares', () => {
  assert.deepEqual(gaugeMetrics(0), { ratio: 0, angle: -90, inflowArc: 0, outflowArc: 100 })
  assert.deepEqual(gaugeMetrics(50), { ratio: 0.5, angle: 0, inflowArc: 50, outflowArc: 50 })
  assert.deepEqual(gaugeMetrics(100), { ratio: 1, angle: 90, inflowArc: 100, outflowArc: 0 })
  for (const value of [null, undefined, NaN, '']) assert.deepEqual(gaugeMetrics(value), { ratio: null, angle: null, inflowArc: 0, outflowArc: 0 })
  assert.equal(gaugeMetrics(-10).angle, -90)
  assert.equal(gaugeMetrics(120).angle, 90)
  assert.equal(shareText(0), '0.0%'); assert.equal(shareText(null), '--')
})
test('route, timestamps, bars and polling retain closed and waiting semantics', () => {
  assert.equal(fundFlowRoute('#/fund-flow'), true)
  assert.equal(fundFlowRoute('#/fund-flow?x=1'), true)
  for (const hash of ['', '#/', '#/fund-flow-other']) assert.equal(fundFlowRoute(hash), false)
  assert.equal(asOfTime('2026-12-01T07:00:00Z'), '15:00')
  assert.equal(asOfTime(null), '--')
  assert.equal(barWidth(1), '100%'); assert.equal(barWidth(0.01), '4%'); assert.equal(barWidth(null), '0%')
  assert.equal(pollDelay({ phase: 'live' }), 5000)
  assert.equal(pollDelay({ phase: 'closed' }), null)
  assert.equal(pollDelay({ phase: 'closed', mode: 'mock' }), 5000)
  assert.equal(pollDelay({ phase: 'waiting' }), 5000)
})
