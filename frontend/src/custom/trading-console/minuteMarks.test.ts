import { describe, expect, it } from 'vitest'
import type { MinuteKlineBar } from '@/lib/api'
import { alignTradeMarks, markBarTime } from './minuteMarks'

function bar(datetime: string): MinuteKlineBar {
  return { datetime, open: 10, high: 10.1, low: 9.9, close: 10, volume: 100, amount: 100000 }
}

const ROWS: MinuteKlineBar[] = [
  bar('2026-12-11 09:35:00'),
  bar('2026-12-11 09:40:00'),
  bar('2026-12-11 11:30:00'),
  bar('2026-12-11 15:00:00'),
  bar('2026-12-14 10:30:00'),
]

describe('markBarTime', () => {
  it('返回覆盖成交时间的那根 K 时间戳', () => {
    expect(markBarTime(ROWS, '2026-12-11', '09:36')).toBe('2026-12-11 09:40:00')
  })

  it('当日无数据或超出收盘返回 null', () => {
    expect(markBarTime(ROWS, '2026-12-10', '10:00')).toBeNull()
    expect(markBarTime(ROWS, '2026-12-11', '15:01')).toBeNull()
  })
})

describe('alignTradeMarks', () => {
  it('对齐到覆盖成交时间的那根 K', () => {
    expect(alignTradeMarks(ROWS, [{ date: '2026-12-11', time: '09:36', side: 'buy' }]))
      .toEqual([{ datetime: '2026-12-11 09:40:00', side: 'buy' }])
  })

  it('成交时间等于 K 结束时刻时落在该根', () => {
    expect(alignTradeMarks(ROWS, [{ date: '2026-12-11', time: '11:30', side: 'sell' }]))
      .toEqual([{ datetime: '2026-12-11 11:30:00', side: 'sell' }])
  })

  it('接受 HH:MM:SS 并只按分钟比较', () => {
    expect(alignTradeMarks(ROWS, [{ date: '2026-12-11', time: '09:36:59', side: 'buy' }]))
      .toEqual([{ datetime: '2026-12-11 09:40:00', side: 'buy' }])
  })

  it('当天没有对应 K 时跳过, 不跨到下一交易日', () => {
    expect(alignTradeMarks(ROWS, [{ date: '2026-12-11', time: '15:01', side: 'buy' }])).toEqual([])
    expect(alignTradeMarks(ROWS, [{ date: '2026-12-10', time: '10:00', side: 'buy' }])).toEqual([])
  })

  it('多笔成交各自标注并按时间升序', () => {
    expect(alignTradeMarks(ROWS, [
      { date: '2026-12-14', time: '10:11', side: 'sell' },
      { date: '2026-12-11', time: '09:31', side: 'buy' },
    ])).toEqual([
      { datetime: '2026-12-11 09:35:00', side: 'buy' },
      { datetime: '2026-12-14 10:30:00', side: 'sell' },
    ])
  })
})
