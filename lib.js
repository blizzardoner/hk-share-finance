const compact = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 })

export function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>'"]/g, character => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;',
  })[character])
}

export function finiteNumberText(value, digits = null, fallback = '—') {
  if (value === null || value === undefined || value === '') return fallback
  const number = Number(value)
  if (!Number.isFinite(number)) return fallback
  return digits === null ? String(number) : number.toFixed(digits)
}

export function formatMoney(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '—'
  const n = Number(value)
  const abs = Math.abs(n)
  if (abs >= 1e8) return `${(n / 1e8).toFixed(2)}亿`
  if (abs >= 1e4) return `${(n / 1e4).toFixed(2)}万`
  return compact.format(n)
}

export function formatHkd(value) {
  const base = formatMoney(value)
  return base === '—' ? base : `${base}港元`
}

export function formatPercent(value, signed = true) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '—'
  const n = Number(value)
  return `${signed && n > 0 ? '+' : ''}${n.toFixed(2)}%`
}

export function annualRows(rows = []) {
  return rows
    .filter(row => row.is_annual === true || row.date_type === '001' || String(row.period_name || '').includes('年报'))
    .sort((a, b) => String(a.std_period || a.period || '').localeCompare(String(b.std_period || b.period || '')))
}

export function deriveHighlights(data) {
  const latest = data.financials?.[0] || {}
  const implementedCash = (data.dividends || []).find(
    item => item.progress?.includes('实施') && !item.is_specie && item.cash_hkd != null,
  ) || {}
  return {
    revenue: latest.revenue ?? null,
    netProfit: latest.net_profit ?? null,
    roe: latest.roe ?? null,
    lastCashHkd: implementedCash.cash_hkd ?? null,
    lastAdjustedCashHkd: implementedCash.adjusted_cash_hkd ?? implementedCash.cash_hkd ?? null,
    lastDividendPeriod: implementedCash.assign_period ?? null,
  }
}

export function shardUrl(basePath, code) {
  const base = basePath.endsWith('/') ? basePath : `${basePath}/`
  return `${base}data/companies/${code.slice(0, 2)}/${code}.json`
}

export function rankingUrl(basePath, kind, years) {
  const base = basePath.endsWith('/') ? basePath : `${basePath}/`
  return `${base}data/rankings/${kind}-${years}.json`
}

export function joinRankingRows(rows, stocks) {
  const byCode = new Map(stocks.map(stock => [stock.code, stock]))
  return rows.flatMap(row => {
    const stock = byCode.get(row.code)
    return stock ? [{ ...stock, ...row }] : []
  })
}

export function filterRankingRows(rows, query, {
  minMarketCap = null,
  maxMarketCap = null,
  minPeg = null,
  maxPeg = null,
  stockConnectOnly = false,
} = {}) {
  const needle = String(query || '').trim().toLowerCase()
  const numericNeedle = /^\d+$/.test(needle) ? needle.padStart(5, '0') : null
  const inRange = (value, min, max) => {
    const active = min !== null || max !== null
    if (!active) return true
    const number = Number(value)
    if (value === null || value === undefined || !Number.isFinite(number)) return false
    return (min === null || number >= min) && (max === null || number <= max)
  }
  return rows.filter(row => {
    if (stockConnectOnly && !row.stock_connect) return false
    if (needle) {
      const hay = `${row.code} ${row.name} ${row.en_name || ''} ${row.industry || ''}`.toLowerCase()
      if (!hay.includes(needle) && !(numericNeedle && row.code === numericNeedle)) return false
    }
    return inRange(row.market_cap, minMarketCap, maxMarketCap) && inRange(row.peg, minPeg, maxPeg)
  })
}

export function rankRankingRows(rows, kind) {
  const metric = kind === 'dividend' ? 'yield' : kind === 'peg' ? 'peg' : 'score'
  let prior = null
  let rank = 0
  return rows.map((row, index) => {
    const raw = row[metric]
    const value = Number(raw)
    if (raw === null || raw === undefined || !Number.isFinite(value)) return { ...row, rank: null }
    if (prior === null || value !== prior) rank = index + 1
    prior = value
    return { ...row, rank }
  })
}

export function rankingMetricText(kind, row, years) {
  const valuation = `总市值 ${formatHkd(row.market_cap)}`
  if (kind === 'peg') {
    const growthLabel = years === 1 ? '1年归母净利增长率' : `${years}年归母净利CAGR`
    const pe = row.pe_ratio == null ? '—' : Number(row.pe_ratio).toFixed(2)
    const growth = row.profit_growth_pct == null ? '—' : `${Number(row.profit_growth_pct).toFixed(2)}%`
    const result = row.peg == null
      ? `PEG不可计算（${row.invalid_reason || '数据不足'}）`
      : `PEG ${Number(row.peg).toFixed(2)}`
    return `${valuation} · PE(TTM) ${pe} ÷ ${growthLabel} ${growth} = ${result} · 归母净利润(人民币)：${row.start_year}财年 ${formatMoney(row.start_profit)} → ${row.end_year}财年 ${formatMoney(row.end_profit)}`
  }
  if (kind === 'dividend') {
    const price = row.price == null ? '—' : `HK$${Number(row.price).toFixed(2)}`
    const avgDps = row.avg_dps_hkd == null ? '—' : `HK$${Number(row.avg_dps_hkd).toFixed(3)}`
    return `${valuation} · ${years}年中${row.dividend_years}年现金分红 · 年均复权每股派息 ${avgDps} · 当前价 ${price}`
  }
  return `${valuation} · ${years}年营收CAGR ${formatPercent(row.revenue_cagr, true)} · 归母净利CAGR ${formatPercent(row.profit_cagr, true)} · 平均ROE ${formatPercent(row.avg_roe, false)} · 盈利${row.profitable_years}/${years}年`
}

export function rankingValueText(kind, row) {
  if (kind === 'peg') {
    return row.peg == null
      ? { value: '—', label: '不可计算' }
      : { value: Number(row.peg).toFixed(2), label: 'PEG' }
  }
  if (kind === 'dividend') {
    const value = row.yield == null ? '—' : `${Number(row.yield).toFixed(2)}%`
    return { value, label: '平均分红率' }
  }
  return { value: Number(row.score).toFixed(1), label: '综合得分' }
}

export function searchStocks(stocks, query, limit = 30) {
  const needle = String(query || '').trim().toLowerCase()
  if (!needle) return stocks.slice(0, limit)
  const numericNeedle = /^\d+$/.test(needle) ? needle.padStart(5, '0') : null
  return stocks
    .filter(stock => {
      const hay = `${stock.code} ${stock.name} ${stock.en_name || ''} ${stock.industry || ''}`.toLowerCase()
      return hay.includes(needle) || Boolean(numericNeedle && stock.code === numericNeedle)
    })
    .slice(0, limit)
}

export function classFor(value) {
  return Number(value) > 0 ? 'positive' : Number(value) < 0 ? 'negative' : ''
}
