import { useEffect, useMemo, useRef, useState } from 'react'
import { useInfiniteQuery } from '@tanstack/react-query'
import { Loader2 } from 'lucide-react'
import type { UTCTimestamp } from 'lightweight-charts'
import { api, type MinuteKlineBar } from '@/lib/api'
import { QK } from '@/lib/queryKeys'
import { FinancialPlot } from '@/components/charts/FinancialPlot'
import type { AnnotationData } from '@/components/charts/ChartAnnotations'
import { plotPaneHeights } from '@/lib/chart-layout'
import { minuteTime, type PlotSeries } from '@/lib/lightweight-model'
import { alignTradeMarks, markBarTime, type TradeMark } from './minuteMarks'
const PAGE_SIZE = 300
const VISIBLE_BARS = 120
const PREFETCH_THRESHOLD = 15

/** 分钟多周期 K 线: 本地 1m 聚合, 向左滑动时按时间游标加载更早数据。 */
export function MinuteKlineChart({ symbol, period, trades, focus, height = 520 }: {
  symbol: string
  period: number
  /** 带成交时分的成交记录: 每笔各自标注 B/S, 未带时分的记录不在此图标注 */
  trades?: TradeMark[]
  /** 点击成交记录后的定位请求; key 变化即重新定位 */
  focus?: { date: string; time: string; key: number } | null
  height?: number
}) {
  const query = useInfiniteQuery({
    queryKey: QK.minuteKline(symbol, period),
    initialPageParam: null as string | null,
    queryFn: ({ pageParam }) => api.minuteKline(symbol, period, pageParam, PAGE_SIZE),
    getNextPageParam: last => last.has_more && last.rows.length > 0 ? last.rows[0].datetime : undefined,
    enabled: !!symbol,
    staleTime: 30_000,
  })

  // pages[0] 是最新一页, 更早的在后面; 拼成升序序列
  const rows = useMemo<MinuteKlineBar[]>(() => {
    const pages = query.data?.pages ?? []
    return [...pages].reverse().flatMap(page => page.rows)
  }, [query.data])

  const rowsRef = useRef<MinuteKlineBar[]>([])
  const pendingRef = useRef<{ from: number; to: number; prevCount: number } | null>(null)
  const restoreKeyRef = useRef(0)
  const [restoreRange, setRestoreRange] = useState<{ from: number; to: number; key: number } | null>(null)

  // 追加历史后把视口右移相同的根数, 保证当前看的 K 线不动
  useEffect(() => {
    const pending = pendingRef.current
    if (pending && rows.length > pending.prevCount) {
      const added = rows.length - pending.prevCount
      restoreKeyRef.current += 1
      setRestoreRange({ from: pending.from + added, to: pending.to + added, key: restoreKeyRef.current })
      pendingRef.current = null
    }
    rowsRef.current = rows
  }, [rows])

  function handleVisibleRange(range: { from: number; to: number }) {
    if (range.from >= PREFETCH_THRESHOLD || !query.hasNextPage || query.isFetchingNextPage) return
    pendingRef.current = { from: range.from, to: range.to, prevCount: rowsRef.current.length }
    void query.fetchNextPage()
  }

  // 定位请求: 目标不在已加载区间时先补更早的页, 命中后交给图表移动视口
  const appliedFocusRef = useRef<string | null>(null)
  const focusSeqRef = useRef(0)
  const [focusTime, setFocusTime] = useState<{ time: UTCTimestamp; key: number } | null>(null)
  useEffect(() => {
    if (!focus || rows.length === 0) return
    const applied = `${focus.key}@${period}`
    if (appliedFocusRef.current === applied) return
    // 目标早于已加载范围: 继续向前加载, 加载完再看
    if (rows[0].datetime.slice(0, 16) > `${focus.date} ${focus.time.slice(0, 5)}`) {
      if (query.hasNextPage && !query.isFetchingNextPage) void query.fetchNextPage()
      return
    }
    const hit = markBarTime(rows, focus.date, focus.time)
    if (!hit) return
    appliedFocusRef.current = applied
    focusSeqRef.current += 1
    setFocusTime({ time: minuteTime(hit), key: focusSeqRef.current })
  }, [focus, rows, period, query.hasNextPage, query.isFetchingNextPage, query.fetchNextPage])

  const series = useMemo<PlotSeries[]>(() => {
    if (rows.length === 0) return []
    return [
      {
        id: 'candle',
        type: 'Candlestick',
        pane: 0,
        data: rows.map(row => ({
          time: minuteTime(row.datetime),
          open: row.open,
          high: row.high,
          low: row.low,
          close: row.close,
        })),
      },
      {
        id: 'volume',
        type: 'Volume',
        pane: 1,
        priceFormat: 'volume',
        data: rows.map(row => ({
          time: minuteTime(row.datetime),
          value: row.volume,
          color: row.close >= row.open ? 'rgba(199,64,64,0.55)' : 'rgba(45,155,101,0.55)',
        })),
      },
    ]
  }, [rows])

  const earliest = query.data?.pages.at(-1)?.earliest_date ?? null

  // 成交标记锚定到已加载的 K; 视口外的历史成交在加载到那段数据后自动出现
  // 标注画在 K 线外侧并用实线连回, 缩略视图下也不隐藏
  const annotations = useMemo<AnnotationData>(() => {
    const labels: NonNullable<AnnotationData['labels']> = []
    if (rows.length > 0) {
      const barByDatetime = new Map(rows.map(row => [row.datetime, row]))
      for (const mark of alignTradeMarks(rows, trades ?? [])) {
        const bar = barByDatetime.get(mark.datetime)
        if (!bar) continue
        const buy = mark.side === 'buy'
        labels.push({
          time: minuteTime(mark.datetime),
          value: buy ? bar.low : bar.high,
          text: buy ? 'B' : 'S',
          color: buy ? '#C74040' : '#2D9B65',
          offset: 24,
          side: buy ? 'below' : 'above',
          fontSize: 15,
          bold: true,
          keep: true,
        })
      }
    }
    return { dates: [], labels }
  }, [rows, trades])

  return (
    <div className="relative min-w-0">
      {rows.length > 0 ? (
        <FinancialPlot
          scope={`${symbol}:${period}`}
          series={series}
          height={height}
          paneHeights={plotPaneHeights(height, 1)}
          visibleBars={VISIBLE_BARS}
          minuteKline
          annotations={annotations}
          focusTime={focusTime ?? undefined}
          onVisibleLogicalRangeChange={handleVisibleRange}
          restoreRange={restoreRange ?? undefined}
        />
      ) : query.isLoading ? (
        <div className="flex items-center justify-center gap-2 text-xs text-muted" style={{ height }}>
          <Loader2 className="h-4 w-4 animate-spin" /> 分钟K加载中…
        </div>
      ) : (
        <div className="flex items-center justify-center text-xs text-muted" style={{ height }}>
          暂无分钟数据（该标的未同步分钟K）
        </div>
      )}

      {query.isFetchingNextPage && (
        <div className="pointer-events-none absolute left-3 top-2 flex items-center gap-1 rounded bg-base/80 px-2 py-1 text-[10px] text-muted">
          <Loader2 className="h-3 w-3 animate-spin" /> 加载更早数据
        </div>
      )}
      {rows.length > 0 && !query.hasNextPage && (
        <div className="pointer-events-none absolute left-3 top-2 rounded bg-base/80 px-2 py-1 text-[10px] text-muted">
          {earliest ? `已到本地最早数据（${earliest}）` : '已到最早数据'}
        </div>
      )}
      {query.isError && (
        <div className="absolute inset-x-3 top-2 rounded border border-danger/30 bg-danger/5 px-2 py-1 text-[10px] text-danger">
          分钟K加载失败：{(query.error as Error).message}
        </div>
      )}
    </div>
  )
}
