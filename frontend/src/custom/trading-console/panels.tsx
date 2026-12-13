import type { ReactNode } from 'react'
import type { KlineRow, QuoteFreshness } from '@/lib/api'
import { cn } from '@/lib/cn'
import { fmtAssetPrice, fmtBigNum, fmtPct, priceColorClass } from '@/lib/format'
import { QuoteFreshnessBadge } from '@/components/QuoteFreshnessBadge'
import { adjustedPrice, dailyChangePct, rawPrice, volumeRatio } from './metrics'

function field(value: ReactNode, label: string, className?: string) {
  return (
    <div key={label} className="min-w-0">
      <div className="text-[10px] text-muted">{label}</div>
      <div className={cn('mt-0.5 truncate font-mono text-[13px] text-foreground', className)}>{value}</div>
    </div>
  )
}

export function QuoteBar({
  symbol,
  name,
  rows,
  freshness,
  onRefresh,
  refreshing,
}: {
  symbol: string
  name?: string | null
  rows: KlineRow[]
  freshness?: QuoteFreshness | null
  onRefresh: () => void
  refreshing: boolean
}) {
  const last = rows[rows.length - 1]
  const price = rawPrice(last)
  const change = dailyChangePct(rows)
  const prev = rawPrice(rows[rows.length - 2])
  const changeAmount = price != null && prev != null ? price - prev : null
  const amount = Number(last?.amount)
  const turnover = Number(last?.turnover_rate)
  const ratio = Number(last?.vol_ratio_5d)
  const amplitude = Number(last?.amplitude)
  const high = Number(last?.high)
  const low = Number(last?.low)
  const amplitudeValue = Number.isFinite(amplitude)
    ? amplitude
    : high > 0 && low > 0 && prev != null && prev > 0 ? (high - low) / prev : null
  const ratioValue = Number.isFinite(ratio) ? ratio : volumeRatio(rows, 5)

  return (
    <section className="rounded-card border border-border/60 bg-surface/40">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 border-b border-border/40 px-4 py-2.5">
        <span className="text-sm font-semibold text-foreground">{name || symbol}</span>
        <span className="font-mono text-[10px] text-muted">{symbol}</span>
        <span className={cn('font-mono text-2xl font-bold', priceColorClass(change))}>{fmtAssetPrice(price, 'stock')}</span>
        <span className={cn('font-mono text-xs', priceColorClass(change))}>
          {changeAmount == null ? '—' : `${changeAmount >= 0 ? '+' : ''}${changeAmount.toFixed(2)}`}
        </span>
        <span className={cn('font-mono text-xs', priceColorClass(change))}>{fmtPct(change)}</span>
        <span className="ml-auto flex items-center gap-2">
          <span className="text-[10px] text-muted">数据日 {last?.date ?? '—'}</span>
          <QuoteFreshnessBadge freshness={freshness} />
          <button
            type="button"
            onClick={onRefresh}
            disabled={refreshing}
            className="rounded border border-border px-1.5 py-0.5 text-[10px] text-muted hover:bg-elevated disabled:opacity-50"
            title="刷新报价"
          >
            {refreshing ? '刷新中' : '刷新'}
          </button>
        </span>
      </div>
      <div className="grid grid-cols-3 gap-x-3 gap-y-2 px-4 py-3 sm:grid-cols-5 lg:grid-cols-7">
        {field(fmtAssetPrice(Number(last?.open), 'stock'), '今开')}
        {field(fmtAssetPrice(Number(last?.high), 'stock'), '最高')}
        {field(fmtAssetPrice(Number(last?.low), 'stock'), '最低')}
        {field(fmtBigNum(Number.isFinite(amount) ? amount : null), '成交额')}
        {field(Number.isFinite(turnover) ? `${turnover.toFixed(2)}%` : '—', '换手率')}
        {field(ratioValue == null ? '—' : ratioValue.toFixed(2), '量比')}
        {field(fmtPct(amplitudeValue), '振幅')}
      </div>
    </section>
  )
}

export function KeyLevels({ rows, levels }: {
  rows: KlineRow[]
  levels?: Record<string, { value: number; label: string }[]> | null
}) {
  const price = adjustedPrice(rows[rows.length - 1])
  const sr = levels?.sr ?? []
  const supports = price == null ? [] : sr.filter(item => item.value <= price).sort((a, b) => b.value - a.value).slice(0, 3)
  const resistances = price == null ? [] : sr.filter(item => item.value >= price).sort((a, b) => a.value - b.value).slice(0, 3)
  const distance = (value: number) => {
    if (price == null || price <= 0) return '—'
    const pct = (value / price - 1) * 100
    return `${pct >= 0 ? '+' : ''}${pct.toFixed(1)}%`
  }
  return (
    <section className="rounded-card border border-border/60 bg-surface/40">
      <div className="border-b border-border/40 px-4 py-2.5">
        <div className="text-sm font-medium text-foreground">关键价位</div>
        <div className="mt-0.5 text-[10px] text-muted">成交密集区（前复权坐标）</div>
      </div>
      <div className="space-y-1.5 px-4 py-3">
        {sr.length === 0 && <div className="text-[11px] text-muted">关键价位未计算（日K或价位服务不可用）</div>}
        {resistances.map(item => (
          <div key={`r-${item.value}`} className="flex items-center justify-between text-[11px]">
            <span className="truncate text-bear">压力 · {item.label}</span>
            <span className="ml-2 shrink-0 font-mono text-secondary">
              {item.value.toFixed(2)} <span className="text-muted">({distance(item.value)})</span>
            </span>
          </div>
        ))}
        {resistances.length > 0 && <div className="border-t border-dashed border-border/50" />}
        {supports.map(item => (
          <div key={`s-${item.value}`} className="flex items-center justify-between text-[11px]">
            <span className="truncate text-bull">支撑 · {item.label}</span>
            <span className="ml-2 shrink-0 font-mono text-secondary">
              {item.value.toFixed(2)} <span className="text-muted">({distance(item.value)})</span>
            </span>
          </div>
        ))}
      </div>
    </section>
  )
}
