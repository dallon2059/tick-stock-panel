/**
 * 交易决策台纯计算 — 报价与关键价位共用的少量价格工具。
 *
 * 口径: 报价显示优先用 raw_close(真实价); 关键价位是前复权坐标, 用 close。
 */
import type { KlineRow } from '@/lib/api'

function num(value: unknown): number | null {
  if (value == null || value === '') return null
  const n = Number(value)
  return Number.isFinite(n) ? n : null
}

/** 真实成交价: 优先 raw_close, 缺失时退回前复权 close。 */
export function rawPrice(row: KlineRow | undefined): number | null {
  if (!row) return null
  return num(row.raw_close) ?? num(row.close)
}

export function adjustedPrice(row: KlineRow | undefined): number | null {
  if (!row) return null
  return num(row.close)
}

/** 最新一根 K 线的日涨跌幅 (小数): 优先用 raw_close, 缺失时用前复权 close。 */
export function dailyChangePct(rows: KlineRow[]): number | null {
  if (rows.length < 2) return null
  const last = rawPrice(rows[rows.length - 1])
  const prev = rawPrice(rows[rows.length - 2])
  if (last == null || prev == null || prev <= 0) return null
  return last / prev - 1
}

/** 量比 = 最新成交量 / 前 N 日均量; 用于兜底 row.vol_ratio_5d 缺失的场景。 */
export function volumeRatio(rows: KlineRow[], days = 5): number | null {
  if (days <= 0 || rows.length < days + 1) return null
  const latest = num(rows[rows.length - 1].volume)
  const base = rows.slice(-(days + 1), -1).map(row => num(row.volume))
  if (latest == null || base.some(value => value == null)) return null
  let total = 0
  for (const value of base) total += value as number
  const avg = total / days
  if (avg <= 0) return null
  return latest / avg
}
