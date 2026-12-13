import { useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, Crosshair, Loader2 } from 'lucide-react'
import { api, type TradeLogRecord, type TradeLogPayload } from '@/lib/api'
import { QK } from '@/lib/queryKeys'
import { useLastStock } from '@/lib/useLastStock'
import { PageHeader } from '@/components/PageHeader'
import { EmptyState } from '@/components/EmptyState'
import { StockFinancialSearch } from '@/components/financials/StockFinancialSearch'
import { LastStockChip } from '@/components/LastStockChip'
import { AnalysisKChart, type ChartMarker } from '@/components/stock-analysis/AnalysisKChart'
import { StockIntradayChart } from '@/components/StockIntradayChart'
import { toast } from '@/components/Toast'
import { KeyLevels, QuoteBar } from './panels'
import { MinuteKlineChart } from './MinuteKlineChart'
import type { TradeMark } from './minuteMarks'
import { TradeEditor } from './TradeEditor'
import { TradePanel } from './TradePanel'
import { computeTrades } from './trades'

// 与个股分析同口径: 250 个自然日。窗口再大时, 本地无数据的标的会被
// daily_bootstrap 拉取数年历史, 数据源深度/限流/复权因子任一环节失败都会 502。
const KLINE_DAYS = 250

export function TradingConsole() {
  const qc = useQueryClient()
  const [symbol, setSymbol] = useState('')
  const [name, setName] = useState('')
  const [view, setView] = useState<'daily' | 'intraday' | 'minute'>('daily')
  // 分钟K默认 1 分钟图
  const [period, setPeriod] = useState(1)
  // 点击成交记录后让分钟K定位到该笔的 B/S 点
  const [focus, setFocus] = useState<{ date: string; time: string; key: number } | null>(null)
  const focusSeq = useRef(0)
  const [editing, setEditing] = useState<TradeLogRecord | null>(null)
  const [editorOpen, setEditorOpen] = useState(false)
  const [confirmingId, setConfirmingId] = useState<string | null>(null)
  const [deletingId, setDeletingId] = useState<string | null>(null)
  const { last, remember } = useLastStock('trading-console')

  // 恢复上次查看的标的: 与个股分析页相同的本地记忆口径
  useEffect(() => {
    if (!symbol && last) {
      setSymbol(last.symbol)
      setName(last.name)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const kline = useQuery({
    queryKey: QK.tradingConsoleKline(symbol),
    queryFn: () => api.klineDaily(symbol, KLINE_DAYS),
    enabled: !!symbol,
    staleTime: 30_000,
    placeholderData: (prev, prevQuery) =>
      (prevQuery?.queryKey as readonly unknown[] | undefined)?.[2] === symbol ? prev : undefined,
  })

  const levelsQ = useQuery({
    queryKey: QK.stockLevels(symbol, 250),
    queryFn: () => api.stockAnalysisLevels(symbol, 250),
    enabled: !!symbol,
    staleTime: 60_000,
  })

  const tradesQ = useQuery({
    queryKey: QK.tradeLog(symbol),
    queryFn: () => api.tradeLogTrades(symbol),
    enabled: !!symbol,
    staleTime: 30_000,
  })

  const saveTrade = useMutation({
    mutationFn: ({ id, payload }: { id: string | null; payload: TradeLogPayload }) =>
      id ? api.updateTradeLog(id, payload) : api.createTradeLog(payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: QK.tradeLog(symbol) })
      setEditorOpen(false)
      setEditing(null)
    },
    onError: (error: Error) => toast(error.message || '成交记录保存失败', 'error'),
  })

  const removeTrade = useMutation({
    mutationFn: (id: string) => api.deleteTradeLog(id),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: QK.tradeLog(symbol) })
      setConfirmingId(null)
    },
    onError: (error: Error) => toast(error.message || '成交记录删除失败', 'error'),
    onSettled: () => setDeletingId(null),
  })

  const rows = useMemo(() => kline.data?.rows ?? [], [kline.data])
  const trades = useMemo(() => tradesQ.data?.trades ?? [], [tradesQ.data])
  const summary = useMemo(() => computeTrades(trades), [trades])
  // 分钟K 只能定位到有成交时分的记录; 未填时分的记录仍只在日K标注
  const tradeMarks = useMemo<TradeMark[]>(() => trades.flatMap(item => item.trade_time
    ? [{ date: item.trade_date, time: item.trade_time, side: item.side }]
    : []), [trades])
  const latestDate = rows.length > 0 ? String(rows[rows.length - 1].date).slice(0, 10) : null

  // 成交价是真实价, 图表是前复权坐标: 用当日 close/raw_close 比例换算后再锚定
  const adjustRatioByDate = useMemo(() => {
    const map = new Map<string, number>()
    for (const row of rows) {
      const raw = Number(row.raw_close)
      const adjusted = Number(row.close)
      map.set(String(row.date), raw > 0 && Number.isFinite(adjusted) ? adjusted / raw : 1)
    }
    return map
  }, [rows])

  // 图上标注: 买入 B / 卖出 S, 锚定成交价; 日期不在窗口内的标记会被图表忽略
  const markers = useMemo<ChartMarker[]>(() => trades.map(item => ({
    date: item.trade_date,
    label: item.side === 'buy' ? 'B' : 'S',
    color: item.side === 'buy' ? '#C74040' : '#2D9B65',
    above: item.side === 'sell',
    value: item.price * (adjustRatioByDate.get(item.trade_date) ?? 1),
    // 缩小时(可见 K 线多)仍然标注, 不能在缩略视图里被隐藏
    keep: true,
  })), [trades, adjustRatioByDate])

  function onSelect(nextSymbol: string, nextName: string) {
    setSymbol(nextSymbol)
    setName(nextName)
    setEditorOpen(false)
    setEditing(null)
    setConfirmingId(null)
    setFocus(null)
    remember(nextSymbol, nextName)
  }

  function openEditor(record: TradeLogRecord | null) {
    setEditing(record)
    setEditorOpen(true)
  }

  /** 点击成交记录: 切到分钟K并把视口移到该笔成交所在的 K */
  function locateTrade(record: TradeLogRecord) {
    if (!record.trade_time) {
      toast('这条记录没填成交时分，无法在分钟K定位；可在「编辑」里补上', 'error')
      return
    }
    focusSeq.current += 1
    setView('minute')
    setFocus({ date: record.trade_date, time: record.trade_time, key: focusSeq.current })
  }

  return (
    <>
      <PageHeader
        title="交易决策台"
        subtitle="单股 · T+1 · 报价、关键价位与成交标注"
        right={<LastStockChip stock={last} onSelect={onSelect} />}
      />

      <div className="w-full space-y-4 px-6 py-5">
        <div className="flex items-center gap-3">
          <div className="w-72">
            <StockFinancialSearch onSelect={onSelect} assetTypes="stock" />
          </div>
          {symbol && (
            <div className="text-[11px] text-muted">
              研究窗口：收盘前 30 分钟决定是否过夜，次日 09:30–10:00 决定是否兑现
            </div>
          )}
        </div>

        {!symbol ? (
          <EmptyState
            icon={Crosshair}
            title="选择一只股票开始决策"
            hint="页面给出报价、关键价位与日K/分时；录入成交后会在图上标注 B/S 并计算每笔盈亏。"
          />
        ) : kline.isLoading ? (
          <div className="flex items-center justify-center gap-2 rounded-card border border-border/60 bg-surface/40 py-20 text-xs text-muted">
            <Loader2 className="h-4 w-4 animate-spin" /> 日K加载中…
          </div>
        ) : kline.isError ? (
          <EmptyState
            icon={AlertTriangle}
            title="日K数据加载失败"
            hint={`${(kline.error as Error)?.message || '请求日K失败'}。该标的本地没有日K时，后端会尝试向数据源补拉；请先在「数据」页同步该标的，或在「设置 → 数据源」确认日K能力可用后重试。`}
          />
        ) : rows.length === 0 ? (
          <EmptyState
            icon={Crosshair}
            title="暂无日K数据"
            hint="该标的尚未同步日K，请先在数据页或自选页补齐后再回到本页。"
          />
        ) : (
          <div className="grid gap-4 xl:grid-cols-[minmax(0,1.7fr)_minmax(0,1fr)]">
            <div className="min-w-0 space-y-4">
              <QuoteBar
                symbol={symbol}
                name={name || kline.data?.name}
                rows={rows}
                freshness={kline.data?.quote_freshness}
                onRefresh={() => { void kline.refetch(); void levelsQ.refetch() }}
                refreshing={kline.isFetching}
              />

              <section className="overflow-hidden rounded-card border border-border/60 bg-surface/40">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/40 px-4 py-2">
                  <div className="inline-flex items-center rounded border border-border/60 bg-base/60 p-0.5">
                    {([
                      ['daily', '日K'],
                      ['intraday', '分时'],
                      ['minute', '分钟K'],
                    ] as const).map(([item, label]) => (
                      <button
                        key={item}
                        type="button"
                        aria-pressed={view === item}
                        onClick={() => setView(item)}
                        className={`h-6 rounded px-2.5 text-[11px] transition-colors ${
                          view === item ? 'bg-accent/20 font-medium text-accent' : 'text-muted hover:bg-elevated/60 hover:text-secondary'
                        }`}
                      >
                        {label}
                      </button>
                    ))}
                    {view === 'minute' && (
                      <span className="mx-1 h-4 w-px bg-border/60" />
                    )}
                    {view === 'minute' && [1, 5, 15, 30, 60, 120].map(item => (
                      <button
                        key={item}
                        type="button"
                        aria-pressed={period === item}
                        onClick={() => setPeriod(item)}
                        className={`h-6 rounded px-2 text-[11px] transition-colors ${
                          period === item ? 'bg-accent/20 font-medium text-accent' : 'text-muted hover:bg-elevated/60 hover:text-secondary'
                        }`}
                      >
                        {item}分
                      </button>
                    ))}
                  </div>
                  <div className="text-[10px] text-muted">
                    {view === 'daily'
                      ? `前复权 · 关键价位与个股分析同口径${markers.length > 0 ? ` · ${markers.length} 个成交标记` : ''}`
                      : view === 'intraday'
                        ? '盘中每 6 秒刷新 · 无分钟数据时按提示获取'
                        : `本地 1m 聚合 · 向左滑动加载更早数据${tradeMarks.length > 0 ? ` · ${tradeMarks.length} 个有时分的成交标记` : ''}`}
                  </div>
                </div>
                <div className="p-2">
                  {view === 'daily' ? (
                    <AnalysisKChart
                      rows={rows}
                      levels={levelsQ.data?.levels}
                      series={levelsQ.data?.series}
                      seriesDates={levelsQ.data?.dates}
                      markers={markers}
                      defaultLevelTypes={['sr', 'pivot', 'keltner_s']}
                      scopeKey={symbol}
                      height={520}
                    />
                  ) : view === 'intraday' ? (
                    <StockIntradayChart
                      symbol={symbol}
                      renderer="lightweight"
                      date={latestDate}
                      height={520}
                      refetchIntervalMs={6000}
                    />
                  ) : (
                    <MinuteKlineChart symbol={symbol} period={period} trades={tradeMarks} focus={focus} height={520} />
                  )}
                </div>
              </section>
            </div>

            <div className="min-w-0 space-y-4">
              <TradePanel
                trades={trades}
                summary={summary}
                loading={tradesQ.isLoading}
                error={tradesQ.isError ? (tradesQ.error as Error).message : null}
                onRetry={() => void tradesQ.refetch()}
                onAdd={() => openEditor(null)}
                onLocate={locateTrade}
                onEdit={record => openEditor(record)}
                onRequestDelete={record => setConfirmingId(record.id)}
                onCancelDelete={() => setConfirmingId(null)}
                onConfirmDelete={record => { setDeletingId(record.id); removeTrade.mutate(record.id) }}
                confirmingId={confirmingId}
                deletingId={deletingId}
              />
              <KeyLevels rows={rows} levels={levelsQ.data?.levels} />
            </div>
          </div>
        )}
      </div>

      {editorOpen && symbol && (
        <TradeEditor
          key={`${editing?.id ?? 'new'}:${symbol}`}
          symbol={symbol}
          name={name || kline.data?.name}
          record={editing}
          defaultDate={latestDate ?? new Date().toLocaleDateString('sv-SE')}
          saving={saveTrade.isPending}
          onSave={payload => saveTrade.mutate({ id: editing?.id ?? null, payload })}
          onClose={() => { setEditorOpen(false); setEditing(null) }}
        />
      )}
    </>
  )
}
