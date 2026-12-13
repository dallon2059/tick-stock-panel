import { describe, expect, it } from 'vitest'
import type { TradeLogRecord } from '@/lib/api'
import { computeTrades } from './trades'

function trade(partial: Partial<TradeLogRecord> & Pick<TradeLogRecord, 'id' | 'side' | 'price' | 'quantity'>): TradeLogRecord {
  return {
    symbol: '601398.SH',
    trade_date: '2026-12-10',
    fee: 0,
    ...partial,
  }
}

describe('computeTrades', () => {
  it('一次买一次卖: 费用进成本/冲减收入', () => {
    const summary = computeTrades([
      trade({ id: 'b1', side: 'buy', price: 10, quantity: 100, fee: 5 }),
      trade({ id: 's1', side: 'sell', price: 11, quantity: 100, fee: 5, trade_date: '2026-12-11' }),
    ])
    expect(summary.roundTrips).toHaveLength(1)
    expect(summary.roundTrips[0].cost).toBeCloseTo(1005)
    expect(summary.roundTrips[0].proceeds).toBeCloseTo(1095)
    expect(summary.roundTrips[0].pnl).toBeCloseTo(90)
    expect(summary.realizedPnl).toBeCloseTo(90)
    expect(summary.openQuantity).toBe(0)
  })

  it('分批卖出按 FIFO 匹配最早买入', () => {
    const summary = computeTrades([
      trade({ id: 'b1', side: 'buy', price: 10, quantity: 100, trade_date: '2026-12-01' }),
      trade({ id: 'b2', side: 'buy', price: 12, quantity: 100, trade_date: '2026-12-02' }),
      trade({ id: 's1', side: 'sell', price: 11, quantity: 150, trade_date: '2026-12-03' }),
    ])
    expect(summary.roundTrips[0].quantity).toBe(150)
    expect(summary.roundTrips[0].cost).toBeCloseTo(100 * 10 + 50 * 12)
    expect(summary.roundTrips[0].buyDates).toEqual(['2026-12-01', '2026-12-02'])
    expect(summary.openQuantity).toBe(50)
    expect(summary.openCost).toBeCloseTo(50 * 12)
  })

  it('卖出多于持仓时, 超出部分不计盈亏并单独标记', () => {
    const summary = computeTrades([
      trade({ id: 'b1', side: 'buy', price: 10, quantity: 100 }),
      trade({ id: 's1', side: 'sell', price: 11, quantity: 150, trade_date: '2026-12-11' }),
    ])
    expect(summary.roundTrips[0].quantity).toBe(100)
    expect(summary.unmatchedSellQuantity).toBe(50)
  })

  it('未卖出的买入计入持仓成本', () => {
    const summary = computeTrades([
      trade({ id: 'b1', side: 'buy', price: 10, quantity: 100, fee: 10 }),
    ])
    expect(summary.openQuantity).toBe(100)
    expect(summary.openCost).toBeCloseTo(1010)
    expect(summary.roundTrips).toHaveLength(0)
  })
})
