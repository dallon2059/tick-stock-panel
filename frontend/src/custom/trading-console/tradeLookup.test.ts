import { describe, expect, it } from 'vitest'
import type { DayMinuteBar } from '@/lib/api'
import { priceCandidates, timesAtPrice } from './tradeLookup'

function bar(time: string, open: number, high: number, low: number, close: number): DayMinuteBar {
  return { time, open, high, low, close }
}

const BARS: DayMinuteBar[] = [
  bar('09:31', 8.90, 8.93, 8.89, 8.92),
  bar('09:32', 8.92, 8.92, 8.90, 8.91),
  bar('14:58', 8.92, 8.93, 8.91, 8.93),
]

describe('priceCandidates', () => {
  it('取当日 O/H/L/C 两位小数去重升序', () => {
    expect(priceCandidates(BARS)).toEqual(['8.89', '8.90', '8.91', '8.92', '8.93'])
  })

  it('空数据返回空候选', () => {
    expect(priceCandidates([])).toEqual([])
  })
})

describe('timesAtPrice', () => {
  it('只返回区间覆盖该价的分钟', () => {
    expect(timesAtPrice(BARS, 8.93)).toEqual(['09:31', '14:58'])
  })

  it('价格为空时列出全天分钟', () => {
    expect(timesAtPrice(BARS, null)).toEqual(['09:31', '09:32', '14:58'])
  })

  it('容差外不命中', () => {
    expect(timesAtPrice(BARS, 8.95)).toEqual([])
  })
})
