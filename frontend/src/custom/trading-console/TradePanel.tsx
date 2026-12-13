import type { TradeLogRecord } from '@/lib/api'
import { cn } from '@/lib/cn'
import { fmtPct, fmtPrice, priceColorClass } from '@/lib/format'
import { TRADE_SIDE_LABEL, type TradeSummary } from './trades'

interface Props {
  trades: TradeLogRecord[]
  summary: TradeSummary
  loading: boolean
  error?: string | null
  onRetry: () => void
  onAdd: () => void
  /** 点击整条记录: 跳到分钟K上该笔成交的位置 */
  onLocate: (record: TradeLogRecord) => void
  onEdit: (record: TradeLogRecord) => void
  onRequestDelete: (record: TradeLogRecord) => void
  onCancelDelete: () => void
  onConfirmDelete: (record: TradeLogRecord) => void
  confirmingId: string | null
  deletingId: string | null
}

export function TradePanel({
  trades,
  summary,
  loading,
  error,
  onRetry,
  onAdd,
  onLocate,
  onEdit,
  onRequestDelete,
  onCancelDelete,
  onConfirmDelete,
  confirmingId,
  deletingId,
}: Props) {
  const ordered = [...trades].sort((a, b) =>
    `${b.trade_date} ${b.trade_time ?? '00:00'} ${b.created_at ?? ''}`
      .localeCompare(`${a.trade_date} ${a.trade_time ?? '00:00'} ${a.created_at ?? ''}`),
  )

  return (
    <section className="rounded-card border border-border/60 bg-surface/40">
      <div className="flex items-center justify-between border-b border-border/40 px-4 py-2.5">
        <div>
          <div className="text-sm font-medium text-foreground">成交记录</div>
          <div className="mt-0.5 text-[10px] text-muted">买 B / 卖 S · 盈亏按 FIFO 计算</div>
        </div>
        <button
          type="button"
          onClick={onAdd}
          className="rounded-btn bg-accent px-2.5 py-1 text-[11px] font-medium text-white hover:bg-accent/90"
        >
          录入成交
        </button>
      </div>

      {error && (
        <div className="flex items-center gap-2 border-b border-danger/20 bg-danger/5 px-4 py-2 text-[11px] text-danger">
          <span className="min-w-0 flex-1 truncate">成交记录读取失败：{error}</span>
          <button type="button" onClick={onRetry} className="shrink-0 underline">重试</button>
        </div>
      )}

      <div className="grid grid-cols-3 gap-x-3 border-b border-border/40 px-4 py-2">
        <Summary label="已实现盈亏" value={fmtPrice(summary.realizedPnl)} className={priceColorClass(summary.realizedPnl)} />
        <Summary label="未平仓" value={`${summary.openQuantity} 股`} />
        <Summary
          label="未平仓成本"
          value={summary.openQuantity > 0 ? fmtPrice(summary.openCost / summary.openQuantity) : '—'}
        />
      </div>

      {summary.unmatchedSellQuantity > 0 && (
        <div className="border-b border-warning/20 bg-warning/5 px-4 py-1.5 text-[10px] text-warning">
          有 {summary.unmatchedSellQuantity} 股卖出没有对应的买入记录，这部分不计盈亏
        </div>
      )}

      {loading ? (
        <div className="px-4 py-6 text-center text-[11px] text-muted">加载中…</div>
      ) : ordered.length === 0 ? (
        <div className="px-4 py-6 text-center text-[11px] text-muted">暂无成交记录，点「录入成交」添加第一笔</div>
      ) : (
        <div className="divide-y divide-border/40">
          {ordered.map(record => {
            const trip = summary.bySellId.get(record.id)
            const confirming = confirmingId === record.id
            const deleting = deletingId === record.id
            return (
              <div
                key={record.id}
                role="button"
                tabIndex={0}
                title={record.trade_time ? '点击跳到分钟K上该笔成交的位置' : '未填成交时分，无法在分钟K定位'}
                onClick={() => onLocate(record)}
                onKeyDown={event => {
                  if (event.key !== 'Enter' && event.key !== ' ') return
                  event.preventDefault()
                  onLocate(record)
                }}
                className="cursor-pointer px-4 py-2 hover:bg-elevated/40 focus:bg-elevated/40 focus:outline-none"
              >
                <div className="flex items-center gap-2">
                  <span className={cn(
                    'shrink-0 rounded border px-1.5 py-0.5 text-[10px]',
                    record.side === 'buy'
                      ? 'border-bull/30 bg-bull/10 text-bull'
                      : 'border-bear/30 bg-bear/10 text-bear',
                  )}>
                    {TRADE_SIDE_LABEL[record.side]}
                  </span>
                  <span className="font-mono text-[11px] text-secondary">
                    {record.trade_date}{record.trade_time ? ` ${record.trade_time}` : ''}
                  </span>
                  <span className="ml-auto font-mono text-[11px] text-foreground">
                    {fmtPrice(record.price)} × {record.quantity}
                  </span>
                </div>
                <div className="mt-1 flex items-center gap-2">
                  <span className="text-[10px] text-muted">
                    {record.fee ? `费用 ${fmtPrice(record.fee)}` : '费用未填'}
                    {record.note ? ` · ${record.note}` : ''}
                  </span>
                  {trip && (
                    <span className={cn('ml-auto font-mono text-[11px]', priceColorClass(trip.pnl))}>
                      {trip.pnl >= 0 ? '+' : ''}{fmtPrice(trip.pnl)}（{fmtPct(trip.pnlPct)}）
                    </span>
                  )}
                  {!trip && record.side === 'sell' && (
                    <span className="ml-auto text-[10px] text-muted">无可匹配买入</span>
                  )}
                  <div className={cn('flex items-center gap-1', trip ? '' : 'ml-auto')}>
                    {confirming ? (
                      <>
                        <button
                          type="button"
                          onClick={event => { event.stopPropagation(); onConfirmDelete(record) }}
                          disabled={deleting}
                          className="rounded border border-danger/40 px-1.5 py-0.5 text-[10px] text-danger hover:bg-danger/10 disabled:opacity-50"
                        >
                          {deleting ? '删除中…' : '确认删除'}
                        </button>
                        <button
                          type="button"
                          onClick={event => { event.stopPropagation(); onCancelDelete() }}
                          className="rounded border border-border px-1.5 py-0.5 text-[10px] text-muted hover:bg-elevated"
                        >
                          取消
                        </button>
                      </>
                    ) : (
                      <>
                        <button
                          type="button"
                          onClick={event => { event.stopPropagation(); onEdit(record) }}
                          className="rounded border border-border px-1.5 py-0.5 text-[10px] text-muted hover:bg-elevated"
                        >
                          编辑
                        </button>
                        <button
                          type="button"
                          onClick={event => { event.stopPropagation(); onRequestDelete(record) }}
                          className="rounded border border-border px-1.5 py-0.5 text-[10px] text-muted hover:bg-danger/10 hover:text-danger"
                        >
                          删除
                        </button>
                      </>
                    )}
                  </div>
                </div>
              </div>
            )
          })}
        </div>
      )}
    </section>
  )
}

function Summary({ label, value, className }: { label: string; value: string; className?: string }) {
  return (
    <div className="min-w-0">
      <div className="text-[10px] text-muted">{label}</div>
      <div className={cn('mt-0.5 truncate font-mono text-[12px] text-foreground', className)}>{value}</div>
    </div>
  )
}
