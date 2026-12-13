/**
 * 成交记录 FIFO 盈亏 — 前端纯计算。
 *
 * 口径:
 *  - 只支持多头: 卖出匹配最早未平仓的买入批次 (FIFO);
 *  - 费用按成交数量摊到每股, 买入费进成本, 卖出费冲减收入;
 *  - 卖出数量超过已买入数量时, 超出部分不计盈亏, 单独标记为未匹配。
 */
import type { TradeLogRecord } from '@/lib/api'

export interface RoundTrip {
  sellId: string
  sellDate: string
  sellTime: string | null
  sellPrice: number
  quantity: number
  buyDates: string[]
  cost: number
  proceeds: number
  pnl: number
  pnlPct: number
}

export interface TradeSummary {
  roundTrips: RoundTrip[]
  bySellId: Map<string, RoundTrip>
  openQuantity: number
  openCost: number
  realizedPnl: number
  unmatchedSellQuantity: number
}

interface Lot {
  quantity: number
  unitCost: number
  date: string
}

function sortKey(trade: TradeLogRecord): string {
  return `${trade.trade_date} ${trade.trade_time ?? '00:00'} ${trade.created_at ?? ''}`
}

export function computeTrades(trades: TradeLogRecord[]): TradeSummary {
  const ordered = [...trades].sort((a, b) => sortKey(a).localeCompare(sortKey(b)))
  const lots: Lot[] = []
  const roundTrips: RoundTrip[] = []
  let unmatchedSellQuantity = 0

  for (const trade of ordered) {
    const fee = trade.fee ?? 0
    if (trade.side === 'buy') {
      const total = trade.price * trade.quantity + fee
      lots.push({ quantity: trade.quantity, unitCost: total / trade.quantity, date: trade.trade_date })
      continue
    }
    let remaining = trade.quantity
    let quantity = 0
    let cost = 0
    const buyDates = new Set<string>()
    while (remaining > 0 && lots.length > 0) {
      const lot = lots[0]
      const take = Math.min(remaining, lot.quantity)
      quantity += take
      cost += take * lot.unitCost
      buyDates.add(lot.date)
      remaining -= take
      if (take === lot.quantity) lots.shift()
      else lot.quantity -= take
    }
    if (remaining > 0) unmatchedSellQuantity += remaining
    if (quantity === 0) continue
    const sellFeePerShare = fee / trade.quantity
    const proceeds = quantity * (trade.price - sellFeePerShare)
    roundTrips.push({
      sellId: trade.id,
      sellDate: trade.trade_date,
      sellTime: trade.trade_time ?? null,
      sellPrice: trade.price,
      quantity,
      buyDates: [...buyDates].sort(),
      cost,
      proceeds,
      pnl: proceeds - cost,
      pnlPct: cost > 0 ? (proceeds - cost) / cost : 0,
    })
  }

  const bySellId = new Map(roundTrips.map(item => [item.sellId, item]))
  return {
    roundTrips,
    bySellId,
    openQuantity: lots.reduce((sum, lot) => sum + lot.quantity, 0),
    openCost: lots.reduce((sum, lot) => sum + lot.quantity * lot.unitCost, 0),
    realizedPnl: roundTrips.reduce((sum, item) => sum + item.pnl, 0),
    unmatchedSellQuantity,
  }
}

export const TRADE_SIDE_LABEL = { buy: '买入', sell: '卖出' } as const
