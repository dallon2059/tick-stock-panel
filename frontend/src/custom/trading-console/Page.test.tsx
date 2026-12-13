// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { KlineRow, TradeLogRecord } from '@/lib/api'
import { TradingConsole } from './Page'

const state = vi.hoisted(() => ({
  klineError: false,
  trades: [] as {
    id: string
    symbol: string
    side: 'buy' | 'sell'
    trade_date: string
    trade_time?: string | null
    price: number
    quantity: number
    fee?: number | null
    note?: string | null
  }[],
}))

function makeRows(days = 130): KlineRow[] {
  const out: KlineRow[] = []
  const start = Date.UTC(2026, 0, 1)
  for (let i = 0; i < days; i++) {
    const date = new Date(start + i * 86_400_000).toISOString().slice(0, 10)
    const close = 10 + i * 0.01
    out.push({
      date,
      open: close,
      high: close + 0.05,
      low: close - 0.05,
      close,
      raw_close: close,
      volume: 1000 + i,
      amount: 2e8,
      turnover_rate: 1.2,
      vol_ratio_5d: 1.1,
      amplitude: 0.01,
    })
  }
  return out
}

vi.mock('@/lib/api', () => ({
  api: {
    klineDaily: async (symbol: string) => {
      if (state.klineError) throw new Error('日K数据源获取失败，请检查数据源配置或稍后重试')
      return { symbol, name: symbol === '600000.SH' ? '浦发银行' : '银行ETF', rows: makeRows(), quote_freshness: null }
    },
    stockAnalysisLevels: async () => ({
      close: 11.29,
      levels: {
        sr: [
          { value: 10.5, label: '成交密集区', type: 'sr', side: 'support', strength: 'medium' },
          { value: 12.5, label: '成交密集区', type: 'sr', side: 'resistance', strength: 'medium' },
        ],
        pivot: [], extreme: [], boll: [], keltner_s: [], keltner_m: [], keltner_l: [],
        atr_stop: [], gap: [], fib: [], round: [],
      },
      series: {},
      dates: [],
    }),
    tradeLogTrades: async () => ({ trades: [...state.trades] }),
    createTradeLog: async (payload: Omit<TradeLogRecord, 'id' | 'created_at'>) => {
      const record = { id: `t${state.trades.length + 1}`, created_at: '2026-12-12T00:00:00Z', ...payload }
      state.trades.push(record)
      return record
    },
    updateTradeLog: async (id: string, payload: Omit<TradeLogRecord, 'id' | 'created_at'>) => {
      const index = state.trades.findIndex(item => item.id === id)
      const record = { ...state.trades[index], ...payload, id }
      state.trades[index] = record
      return record
    },
    deleteTradeLog: async (id: string) => {
      state.trades = state.trades.filter(item => item.id !== id)
      return { deleted: true, id }
    },
  },
}))

vi.mock('@/components/financials/StockFinancialSearch', () => ({
  StockFinancialSearch: ({ onSelect }: { onSelect: (symbol: string, name: string) => void }) => (
    <button type="button" onClick={() => onSelect('600000.SH', '浦发银行')}>选择浦发银行</button>
  ),
}))

vi.mock('@/components/stock-analysis/AnalysisKChart', () => ({
  AnalysisKChart: ({ rows, markers }: {
    rows: { date: string }[]
    markers?: { label?: string; value?: number }[]
  }) => (
    <div data-testid="kline-chart">
      {`${rows.length}|${(markers ?? []).map(item => `${item.label}@${item.value}`).join(',')}`}
    </div>
  ),
}))

vi.mock('@/components/StockIntradayChart', () => ({
  StockIntradayChart: ({ symbol }: { symbol: string }) => <div data-testid="intraday-chart">{symbol}</div>,
}))

vi.mock('./MinuteKlineChart', () => ({
  MinuteKlineChart: ({ symbol, period, focus }: {
    symbol: string
    period: number
    focus?: { date: string; time: string } | null
  }) => (
    <div data-testid="minute-chart">{`${symbol}@${period}${focus ? `|${focus.date} ${focus.time}` : ''}`}</div>
  ),
}))

let host: HTMLDivElement
let root: Root
let client: QueryClient

/** Node 22 的全局 localStorage 是残缺实现, 页面又直接使用全局名; 测试里换成一版内存存储。 */
function installMemoryStorage(): Storage {
  const map = new Map<string, string>()
  const storage: Storage = {
    get length() { return map.size },
    clear: () => map.clear(),
    getItem: key => map.get(key) ?? null,
    key: index => [...map.keys()][index] ?? null,
    removeItem: key => { map.delete(key) },
    setItem: (key, value) => { map.set(key, String(value)) },
  }
  Object.defineProperty(globalThis, 'localStorage', { value: storage, configurable: true })
  return storage
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  installMemoryStorage()
  state.klineError = false
  state.trades = []
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity, gcTime: Infinity } } })
})

afterEach(async () => {
  await act(async () => root.unmount())
  client.clear()
  host.remove()
})

async function settle() {
  for (let i = 0; i < 6; i++) {
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
  }
}

async function render() {
  await act(async () => {
    root.render(
      <QueryClientProvider client={client}>
        <TradingConsole />
      </QueryClientProvider>,
    )
  })
  await settle()
}

async function selectStock() {
  const button = [...document.querySelectorAll('button')].find(item => item.textContent === '选择浦发银行')!
  await act(async () => button.click())
  await settle()
}

function setInputValue(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
  setter.call(input, value)
  input.dispatchEvent(new Event('input', { bubbles: true }))
}

it('未选标的时展示空状态，不渲染假数据', async () => {
  await render()
  expect(document.body.textContent).toContain('选择一只股票开始决策')
  expect(document.querySelector('[data-testid="kline-chart"]')).toBeNull()
})

it('选股后展示报价条、关键价位与成交面板', async () => {
  await render()
  await selectStock()

  const text = document.body.textContent!
  expect(text).toContain('浦发银行')
  expect(text).toContain('今开')
  expect(text).toContain('关键价位')
  expect(text).toContain('成交记录')
  expect(document.querySelector('[data-testid="kline-chart"]')!.textContent).toContain('130|')
})

it('已有成交记录时在图上标注 B/S 并展示每笔盈亏', async () => {
  state.trades = [
    { id: 'b1', symbol: '600000.SH', side: 'buy', trade_date: '2026-04-01', price: 10, quantity: 100, fee: 0 },
    { id: 's1', symbol: '600000.SH', side: 'sell', trade_date: '2026-04-02', price: 11, quantity: 100, fee: 0 },
  ]
  await render()
  await selectStock()

  expect(document.querySelector('[data-testid="kline-chart"]')!.textContent).toContain('B@10,S@11')
  const text = document.body.textContent!
  expect(text).toContain('已实现盈亏')
  expect(text).toContain('+100.00')
})

it('录入成交后写入记录并刷新面板', async () => {
  await render()
  await selectStock()

  const addButton = [...document.querySelectorAll('button')].find(item => item.textContent === '录入成交')!
  await act(async () => addButton.click())

  const inputs = [...document.querySelectorAll('input')] as HTMLInputElement[]
  // 字段顺序: 日期 / 时间 / 成交价 / 数量 / 费用 / 备注
  await act(async () => {
    setInputValue(inputs[2], '9.5')
    setInputValue(inputs[3], '200')
  })
  const saveButton = [...document.querySelectorAll('button')].find(item => item.textContent === '保存')!
  await act(async () => saveButton.click())
  await settle()

  expect(state.trades).toHaveLength(1)
  expect(state.trades[0]).toMatchObject({ symbol: '600000.SH', side: 'buy', price: 9.5, quantity: 200 })
  expect(document.body.textContent).toContain('9.50 × 200')
})

it('日K失败时展示后端原文与排查指引', async () => {
  state.klineError = true
  await render()
  await selectStock()

  const text = document.body.textContent!
  expect(text).toContain('日K数据加载失败')
  expect(text).toContain('日K数据源获取失败')
  expect(document.querySelector('[data-testid="kline-chart"]')).toBeNull()
})

it('切到分时后渲染分时图并保留标的', async () => {
  await render()
  await selectStock()

  const tab = [...document.querySelectorAll('button')].find(item => item.textContent === '分时')!
  await act(async () => tab.click())
  await settle()
  expect(document.querySelector('[data-testid="intraday-chart"]')!.textContent).toBe('600000.SH')
})

it('切到分钟K后默认 1 分钟图并可按周期切换', async () => {
  await render()
  await selectStock()

  const tab = [...document.querySelectorAll('button')].find(item => item.textContent === '分钟K')!
  await act(async () => tab.click())
  await settle()
  expect(document.querySelector('[data-testid="minute-chart"]')!.textContent).toBe('600000.SH@1')

  const fifteen = [...document.querySelectorAll('button')].find(item => item.textContent === '15分')!
  await act(async () => fifteen.click())
  await settle()
  expect(document.querySelector('[data-testid="minute-chart"]')!.textContent).toBe('600000.SH@15')
})

it('点击成交记录切到分钟K并定位到该笔成交', async () => {
  state.trades = [
    { id: 'b1', symbol: '600000.SH', side: 'buy', trade_date: '2026-04-01', trade_time: '09:46', price: 10, quantity: 100, fee: 0 },
  ]
  await render()
  await selectStock()

  // 行内「编辑」按钮不应触发跳转
  const edit = [...document.querySelectorAll('button')].find(item => item.textContent === '编辑')!
  await act(async () => edit.click())
  await settle()
  expect(document.querySelector('[data-testid="minute-chart"]')).toBeNull()

  const cancel = [...document.querySelectorAll('button')].find(item => item.textContent === '取消')!
  await act(async () => cancel.click())
  await settle()

  const row = [...document.querySelectorAll('[role="button"]')]
    .find(item => item.textContent?.includes('2026-04-01 09:46'))!
  await act(async () => (row as HTMLElement).click())
  await settle()
  expect(document.querySelector('[data-testid="minute-chart"]')!.textContent).toBe('600000.SH@1|2026-04-01 09:46')
})
