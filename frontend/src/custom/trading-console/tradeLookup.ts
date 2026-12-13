import type { DayMinuteBar } from '@/lib/api'

/** 当日分钟里出现过的价格候选 (原始价, 两位小数去重升序)。 */
export function priceCandidates(bars: DayMinuteBar[]): string[] {
  const seen = new Set<string>()
  for (const bar of bars) {
    for (const value of [bar.open, bar.high, bar.low, bar.close]) {
      if (Number.isFinite(value)) seen.add(value.toFixed(2))
    }
  }
  return [...seen].sort((a, b) => Number(a) - Number(b))
}

/** 当日触及该成交价的分钟; 价格为空时返回全天分钟。 */
export function timesAtPrice(bars: DayMinuteBar[], price: number | null, tolerance = 0.001): string[] {
  if (price == null || !Number.isFinite(price) || price <= 0) return bars.map(bar => bar.time)
  return bars
    .filter(bar => bar.low - tolerance <= price && price <= bar.high + tolerance)
    .map(bar => bar.time)
}
