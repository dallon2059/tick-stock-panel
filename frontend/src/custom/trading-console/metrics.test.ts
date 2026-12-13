import { describe, expect, it } from 'vitest'
import type { KlineRow } from '@/lib/api'
import { adjustedPrice, dailyChangePct, rawPrice, volumeRatio } from './metrics'

function row(date: string, close: number, rawClose?: number, volume = 1000): KlineRow {
  return { date, open: close, high: close, low: close, close, volume, raw_close: rawClose ?? close }
}

describe('价格口径', () => {
  it('报价优先用真实价, 缺失时退回前复权价', () => {
    expect(rawPrice(row('2026-12-11', 9, 9.2))).toBe(9.2)
    expect(rawPrice({ date: '2026-12-11', open: 9, high: 9, low: 9, close: 9 })).toBe(9)
    expect(rawPrice(undefined)).toBeNull()
    expect(adjustedPrice(row('2026-12-11', 9, 9.2))).toBe(9)
  })
})

describe('日涨跌幅与量比', () => {
  const rows = [row('2026-12-09', 10, 10, 100), row('2026-12-10', 11, 11, 200), row('2026-12-11', 12, 12, 300)]

  it('日涨跌幅按真实收盘价计算', () => {
    expect(dailyChangePct(rows)).toBeCloseTo(12 / 11 - 1)
    expect(dailyChangePct(rows.slice(0, 1))).toBeNull()
  })

  it('量比用前 N 日均量做基准', () => {
    expect(volumeRatio(rows, 2)).toBeCloseTo(300 / 150)
    expect(volumeRatio(rows, 5)).toBeNull()
  })
})
