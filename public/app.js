import {
  annualRows,
  classFor,
  deriveHighlights,
  escapeHtml,
  filterRankingRows,
  finiteNumberText,
  formatHkd,
  formatMoney,
  formatPercent,
  joinRankingRows,
  rankingMetricText,
  rankingUrl,
  rankingValueText,
  rankRankingRows,
  searchStocks,
  shardUrl,
} from './lib.js'

const $ = id => document.getElementById(id)
const basePath = location.pathname.endsWith('/') ? location.pathname : location.pathname.slice(0, location.pathname.lastIndexOf('/') + 1)

const state = {
  stocks: [],
  activeCode: null,
  data: null,
  ready: false,
  companyRequest: 0,
  ranking: {
    kind: 'dividend',
    years: 3,
    stockConnectOnly: false,
    rows: [],
    meta: null,
    visible: 100,
    requestId: 0,
    loading: false,
    cache: new Map(),
  },
}

const navigation = { id: null, nextId: 0, epoch: 0, view: 'company', code: null, back: null, snapshots: new Map() }
const navigationInputs = ['stock-search', 'ranking-search', 'ranking-cap-min', 'ranking-cap-max', 'ranking-peg-min', 'ranking-peg-max']
const snapshotIds = [
  'loading', 'error-view', 'error-message', 'company-view', 'ranking-view', 'search-results',
  'ranking-list', 'ranking-status', 'ranking-description', 'ranking-more',
  'stock-exchange', 'stock-connect', 'stock-industry', 'stock-fy', 'stock-name', 'stock-en-name',
  'stock-code', 'stock-listing', 'stock-price', 'stock-change', 'stock-mcap', 'stock-pe',
  'latest-period', 'highlights', 'profit-chart', 'panel-overview', 'panel-balance', 'panel-cashflow', 'panel-dividend',
]

function selectedTab() {
  return [...document.querySelectorAll('#tabs button')].find(button => button.classList.contains('active'))?.dataset.tab || 'overview'
}

function navigationRoute() {
  return {
    view: navigation.view,
    code: navigation.code,
    back: navigation.back,
    tab: selectedTab(),
    inputs: Object.fromEntries(navigationInputs.map(id => [id, $(id).value])),
    searchOpen: !$('search-results').hidden,
    ranking: {
      kind: state.ranking.kind,
      years: state.ranking.years,
      visible: state.ranking.visible,
      stockConnectOnly: state.ranking.stockConnectOnly,
    },
    scroll: window.scrollY,
  }
}

function routeUrl(route) {
  const query = new URLSearchParams()
  if (route.view === 'company') query.set('code', route.code)
  else query.set('view', route.view)
  if (route.view === 'ranking') {
    query.set('kind', route.ranking.kind)
    query.set('years', route.ranking.years)
  }
  return `${basePath}?${query}`
}

function saveNavigation(writeHistory = true) {
  if (navigation.id === null) return
  const route = navigationRoute()
  navigation.snapshots.set(navigation.id, {
    route,
    dom: Object.fromEntries(snapshotIds.map(id => [id, { html: $(id).innerHTML, text: $(id).textContent, hidden: $(id).hidden }])),
    ranking: { rows: state.ranking.rows, meta: state.ranking.meta, loading: state.ranking.loading },
    company: { activeCode: state.activeCode, data: state.data },
  })
  if (writeHistory) history.replaceState({ hkshareNavigation: 1, id: navigation.id, route }, '', routeUrl(route))
}

function invalidateNavigation() {
  navigation.epoch += 1
  state.companyRequest += 1
  state.ranking.requestId += 1
  state.ranking.loading = false
}

function backLabel(route) {
  if (route.searchOpen) return '返回搜索结果'
  if (route.view === 'ranking') return '返回排行榜'
  return '返回上一家公司'
}

function syncBack() {
  $('company-back').hidden = navigation.view !== 'company'
  $('company-back').textContent = navigation.back?.label || '返回排行榜'
}

function beginNavigation(view, code = null, push = true) {
  const previous = navigation.id === null ? null : { id: navigation.id, label: backLabel(navigationRoute()) }
  if (push) saveNavigation()
  invalidateNavigation()
  navigation.view = view
  navigation.code = code
  if (push || navigation.id === null) {
    navigation.id = ++navigation.nextId
    navigation.back = previous
  }
  const route = navigationRoute()
  history[push && previous ? 'pushState' : 'replaceState']({ hkshareNavigation: 1, id: navigation.id, route }, '', routeUrl(route))
  syncBack()
}

function restoreTab(tab) {
  document.querySelectorAll('#tabs button').forEach(button => button.classList.toggle('active', button.dataset.tab === tab))
  document.querySelectorAll('.tab-panel').forEach(panel => panel.classList.toggle('active', panel.id === `panel-${tab}`))
}

async function restoreNavigation(entry) {
  if (!entry?.hkshareNavigation) return
  saveNavigation(false)
  invalidateNavigation()
  const snapshot = navigation.snapshots.get(entry.id)
  const route = snapshot?.route || entry.route
  navigation.id = entry.id
  navigation.nextId = Math.max(navigation.nextId, entry.id)
  navigation.view = route.view
  navigation.code = route.code
  navigation.back = route.back
  navigationInputs.forEach(id => { $(id).value = route.inputs[id] || '' })
  Object.assign(state.ranking, route.ranking)
  restoreTab(route.tab)
  if (snapshot) {
    Object.assign(state.ranking, snapshot.ranking)
    Object.assign(state, snapshot.company)
    snapshotIds.forEach(id => {
      const value = snapshot.dom[id]
      if (!['loading', 'error-view', 'company-view', 'ranking-view'].includes(id)) $(id).innerHTML = value.html
      if (!value.html && !['loading', 'error-view', 'company-view', 'ranking-view'].includes(id)) $(id).textContent = value.text
      $(id).hidden = value.hidden
    })
    syncRankingControls()
    syncBack()
    if (route.searchOpen) renderSearch(route.inputs['stock-search'])
  }
  const needsCompany = route.view === 'company' && (!snapshot || !snapshot.dom.loading.hidden)
  const needsRanking = route.view === 'ranking' && (!snapshot || snapshot.ranking.loading)
  const restoredId = navigation.id
  let task
  if (needsCompany) task = selectCompany(route.code, { navigate: false, scroll: false })
  else if (needsRanking) task = openRanking({ navigate: false, scroll: false, visible: route.ranking.visible })
  const restoredEpoch = navigation.epoch
  await task
  if (navigation.id !== restoredId || navigation.epoch !== restoredEpoch) return
  $('stock-search').value = route.inputs['stock-search'] || ''
  if (route.searchOpen) renderSearch($('stock-search').value)
  else $('search-results').hidden = true
  window.scrollTo({ top: route.scroll, behavior: 'instant' })
  saveNavigation()
}

function goBack() {
  if (navigation.back) history.back()
  else {
    navigation.back = null
    openRanking({ navigate: false })
  }
}

window.addEventListener('popstate', event => { restoreNavigation(event.state) })
history.scrollRestoration = 'manual'
window.addEventListener('pagehide', () => saveNavigation())
document.addEventListener('input', () => saveNavigation())

function toast(text) {
  const el = $('toast')
  el.textContent = text
  el.classList.add('show')
  setTimeout(() => el.classList.remove('show'), 2200)
}

function dateText(value) { return escapeHtml(value || '—') }
function latestAnnual(rows) { const annual = annualRows(rows); return annual[annual.length - 1] || rows[0] || {} }

function renderSearch(query = '') {
  const results = searchStocks(state.stocks, query, 24)
  const box = $('search-results')
  box.innerHTML = results.map(stock => `
    <button class="search-result" data-code="${escapeHtml(stock.code)}" type="button">
      <span>
        <strong>${escapeHtml(stock.name)}</strong>
        <small>${escapeHtml(stock.code)}.HK · ${escapeHtml(stock.industry || stock.board || '主板')}</small>
      </span>
      <span class="result-right">
        <b>${escapeHtml(formatHkd(stock.market_cap))}</b>
        <em>${stock.stock_connect ? '港股通' : escapeHtml(stock.board || '港股')}</em>
      </span>
    </button>
  `).join('') || '<div class="empty">没有匹配的百亿港股公司</div>'
  box.hidden = false
  box.querySelectorAll('[data-code]').forEach(button => {
    button.onclick = () => selectCompany(button.dataset.code)
  })
}

function metric(label, value, note = '', tone = '') {
  return `<article class="metric"><span>${escapeHtml(label)}</span><strong class="${escapeHtml(tone)}">${escapeHtml(value)}</strong><small>${escapeHtml(note)}</small></article>`
}

function ratioText(numerator, denominator) {
  const top = Number(numerator)
  const bottom = Number(denominator)
  return Number.isFinite(top) && Number.isFinite(bottom) && bottom !== 0 ? `${finiteNumberText(top / bottom, 2)}×` : '—'
}

function lineChart(rows) {
  const annual = annualRows(rows).slice(-6)
  if (annual.length < 2) return '<div class="empty">年度财务数据不足</div>'
  const series = [
    { key: 'revenue', color: '#f2c975' },
    { key: 'net_profit', color: '#2ee6b8' },
  ]
  const all = annual.flatMap(row => series.map(item => Number(row[item.key]) || 0))
  const max = Math.max(...all, 1)
  const min = Math.min(...all, 0)
  const span = max - min || 1
  const w = 720
  const h = 240
  const px = 44
  const py = 22
  const chartH = h - py * 2
  const x = i => px + i / Math.max(1, annual.length - 1) * (w - px * 2)
  const y = value => py + (max - value) / span * chartH
  const grid = [0, 0.25, 0.5, 0.75, 1].map(v => `<line x1="${px}" y1="${py + v * chartH}" x2="${w - px}" y2="${py + v * chartH}" stroke="rgba(140,198,200,.12)"/>`).join('')
  const paths = series.map(item => {
    const points = annual.map((row, i) => `${x(i)},${y(Number(row[item.key]) || 0)}`).join(' ')
    const circles = annual.map((row, i) => `<circle cx="${x(i)}" cy="${y(Number(row[item.key]) || 0)}" r="4" fill="${item.color}"/>`).join('')
    return `<polyline points="${points}" fill="none" stroke="${item.color}" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" vector-effect="non-scaling-stroke"/>${circles}`
  }).join('')
  const labels = annual.map((row, i) => `<text x="${x(i)}" y="232" text-anchor="middle" class="axis-label">${escapeHtml(String(row.std_year || String(row.period || '').slice(0, 4)))}</text>`).join('')
  return `<svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" role="img" aria-label="营收和净利润年度趋势">${grid}${paths}${labels}</svg>`
}

function financeTable(rows) {
  const display = rows.slice(0, 16)
  if (!display.length) return '<div class="empty">暂无财务数据</div>'
  return `<div class="data-table-wrap"><table class="data-table"><thead><tr><th>报告期</th><th>营收(CNY)</th><th>同比</th><th>归母净利(CNY)</th><th>同比</th><th>ROE</th><th>毛利率</th><th>净利率</th><th>EPS</th></tr></thead><tbody>${display.map(row => `<tr><td>${escapeHtml(row.period_name || row.period)}</td><td>${formatMoney(row.revenue)}</td><td class="${classFor(row.revenue_yoy)}">${formatPercent(row.revenue_yoy)}</td><td>${formatMoney(row.net_profit)}</td><td class="${classFor(row.net_profit_yoy)}">${formatPercent(row.net_profit_yoy)}</td><td>${formatPercent(row.roe, false)}</td><td>${formatPercent(row.gross_margin, false)}</td><td>${formatPercent(row.net_margin, false)}</td><td>${finiteNumberText(row.eps, 2)}</td></tr>`).join('')}</tbody></table></div>`
}

function balancePanel(rows) {
  const latest = rows[0] || {}
  return `
    <div class="data-card">
      <h3>最新资产负债概览（人民币） · ${escapeHtml(latest.period_name || latest.period || '—')}</h3>
      <div class="mini-grid">
        ${metric('总资产', formatMoney(latest.assets))}
        ${metric('总负债', formatMoney(latest.liabilities))}
        ${metric('归母股东权益', formatMoney(latest.equity))}
        ${metric('资产负债率', formatPercent(latest.debt_ratio, false))}
        ${metric('流动比率', finiteNumberText(latest.current_ratio, 2))}
        ${metric('每股净资产', finiteNumberText(latest.bps, 2))}
      </div>
    </div>
    <div class="data-card">
      <h3>历史资产负债</h3>
      <div class="data-table-wrap"><table class="data-table"><thead><tr><th>报告期</th><th>总资产</th><th>总负债</th><th>归母权益</th><th>负债率</th><th>流动比率</th></tr></thead><tbody>${rows.slice(0, 16).map(row => `<tr><td>${escapeHtml(row.period_name || row.period)}</td><td>${formatMoney(row.assets)}</td><td>${formatMoney(row.liabilities)}</td><td>${formatMoney(row.equity)}</td><td>${formatPercent(row.debt_ratio, false)}</td><td>${finiteNumberText(row.current_ratio, 2)}</td></tr>`).join('')}</tbody></table></div>
    </div>
  `
}

function cashflowPanel(rows) {
  const latest = rows[0] || {}
  return `
    <div class="data-card">
      <h3>最新现金流（人民币） · ${escapeHtml(latest.period_name || latest.period || '—')}</h3>
      <div class="mini-grid">
        ${metric('经营现金流', formatMoney(latest.operating_cash_flow), '', classFor(latest.operating_cash_flow))}
        ${metric('投资现金流', formatMoney(latest.investing_cash_flow), '', classFor(latest.investing_cash_flow))}
        ${metric('融资现金流', formatMoney(latest.financing_cash_flow), '', classFor(latest.financing_cash_flow))}
        ${metric('每股经营现金流', finiteNumberText(latest.operating_cash_per_share, 2))}
        ${metric('净利现金比', ratioText(latest.operating_cash_flow, latest.net_profit))}
        ${metric('ROIC', formatPercent(latest.roic, false))}
      </div>
    </div>
    <div class="data-card">
      <h3>历史现金流</h3>
      <div class="data-table-wrap"><table class="data-table"><thead><tr><th>报告期</th><th>经营现金流</th><th>投资现金流</th><th>融资现金流</th><th>归母净利润</th><th>净利现金比</th></tr></thead><tbody>${rows.slice(0, 16).map(row => `<tr><td>${escapeHtml(row.period_name || row.period)}</td><td class="${classFor(row.operating_cash_flow)}">${formatMoney(row.operating_cash_flow)}</td><td class="${classFor(row.investing_cash_flow)}">${formatMoney(row.investing_cash_flow)}</td><td class="${classFor(row.financing_cash_flow)}">${formatMoney(row.financing_cash_flow)}</td><td>${formatMoney(row.net_profit)}</td><td>${ratioText(row.operating_cash_flow, row.net_profit)}</td></tr>`).join('')}</tbody></table></div>
    </div>
  `
}

function dividendPanel(rows, price) {
  if (!rows.length) return '<div class="data-card empty">暂无分红记录</div>'
  const currentPrice = Number(price)
  return `<div class="data-card"><h3>历年分红方案（港币口径）</h3><div class="dividend-list">${rows.slice(0, 40).map(row => {
    const adjCash = Number(row.adjusted_cash_hkd)
    const rawCash = Number(row.cash_hkd)
    const hasCash = !row.is_specie && row.cash_hkd != null && Number.isFinite(rawCash)
    const splitNote = Number(row.split_factor) > 1.0001 && Number.isFinite(adjCash)
      ? `（复权 HK$${adjCash.toFixed(3)}）`
      : ''
    const yieldText = hasCash && Number.isFinite(adjCash) && Number.isFinite(currentPrice) && currentPrice > 0
      ? ` · ${(adjCash / currentPrice * 100).toFixed(2)}%`
      : ''
    const rightBadge = row.is_specie
      ? '<b class="specie-tag">实物分派（不计现金率）</b>'
      : hasCash
        ? `<b>HK$${rawCash.toFixed(3)}${escapeHtml(splitNote)}${escapeHtml(yieldText)}</b>`
        : '<b>送转/拆合股</b>'
    return `<article class="dividend-item"><time>${escapeHtml(row.assign_period || '分红记录')}</time><div><strong>${escapeHtml(row.plan || '未披露方案')}</strong><p>${escapeHtml(row.progress || '—')} · 除净日 ${dateText(row.ex_date)} · 派息日 ${dateText(row.pay_date)}</p></div>${rightBadge}</article>`
  }).join('')}</div></div>`
}

function rankingDescription() {
  if (state.ranking.kind === 'dividend') {
    return `过去${state.ranking.years}个完整财年的复权每股现金分红(港币)年均值 ÷ 当前港币股价；不含实物分派，未分红年度按0计。`
  }
  if (state.ranking.kind === 'peg') {
    const growth = state.ranking.years === 1 ? '最近两个完整财年的归母净利润增长率' : `过去${state.ranking.years}个完整财年的归母净利润CAGR`
    return `PEG按从低到高排序：当前PE(TTM) ÷ ${growth}；不可计算项列于有效排名之后并注明原因。`
  }
  return '综合得分（0–100）：营收CAGR 30% + 归母净利润CAGR 30% + 平均ROE 30% + 盈利年份占比 10%（跨财年结日已对齐至标准财年）。'
}

function rankingFilterNumber(id, scale = 1) {
  const raw = $(id).value.trim()
  if (!raw) return null
  const value = Number(raw)
  return Number.isFinite(value) ? value * scale : null
}

function rankingFilterOptions() {
  const pegRanking = state.ranking.kind === 'peg'
  return {
    minMarketCap: rankingFilterNumber('ranking-cap-min', 1e8),
    maxMarketCap: rankingFilterNumber('ranking-cap-max', 1e8),
    minPeg: pegRanking ? rankingFilterNumber('ranking-peg-min') : null,
    maxPeg: pegRanking ? rankingFilterNumber('ranking-peg-max') : null,
    stockConnectOnly: state.ranking.stockConnectOnly,
  }
}

function rankingRow(row) {
  const { value, label } = rankingValueText(state.ranking.kind, row)
  const details = rankingMetricText(state.ranking.kind, row, state.ranking.years)
  const connectTag = row.stock_connect ? '<span class="inline-tag">港股通</span>' : ''
  return `<button class="ranking-row" data-ranking-code="${escapeHtml(row.code)}" type="button"><span class="ranking-position">${finiteNumberText(row.rank)}</span><span class="ranking-company"><strong>${escapeHtml(row.name)}${connectTag}</strong><small>${escapeHtml(row.code)}.HK · ${escapeHtml(row.industry || row.board || '主板')}</small><em>${escapeHtml(details)}</em></span><span class="ranking-value"><strong>${escapeHtml(value)}</strong><small>${escapeHtml(label)}</small></span></button>`
}

function renderRanking() {
  if (state.ranking.loading) return
  $('ranking-description').textContent = rankingDescription()
  const filtered = filterRankingRows(state.ranking.rows, $('ranking-search').value, rankingFilterOptions())
  const visible = filtered.slice(0, state.ranking.visible)
  const endYear = state.ranking.meta?.end_year || '—'
  const scopeTag = state.ranking.stockConnectOnly ? '（仅港股通）' : ''
  if (state.ranking.kind === 'peg') {
    const valid = filtered.filter(row => row.peg != null).length
    $('ranking-status').textContent = `统计截至${endYear}财年${scopeTag} · ${valid.toLocaleString()}家可计算PEG · ${(filtered.length - valid).toLocaleString()}家不可计算（列于后部）`
  } else {
    $('ranking-status').textContent = `统计截至${endYear}财年${scopeTag} · ${filtered.length.toLocaleString()}家百亿港股公司符合完整数据要求`
  }
  $('ranking-list').innerHTML = visible.map(rankingRow).join('') || '<div class="data-card empty">没有符合条件的公司</div>'
  $('ranking-more').hidden = visible.length >= filtered.length
}

function syncRankingControls() {
  document.querySelectorAll('[data-ranking-kind]').forEach(button => button.classList.toggle('active', button.dataset.rankingKind === state.ranking.kind))
  document.querySelectorAll('[data-ranking-years]').forEach(button => button.classList.toggle('active', Number(button.dataset.rankingYears) === state.ranking.years))
  $('ranking-peg-range').hidden = state.ranking.kind !== 'peg'
  $('ranking-connect-only').setAttribute('aria-pressed', String(state.ranking.stockConnectOnly))
  $('ranking-filter-note').textContent = state.ranking.kind === 'peg'
    ? 'PEG区间使用当前所选1/3/5/10年归母净利润增长口径；PE(TTM)、增长率、公式和起止财年利润（人民币）逐行展示。'
    : '默认池已覆盖总市值≥100亿港元港股；市值/股价/分红为港元，财报金额为人民币（东方财富统一折算口径）。'
}

async function loadRanking({ visible = 100 } = {}) {
  if (!state.ready) return
  syncRankingControls()
  const kind = state.ranking.kind
  const key = `${kind}-${state.ranking.years}`
  const requestId = ++state.ranking.requestId
  state.ranking.visible = visible
  state.ranking.rows = []
  state.ranking.meta = null
  state.ranking.loading = true
  $('ranking-status').textContent = '正在载入排名…'
  $('ranking-list').innerHTML = '<div class="loading-card compact"><div class="spinner"></div><strong>计算结果加载中</strong></div>'
  $('ranking-more').hidden = true
  try {
    let payload = state.ranking.cache.get(key)
    if (!payload) {
      const response = await fetch(rankingUrl(basePath, kind, state.ranking.years))
      if (!response.ok) throw new Error(`排名数据返回 ${response.status}`)
      payload = await response.json()
      if (state.ranking.requestId !== requestId) return
      state.ranking.cache.set(key, payload)
    }
    if (state.ranking.requestId !== requestId) return
    const ranked = rankRankingRows(payload.rows || [], kind)
    state.ranking.rows = joinRankingRows(ranked, state.stocks)
    state.ranking.meta = payload.meta || null
    state.ranking.loading = false
    renderRanking()
  } catch (error) {
    if (state.ranking.requestId !== requestId) return
    state.ranking.loading = false
    $('ranking-status').textContent = '排名载入失败'
    $('ranking-list').innerHTML = `<div class="error-card"><strong>暂时无法读取排名</strong><p>${escapeHtml(error.message)}</p></div>`
  }
}

async function openRanking({ navigate = true, scroll = true, visible = 100 } = {}) {
  if (!state.ready) {
    toast('市场目录仍在载入，请稍候')
    return
  }
  beginNavigation('ranking', null, navigate)
  $('loading').hidden = true
  $('error-view').hidden = true
  $('company-view').hidden = true
  $('ranking-view').hidden = false
  if (scroll) window.scrollTo({ top: Math.max(0, $('ranking-view').offsetTop - 78), behavior: 'instant' })
  await loadRanking({ visible })
}

async function selectCompany(code, { navigate = true, scroll = true } = {}) {
  beginNavigation('company', code, navigate)
  const requestId = ++state.companyRequest
  state.ranking.requestId += 1
  state.ranking.loading = false
  $('ranking-view').hidden = true
  $('search-results').hidden = true
  $('stock-search').value = ''
  $('company-view').hidden = true
  $('error-view').hidden = true
  $('loading').hidden = false
  if (scroll) window.scrollTo({ top: Math.max(0, $('company-back').offsetTop - 90), behavior: 'instant' })
  try {
    const response = await fetch(shardUrl(basePath, code))
    if (!response.ok) throw new Error(`公司数据返回 ${response.status}`)
    const data = await response.json()
    if (state.companyRequest !== requestId) return false
    state.activeCode = code
    state.data = data
    const stock = data.stock
    const latest = data.financials[0] || {}
    const highlights = deriveHighlights(data)
    $('stock-exchange').textContent = stock.board || '主板'
    $('stock-connect').hidden = !stock.stock_connect
    $('stock-industry').textContent = stock.industry || '未分类'
    $('stock-fy').textContent = stock.fiscal_year_end ? `财年结日 ${stock.fiscal_year_end}` : '财年结日 —'
    $('stock-name').textContent = stock.name
    $('stock-en-name').textContent = stock.en_name || ''
    $('stock-code').textContent = stock.secucode
    $('stock-listing').textContent = stock.listing_date ? `上市 ${stock.listing_date}` : ''
    $('stock-price').textContent = stock.price == null ? '—' : `HK$${finiteNumberText(stock.price, 2)}`
    $('stock-change').textContent = stock.change_pct == null ? '' : formatPercent(stock.change_pct)
    $('stock-change').className = classFor(stock.change_pct)
    const hkCapText = stock.hk_market_cap && Math.abs(stock.hk_market_cap - stock.market_cap) > 1e8
      ? `（港股市值 ${formatHkd(stock.hk_market_cap)}）`
      : ''
    $('stock-mcap').textContent = `总市值 ${formatHkd(stock.market_cap)}${hkCapText}`
    $('stock-pe').textContent = `PE(TTM) ${finiteNumberText(stock.pe_ratio, 2)} · PB ${finiteNumberText(stock.pb_ratio, 2)}`
    $('latest-period').textContent = `最新报告：${latest.period_name || latest.period || '—'}`

    const annual = latestAnnual(data.financials)
    const annualYear = annual.std_year || String(annual.period || '').slice(0, 4) || '—'
    const lastDivYield = highlights.lastAdjustedCashHkd != null && stock.price > 0
      ? `单次股息率 ${(highlights.lastAdjustedCashHkd / stock.price * 100).toFixed(2)}%`
      : (highlights.lastDividendPeriod || '已实施现金分红')
    $('highlights').innerHTML =
      metric('营业收入 (CNY)', formatMoney(highlights.revenue), `同比 ${formatPercent(latest.revenue_yoy)}`, classFor(latest.revenue_yoy))
      + metric('归母净利润 (CNY)', formatMoney(highlights.netProfit), `同比 ${formatPercent(latest.net_profit_yoy)}`, classFor(latest.net_profit_yoy))
      + metric('加权ROE', formatPercent(highlights.roe, false), `最新年报 ${annualYear}财年`)
      + metric('最近现金分红', highlights.lastCashHkd == null ? '—' : `HK$${finiteNumberText(highlights.lastCashHkd, 3)}`, `${highlights.lastDividendPeriod || '每股'} · ${lastDivYield}`)

    $('profit-chart').innerHTML = lineChart(data.financials)
    $('panel-overview').innerHTML = `<div class="data-card"><h3>主要财务指标（人民币口径）</h3>${financeTable(data.financials)}</div>`
    $('panel-balance').innerHTML = balancePanel(data.financials)
    $('panel-cashflow').innerHTML = cashflowPanel(data.financials)
    $('panel-dividend').innerHTML = dividendPanel(data.dividends, stock.price)
    $('loading').hidden = true
    $('company-view').hidden = false
    saveNavigation()
    return true
  } catch (error) {
    if (state.companyRequest !== requestId) return false
    $('loading').hidden = true
    $('error-view').hidden = false
    $('error-message').textContent = error.message
    return false
  }
}

async function init() {
  try {
    const response = await fetch(`${basePath}data/stocks.json`)
    if (!response.ok) throw new Error(`市场目录返回 ${response.status}`)
    const payload = await response.json()
    state.stocks = payload.stocks || []
    $('data-count').textContent = `${state.stocks.length.toLocaleString()} 家百亿港股`
    $('generated-at').textContent = `更新于 ${payload.meta?.generated_at?.replace('T', ' ').replace('Z', ' UTC') || '—'}`
    const query = new URLSearchParams(location.search)
    const rawCode = query.get('code')
    const requested = rawCode && /^\d+$/.test(rawCode) ? rawCode.padStart(5, '0') : rawCode
    const preferred = requested && state.stocks.some(x => x.code === requested)
      ? requested
      : (state.stocks.find(x => x.code === '00700')?.code || state.stocks[0]?.code)
    if (!preferred) throw new Error('市场目录为空')
    state.ready = true
    $('stock-search').disabled = false
    $('ranking-open').disabled = false
    if (history.state?.hkshareNavigation) {
      await restoreNavigation(history.state)
    } else if (query.get('view') === 'ranking') {
      const kind = query.get('kind')
      const years = Number(query.get('years'))
      if (['dividend', 'performance', 'peg'].includes(kind)) state.ranking.kind = kind
      if ([1, 3, 5, 10].includes(years)) state.ranking.years = years
      await openRanking({ navigate: false })
    } else {
      await selectCompany(preferred, { navigate: false })
    }
  } catch (error) {
    $('loading').hidden = true
    $('error-view').hidden = false
    $('error-message').textContent = error.message
  }
}

$('stock-search').addEventListener('input', event => renderSearch(event.target.value))
$('stock-search').addEventListener('focus', event => renderSearch(event.target.value))
document.addEventListener('click', event => { if (!event.target.closest('.search-wrap')) $('search-results').hidden = true })
$('tabs').addEventListener('click', event => {
  const button = event.target.closest('[data-tab]')
  if (!button) return
  restoreTab(button.dataset.tab)
  saveNavigation()
})
$('company-back').addEventListener('click', goBack)
$('ranking-open').addEventListener('click', () => openRanking())
$('ranking-close').addEventListener('click', goBack)
$('ranking-types').addEventListener('click', event => {
  const button = event.target.closest('[data-ranking-kind]')
  if (!button) return
  state.ranking.kind = button.dataset.rankingKind
  loadRanking()
})
$('ranking-years').addEventListener('click', event => {
  const button = event.target.closest('[data-ranking-years]')
  if (!button) return
  state.ranking.years = Number(button.dataset.rankingYears)
  loadRanking()
})
const rankingFilterIds = ['ranking-search', 'ranking-cap-min', 'ranking-cap-max', 'ranking-peg-min', 'ranking-peg-max']
rankingFilterIds.forEach(id => $(id).addEventListener('input', () => { state.ranking.visible = 100; renderRanking() }))
$('ranking-connect-only').addEventListener('click', () => {
  state.ranking.stockConnectOnly = !state.ranking.stockConnectOnly
  state.ranking.visible = 100
  syncRankingControls()
  renderRanking()
  saveNavigation()
})
$('ranking-filter-reset').addEventListener('click', () => {
  rankingFilterIds.forEach(id => { $(id).value = '' })
  state.ranking.stockConnectOnly = false
  state.ranking.visible = 100
  syncRankingControls()
  renderRanking()
  saveNavigation()
})
$('ranking-list').addEventListener('click', event => {
  const button = event.target.closest('[data-ranking-code]')
  if (button) selectCompany(button.dataset.rankingCode)
})
$('ranking-more').addEventListener('click', () => { state.ranking.visible += 100; renderRanking() })
if ('serviceWorker' in navigator && location.hostname !== '127.0.0.1' && location.hostname !== 'localhost') {
  window.addEventListener('load', () => navigator.serviceWorker.register(`${basePath}sw.js`).catch(() => {}))
}
init()
