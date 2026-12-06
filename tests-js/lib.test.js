import assert from 'node:assert/strict'
import test from 'node:test'

import {
  annualRows,
  deriveHighlights,
  escapeHtml,
  filterRankingRows,
  formatHkd,
  formatMoney,
  formatPercent,
  joinRankingRows,
  rankRankingRows,
  rankingMetricText,
  rankingUrl,
  rankingValueText,
  searchStocks,
  shardUrl,
} from '../public/lib.js'

test('escapeHtml neutralizes HTML meta-characters', () => {
  assert.equal(escapeHtml(`<img src="x" onerror='1'>&`), '&lt;img src=&quot;x&quot; onerror=&#39;1&#39;&gt;&amp;')
})

test('formatMoney and formatHkd format billions and ten-thousands cleanly', () => {
  assert.equal(formatMoney(3039882641682), '30398.83亿')
  assert.equal(formatHkd(3039882641682), '30398.83亿港元')
  assert.equal(formatMoney(null), '—')
  assert.equal(formatPercent(15.854), '+15.85%')
  assert.equal(formatPercent(-3.2), '-3.20%')
})

test('annualRows uses is_annual flag so non-December fiscal years are included', () => {
  const rows = [
    { period: '2026-09-30', std_period: '2026-06-30', is_annual: false },
    { period: '2026-03-31', std_period: '2025-12-31', is_annual: true },
    { period: '2025-03-31', std_period: '2024-12-31', is_annual: true },
  ]
  assert.deepEqual(annualRows(rows).map(r => r.period), ['2025-03-31', '2026-03-31'])
})

test('deriveHighlights picks latest implemented cash dividend and ignores specie', () => {
  const highlights = deriveHighlights({
    financials: [{ revenue: 751e9, net_profit: 224e9, roe: 21.13 }],
    dividends: [
      { progress: '实施分配', is_specie: true, cash_hkd: null },
      { progress: '董事会决议通过', is_specie: false, cash_hkd: 6.0, adjusted_cash_hkd: 6.0 },
      { progress: '实施分配', is_specie: false, cash_hkd: 5.3, adjusted_cash_hkd: 5.3 },
    ],
  })
  assert.equal(highlights.lastCashHkd, 5.3)
  assert.equal(highlights.roe, 21.13)
})

test('searchStocks matches unpadded numeric codes, English names, and industries', () => {
  const stocks = [
    { code: '00700', name: '腾讯控股', en_name: 'Tencent Holdings', industry: '软件服务' },
    { code: '09988', name: '阿里巴巴-W', en_name: 'Alibaba Group', industry: '专业零售' },
  ]
  assert.deepEqual(searchStocks(stocks, '700').map(s => s.code), ['00700'])
  assert.deepEqual(searchStocks(stocks, 'alibaba').map(s => s.code), ['09988'])
  assert.deepEqual(searchStocks(stocks, '软件').map(s => s.code), ['00700'])
})

test('filterRankingRows supports market cap, PEG range, and stockConnectOnly toggle', () => {
  const rows = joinRankingRows(
    [
      { code: '00700', peg: 0.70, pe_ratio: 11.11, profit_growth_pct: 15.85, start_year: 2024, end_year: 2025, start_profit: 194e9, end_profit: 224e9 },
      { code: '01913', peg: 0.90, pe_ratio: 12.0, profit_growth_pct: 13.33, start_year: 2024, end_year: 2025, start_profit: 6e9, end_profit: 7e9 },
      { code: '01810', peg: null, invalid_reason: '市盈率(TTM)非正' },
    ],
    [
      { code: '00700', name: '腾讯控股', market_cap: 3000e9, stock_connect: true, industry: '软件服务' },
      { code: '01913', name: '普拉达', market_cap: 150e9, stock_connect: false, industry: '纺织服饰' },
      { code: '01810', name: '小米集团-W', market_cap: 800e9, stock_connect: true, industry: '资讯科技器材' },
    ],
  )
  const connectOnly = filterRankingRows(rows, '', { stockConnectOnly: true })
  assert.deepEqual(connectOnly.map(r => r.code), ['00700', '01810'])

  const pegFiltered = filterRankingRows(rows, '', { minPeg: 0.5, maxPeg: 1.0, minMarketCap: 1000e9 })
  assert.deepEqual(pegFiltered.map(r => r.code), ['00700'])

  const ranked = rankRankingRows(rows, 'peg')
  assert.deepEqual(ranked.map(r => r.rank), [1, 2, null])

  const pegText = rankingMetricText('peg', ranked[0], 1)
  assert.match(pegText, /PE\(TTM\) 11\.11 ÷ 1年归母净利增长率 15\.85% = PEG 0\.70/)
  assert.equal(rankingValueText('peg', ranked[2]).label, '不可计算')
})

test('shardUrl and rankingUrl build subpath-safe URLs', () => {
  assert.equal(shardUrl('/hk-share-finance/', '00700'), '/hk-share-finance/data/companies/00/00700.json')
  assert.equal(rankingUrl('/hk-share-finance', 'peg', 5), '/hk-share-finance/data/rankings/peg-5.json')
})
