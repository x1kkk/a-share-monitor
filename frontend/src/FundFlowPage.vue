<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { signedMoney, changeClass, percent, shareText, asOfTime, gaugeMetrics, barWidth, pollDelay } from './fundFlowLogic.js'

const payload = ref(null), loading = ref(false), error = ref(''), authOpen = ref(false), token = ref('')
try { token.value = sessionStorage.getItem('monitor-token') || '' } catch { /* Storage may be disabled. */ }
let stopped = false, controller, pollTimer, sequence = 0
const meta = computed(() => payload.value?.meta || {})
const summary = computed(() => payload.value?.summary || {})
const gauge = computed(() => gaugeMetrics(summary.value.inflow_share_pct))
const live = computed(() => meta.value.phase === 'live' && !meta.value.is_stale && !error.value)
const statusText = computed(() => error.value ? '连接中断 · 保留快照' : meta.value.is_stale ? '数据待更新' : meta.value.phase === 'closed' ? '收盘已定格' : live.value ? '实时刷新中' : '等待有效行情')
const title = computed(() => `${meta.value.trade_date || '--'} ${asOfTime(meta.value.as_of)} ${meta.value.phase === 'closed' ? '收盘资金' : meta.value.phase === 'live' ? '实时资金' : '资金快照'}`)
const boards = computed(() => [
  { key: 'inflow', title: '▲ 净流入 TOP20', color: 'flow-up', total: summary.value.inflow_total, items: payload.value?.inflow_top20 || [] },
  { key: 'outflow', title: '▼ 净流出 TOP20', color: 'flow-down', total: summary.value.outflow_total, items: payload.value?.outflow_top20 || [] },
])
async function load() {
  clearTimeout(pollTimer); controller?.abort()
  const current = ++sequence, active = new AbortController(); controller = active
  const timeout = setTimeout(() => active.abort(), 10000)
  loading.value = true
  try {
    const response = await fetch('/api/fund-flow/top20', { signal: active.signal, cache: 'no-store', headers: token.value ? { Authorization: `Bearer ${token.value}` } : {} })
    if (!response.ok) throw new Error(response.status === 401 ? '令牌无效，请展开连接设置' : `请求失败（HTTP ${response.status}）`)
    const result = await response.json()
    if (stopped || current !== sequence) return
    if (!result.meta || !result.summary || !Array.isArray(result.inflow_top20) || !Array.isArray(result.outflow_top20)) throw new Error('资金快照格式异常，稍后重试')
    if (!payload.value || result.meta.revision !== meta.value.revision) payload.value = result
    error.value = ''
  } catch (failure) {
    if (!stopped && current === sequence) error.value = failure.name === 'AbortError' ? '请求超时，稍后重试；保留最近有效数据' : failure.message
  } finally {
    clearTimeout(timeout)
    if (!stopped && current === sequence) {
      loading.value = false
      const delay = pollDelay(meta.value)
      if (delay !== null) pollTimer = setTimeout(load, delay)
    }
  }
}
function saveToken() {
  try { if (token.value) sessionStorage.setItem('monitor-token', token.value); else sessionStorage.removeItem('monitor-token') } catch { /* Use this tab's token in requests. */ }
  void load()
}
onMounted(load)
onBeforeUnmount(() => { stopped = true; sequence++; clearTimeout(pollTimer); controller?.abort() })
</script>

<template>
  <main class="terminal fund-flow-page">
    <header class="flow-console">
      <nav class="flow-nav" aria-label="页面导航">
        <a href="#/">← 返回实时盯盘</a><a href="#/review">涨停梯队复盘</a><a href="#/deviation">异动红线</a>
        <span class="flow-kicker">MAIN BOARD / CAPITAL FLOW</span>
        <button :aria-expanded="authOpen" aria-controls="fund-flow-auth" @click="authOpen = !authOpen">连接设置</button>
      </nav>
      <div class="flow-heading">
        <div><p class="flow-kicker">纯主板 · 主力资金 TOP20</p><h1>{{ title }}</h1><p class="flow-subtitle">沪深主板（00/60，不含 ST）· 数据截至 {{ asOfTime(meta.as_of) }}</p></div>
        <div class="flow-actions"><span class="flow-status" :class="{ 'is-live': live }"><i />{{ statusText }}</span><button :disabled="loading" @click="load">{{ loading ? '读取中…' : '手动刷新' }}</button></div>
      </div>
      <form v-if="authOpen" id="fund-flow-auth" class="flow-auth" @submit.prevent="saveToken"><label for="fund-flow-token">后端访问令牌</label><input id="fund-flow-token" v-model="token" type="password" autocomplete="off" placeholder="输入 API_TOKEN，仅保存到当前浏览器会话"><button type="submit">保存并连接</button></form>
    </header>

    <p v-if="error" class="flow-notice flow-error" role="alert">{{ error }}</p>
    <p v-if="meta.mode === 'mock'" class="flow-notice">模拟演练数据 · 金额、涨跌幅及行业均用于界面验收，不代表真实市场行情。</p>
    <p v-if="meta.estimated_count > 0" class="flow-notice flow-estimate">含 {{ meta.estimated_count }} 条快照估算资金 · {{ meta.flow_note || '基于行情快照近似计算，不是逐笔主力资金；仅供观察。' }}</p>
    <p v-if="meta.is_stale" class="flow-notice">当前保留最近有效快照；截至时间如上，等待采集链路更新。</p>

    <section class="flow-overview" aria-label="双榜资金总览">
      <article class="flow-total flow-in-total"><h2>▲ 净流入合计</h2><strong class="flow-up">{{ signedMoney(summary.inflow_total) }}</strong><p>占双榜净额 <b>{{ shareText(summary.inflow_share_pct) }}</b></p><span>INFLOW / TOP 20</span></article>
      <div class="flow-gauge" role="img" :aria-label="`多空差 ${signedMoney(summary.net_diff)}，流入占比 ${shareText(summary.inflow_share_pct)}，流出占比 ${shareText(summary.outflow_share_pct)}`">
        <svg viewBox="0 0 320 203" aria-hidden="true">
          <path class="flow-gauge-track" d="M48 148 A112 112 0 0 1 272 148" />
          <path v-if="gauge.ratio !== null" class="flow-gauge-out" d="M48 148 A112 112 0 0 1 272 148" />
          <path v-if="gauge.ratio !== null && gauge.inflowArc > 0" class="flow-gauge-in" d="M48 148 A112 112 0 0 1 272 148" pathLength="100" :stroke-dasharray="`${gauge.inflowArc} 100`" />
          <path class="flow-mid-tick" d="M160 20 V31" /><text class="flow-scale" x="160" y="14" text-anchor="middle">50%</text>
          <g v-if="gauge.angle !== null" class="flow-needle" :transform="`rotate(${gauge.angle} 160 148)`"><path d="M160 148 V55" /><polygon points="160,37 155,57 165,57" /></g>
          <rect x="78" y="88" width="164" height="70" rx="8" fill="#111c2a" />
          <text class="flow-gauge-label" x="160" y="108" text-anchor="middle">多空差</text>
          <text class="flow-gauge-value" :class="changeClass(summary.net_diff)" x="160" y="141" text-anchor="middle">{{ signedMoney(summary.net_diff) }}</text>
          <text class="flow-scale" x="48" y="169" text-anchor="middle">流入</text><text class="flow-scale" x="272" y="169" text-anchor="middle">流出</text>
          <text class="flow-gauge-note" x="160" y="192" text-anchor="middle">红 = 流入 · 绿 = 流出 · 顶刻度 = 50%</text>
        </svg>
      </div>
      <article class="flow-total flow-out-total"><h2>▼ 净流出合计</h2><strong class="flow-down">{{ signedMoney(summary.outflow_total) }}</strong><p>占双榜净额 <b>{{ shareText(summary.outflow_share_pct) }}</b></p><span>OUTFLOW / TOP 20</span></article>
    </section>

    <div class="flow-board-grid">
      <section v-for="board in boards" :key="board.key" class="flow-board" :aria-label="board.title">
        <header class="flow-board-heading"><h2 :class="board.color">{{ board.title }}</h2><p>合计 <strong :class="board.color">{{ signedMoney(board.total) }}</strong></p></header>
        <ol class="flow-rows">
          <li v-for="row in board.items" :key="row.code" class="flow-row">
            <div class="flow-row-top"><span class="flow-rank" :class="{ 'flow-podium': row.rank <= 3 }">{{ String(row.rank).padStart(2, '0') }}</span><div class="flow-stock"><strong>{{ row.name || '--' }}</strong><span>{{ row.code }}</span><small>{{ row.industry || '--' }}</small></div><strong class="flow-amount" :class="board.color">{{ signedMoney(row.main_inflow) }}</strong></div>
            <div class="flow-row-bottom"><div class="flow-bar" aria-hidden="true"><span :class="board.color" :style="{ width: barWidth(row.bar_ratio) }" /></div><span class="flow-change" :class="changeClass(row.change_pct)"><small>当日</small>{{ percent(row.change_pct, true) }}</span></div>
          </li>
        </ol>
        <p v-if="!board.items.length" class="flow-empty" role="status">{{ loading && !payload ? '正在读取资金快照…' : '暂无有效资金数据' }}<span>仅统计有成交且主力净额非零的非 ST 主板股票</span></p>
      </section>
    </div>
    <footer class="flow-method">口径：双榜各取 20 只；多空差 = 流入榜合计 + 流出榜合计。占比仅基于双榜净额，不代表全市场资金占比。横条按各榜首归一化，涨跌幅独立着色。<span>快照版本 {{ meta.revision ?? '--' }} · {{ meta.phase === 'closed' ? '已停止高频刷新，可手动刷新' : '页面仅读取已有行情快照' }}</span></footer>
  </main>
</template>

<style scoped>
.flow-gauge text,.flow-gauge rect{stroke:none}
.fund-flow-page{color:#e5edf8;padding-bottom:28px}.flow-console{padding:20px 24px;border:1px solid #34465f;border-radius:10px;background:linear-gradient(120deg,#17253a,#101a28 80%)}.flow-nav,.flow-heading,.flow-actions,.flow-auth{display:flex;align-items:center;gap:12px;flex-wrap:wrap}.flow-nav a,.flow-console button{display:inline-flex;align-items:center;justify-content:center;min-height:40px;padding:8px 12px;border:1px solid #405776;border-radius:5px;background:#1d2c41;color:#ccddf3;text-decoration:none;font-size:12px;cursor:pointer}.flow-nav .flow-kicker{flex:1;text-align:center}.flow-kicker{font:10px/1.8 Consolas,monospace;letter-spacing:1.5px;color:#8aa4c9}.flow-heading{justify-content:space-between;margin-top:23px;gap:20px}.flow-heading h1{font-size:clamp(23px,2.3vw,32px);margin:5px 0 8px;letter-spacing:.3px}.flow-subtitle{font-size:12px;color:#9aaec9;line-height:1.8}.flow-actions{gap:12px}.flow-status{display:flex;align-items:center;gap:7px;font-size:11px;color:#abb9cd}.flow-status i{width:6px;height:6px;background:#8292a8;border-radius:50%}.flow-status.is-live{color:#8be1b9}.flow-status.is-live i{background:#57dba3;animation:flow-pulse 2s ease-in-out infinite}.flow-auth{margin-top:15px;border-top:1px solid #34465f;padding-top:15px;font-size:12px}.flow-auth input{flex:1;min-width:160px;min-height:40px;padding:8px 10px;border:1px solid #405776;border-radius:5px;background:#0b1421;color:#e5edf8}.flow-console button:disabled{opacity:.55;cursor:wait}.fund-flow-page a:focus-visible,.fund-flow-page button:focus-visible,.fund-flow-page input:focus-visible{outline:2px solid #9ac1ff;outline-offset:3px}.flow-notice{padding:10px 14px;border:1px solid #4d5c72;border-radius:5px;background:#1a293b;font-size:12px;color:#becde1;line-height:1.8;margin-top:13px}.flow-estimate{color:#d5c49f;border-color:#685c40;background:#28251e}.flow-error{color:#ffc2ca;border-color:#965467;background:#30202d}.flow-overview{display:grid;grid-template-columns:minmax(0,1fr) minmax(280px,.95fr) minmax(0,1fr);align-items:center;margin:20px 0;border:1px solid #30425b;border-radius:9px;background:#111c2a;overflow:hidden;min-height:230px}.flow-total{padding:20px 34px}.flow-total h2{font-size:14px;color:#b9c7dc;font-weight:500}.flow-total>strong{display:block;font:700 clamp(27px,3.15vw,48px)/1.5 Consolas,monospace;letter-spacing:-1px;white-space:nowrap;margin:8px 0}.flow-total p{font-size:12px;color:#92a6c3}.flow-total p b{color:#d4e0f0;font:600 14px Consolas,monospace;margin-left:5px}.flow-total>span{display:block;color:#627d9e;font:9px/1.8 Consolas,monospace;letter-spacing:1.8px;margin-top:14px}.flow-out-total{text-align:right}.flow-gauge{padding-top:15px;max-width:360px;width:100%;justify-self:center}.flow-gauge svg{display:block;width:100%;overflow:visible}.flow-gauge-track,.flow-gauge-in,.flow-gauge-out{fill:none;stroke-width:12}.flow-gauge-track{stroke:#2b3c53}.flow-gauge-in{stroke:#ff788a;transition:stroke-dasharray .5s ease}.flow-gauge-out{stroke:#50d5a1}.flow-mid-tick{stroke:#b7c8df;stroke-width:1}.flow-scale{fill:#9aafca;font:10px Consolas,"Microsoft YaHei",sans-serif}.flow-needle{transition:transform .5s ease}.flow-needle path{stroke:#bbcadc;stroke-width:1;opacity:.4}.flow-needle polygon{fill:#e4edf9;stroke:#111c2a;stroke-width:1}.flow-gauge-label{fill:#b8c9df;font:12px "Microsoft YaHei",sans-serif}.flow-gauge-value{font:700 26px Consolas,"Microsoft YaHei",monospace;letter-spacing:-.5px}.flow-gauge-note{font:9px "Microsoft YaHei",sans-serif;fill:#91a5c0}.flow-up{color:#ff788a;fill:#ff788a}.flow-down{color:#50d5a1;fill:#50d5a1}.flow-flat{color:#a4b2c5;fill:#a4b2c5}.flow-board-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:20px;align-items:start}.flow-board{min-width:0;border:1px solid #30425b;border-radius:9px;background:#0e1724;overflow:hidden}.flow-board-heading{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;padding:19px 20px;background:#162236;border-bottom:1px solid #30425b}.flow-board-heading h2{font-size:17px;letter-spacing:.5px}.flow-board-heading p{font-size:11px;color:#97a9c3}.flow-board-heading p strong{font:600 16px Consolas,monospace;margin-left:5px}.flow-rows{list-style:none;padding:0;margin:0}.flow-row{padding:13px 20px;border-bottom:1px solid #233149;min-width:0}.flow-row:last-child{border-bottom:0}.flow-row:hover{background:#142034}.flow-row-top,.flow-row-bottom{display:flex;align-items:center;gap:12px;min-width:0}.flow-rank{font:12px Consolas,monospace;width:21px;flex-shrink:0;color:#7187a5}.flow-podium{color:#e6c08a}.flow-stock{display:flex;align-items:center;gap:8px;flex-wrap:wrap;min-width:0;flex:1}.flow-stock>strong{font-size:14px;font-weight:600;overflow-wrap:anywhere}.flow-stock>span{font:11px Consolas,monospace;color:#93a8c6}.flow-stock>small{font-size:10px;padding:2px 6px;border-radius:3px;background:#23344d;color:#a8bddb;white-space:nowrap;max-width:100%;overflow-wrap:anywhere}.flow-amount{font:700 20px Consolas,monospace;white-space:nowrap;flex-shrink:0}.flow-row-bottom{padding-left:33px;margin-top:9px;gap:18px}.flow-bar{flex:1;min-width:0;height:4px;border-radius:4px;background:#24334a;overflow:hidden}.flow-bar>span{display:block;height:100%;border-radius:4px;transition:width .5s ease;background:currentColor}.flow-change{display:flex;justify-content:flex-end;align-items:center;gap:9px;min-width:103px;font:600 14px Consolas,monospace}.flow-change small{color:#7f93ae;font:10px "Microsoft YaHei",sans-serif;font-weight:400}.flow-empty{padding:60px 15px;text-align:center;color:#a9bad1;font-size:13px;line-height:1.8}.flow-empty span{display:block;font-size:11px;color:#7f93ae;margin-top:9px}.flow-method{font-size:11px;color:#8fa3bf;line-height:1.9;padding-top:18px}.flow-method span{display:block;color:#7087a5;margin-top:4px;font-size:10px}
@keyframes flow-pulse{50%{box-shadow:0 0 0 4px #57dba31c;opacity:.65}}
@media(max-width:1050px){.flow-overview{grid-template-columns:minmax(0,1fr) minmax(250px,.9fr) minmax(0,1fr)}.flow-total{padding:20px}.flow-total>strong{font-size:clamp(25px,3.4vw,37px)}.flow-board-heading{padding:16px}.flow-row{padding:13px 15px}.flow-row-top{gap:8px}.flow-row-bottom{padding-left:29px}.flow-amount{font-size:18px}.flow-nav .flow-kicker{display:none}.flow-nav button{margin-left:auto}}
@media(max-width:740px){.flow-board-grid{grid-template-columns:minmax(0,1fr);gap:16px}.flow-overview{grid-template-columns:repeat(2,minmax(0,1fr));padding-top:6px}.flow-gauge{grid-column:1/-1;grid-row:2;padding-top:10px;max-width:320px}.flow-total{padding:15px 20px 0}.flow-total>strong{font-size:clamp(25px,6vw,37px)}.flow-total>span{margin-top:7px}.flow-console{padding:17px}.flow-heading{margin-top:18px;gap:16px}.flow-actions{width:100%;justify-content:space-between}.flow-nav{gap:7px}.flow-nav a,.flow-console button{min-height:42px;font-size:11px;padding:8px 10px}.flow-heading h1{font-size:25px}.flow-subtitle{font-size:11px}.flow-board-heading h2{font-size:17px}}
@media(max-width:420px){.fund-flow-page{padding:12px}.flow-nav button{margin-left:0}.flow-nav{gap:6px}.flow-nav a,.flow-console button{padding:8px;font-size:10px}.flow-heading h1{font-size:22px}.flow-total{padding:15px 14px 0}.flow-total h2{font-size:12px}.flow-total>strong{font-size:clamp(22px,6.5vw,27px)}.flow-total p{font-size:10px}.flow-total p b{font-size:12px}.flow-row{padding:13px 12px}.flow-stock{gap:5px}.flow-stock>strong{font-size:13px}.flow-stock>small{font-size:9px}.flow-amount{font-size:17px}.flow-row-top{gap:7px}.flow-row-bottom{padding-left:28px;gap:14px}.flow-board-heading{padding:16px 12px}.flow-board-heading h2{font-size:15px}.flow-board-heading p strong{font-size:14px}.flow-auth input{flex-basis:100%}}
@media(prefers-reduced-motion:reduce){.flow-status.is-live i{animation:none}.flow-needle,.flow-gauge-in,.flow-bar>span{transition:none}}
</style>
