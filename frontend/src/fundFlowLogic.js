import { numeric, money, percent, localTime } from './logic.js'

export { percent }
export function signedMoney(value) { return `${numeric(value) && Number(value) > 0 ? '+' : ''}${money(value)}` }
export function changeClass(value) { return !numeric(value) || Number(value) === 0 ? 'flow-flat' : Number(value) > 0 ? 'flow-up' : 'flow-down' }
export function shareText(value) { return numeric(value) ? `${Number(value).toFixed(1)}%` : '--' }
export function asOfTime(value) { return localTime(value, false) }
export function fundFlowRoute(hash) { return hash === '#/fund-flow' || hash.startsWith('#/fund-flow?') }
export function gaugeMetrics(value) {
  if (!numeric(value)) return { ratio: null, angle: null, inflowArc: 0, outflowArc: 0 }
  const ratio = Math.max(0, Math.min(100, Number(value))) / 100
  return { ratio, angle: ratio * 180 - 90, inflowArc: ratio * 100, outflowArc: (1 - ratio) * 100 }
}
export function barWidth(value) { return numeric(value) ? `${Math.max(4, Math.min(100, Number(value) * 100))}%` : '0%' }
export function pollDelay(meta) {
  if (meta?.mode === 'mock' || meta?.phase === 'live') return 5000
  // Waiting/lunch snapshots can resume on the existing collector without a page reload.
  return meta?.phase === 'closed' ? null : 5000
}
