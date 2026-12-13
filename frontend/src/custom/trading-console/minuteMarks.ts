import type { MinuteKlineBar } from '@/lib/api'

export interface TradeMark {
  date: string
  /** HH:MM 或 HH:MM:SS, 比较时只取前 5 位 */
  time: string
  side: 'buy' | 'sell'
}

export interface AlignedTradeMark {
  /** 命中的那根 K 的时间戳 (该周期的桶结束时刻) */
  datetime: string
  side: TradeMark['side']
}

/**
 * 成交时分命中的那根 K: 当日第一根「结束时刻 ≥ 成交时间」的 K。
 * 当日无数据或成交晚于收盘返回 null。
 */
export function markBarTime(rows: MinuteKlineBar[], date: string, time: string): string | null {
  const key = `${date} ${time.slice(0, 5)}`
  const hit = rows.find(row => row.datetime.slice(0, 10) === date && row.datetime.slice(0, 16) >= key)
  return hit?.datetime ?? null
}

/**
 * 把成交时分对齐到该周期的 K: 取当日第一根「结束时刻 ≥ 成交时间」的 K。
 * 竞价并入首根, 因此 09:30 会落在当日第一根; 当日无数据或成交晚于收盘则跳过。
 */
export function alignTradeMarks(rows: MinuteKlineBar[], marks: TradeMark[]): AlignedTradeMark[] {
  const aligned: AlignedTradeMark[] = []
  for (const mark of marks) {
    const datetime = markBarTime(rows, mark.date, mark.time)
    if (datetime) aligned.push({ datetime, side: mark.side })
  }
  return aligned.sort((a, b) => a.datetime.localeCompare(b.datetime))
}
