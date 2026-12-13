import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api, type TradeLogPayload, type TradeLogRecord } from '@/lib/api'
import { QK } from '@/lib/queryKeys'
import { Modal } from '@/components/Modal'
import { cn } from '@/lib/cn'
import { priceCandidates, timesAtPrice } from './tradeLookup'

const PRICE_LIST_ID = 'trade-price-options'

interface Props {
  symbol: string
  name?: string | null
  record: TradeLogRecord | null
  defaultDate: string
  saving: boolean
  onSave: (payload: TradeLogPayload) => void
  onClose: () => void
}

/** 成交记录录入: 只收买卖事实, 盈亏由 FIFO 统一计算。 */
export function TradeEditor({ symbol, name, record, defaultDate, saving, onSave, onClose }: Props) {
  const [side, setSide] = useState<'buy' | 'sell'>(record?.side ?? 'buy')
  const [tradeDate, setTradeDate] = useState(record?.trade_date ?? defaultDate)
  const [tradeTime, setTradeTime] = useState(record?.trade_time ?? '')
  const [price, setPrice] = useState(record ? String(record.price) : '')
  const [quantity, setQuantity] = useState(record ? String(record.quantity) : '')
  const [fee, setFee] = useState(record?.fee != null ? String(record.fee) : '')
  const [note, setNote] = useState(record?.note ?? '')
  // 当日无分钟数据或用户主动改时间时, 回退到手工输入
  const [manualTime, setManualTime] = useState(false)

  // 「记得价格、忘了时分」: 用当日 1m K 反查触及该价的分钟
  const dateReady = /^\d{4}-\d{2}-\d{2}$/.test(tradeDate)
  const dayQuery = useQuery({
    queryKey: QK.minuteDayBars(symbol, tradeDate),
    queryFn: () => api.minuteDayBars(symbol, tradeDate),
    enabled: dateReady,
    staleTime: 5 * 60_000,
    retry: false,
  })
  const bars = dayQuery.data?.bars ?? []
  const priceOptions = useMemo(() => priceCandidates(bars), [bars])
  const priceNumber = Number(price)
  const validPrice = price.trim() !== '' && Number.isFinite(priceNumber) && priceNumber > 0
  const allTimes = useMemo(() => bars.map(bar => bar.time), [bars])
  const matchedTimes = useMemo(
    () => timesAtPrice(bars, validPrice ? priceNumber : null),
    [bars, validPrice, priceNumber],
  )
  // 价格未命中任何分钟时退回全天分钟, 避免下拉变空
  const candidateTimes = matchedTimes.length ? matchedTimes : allTimes
  // 编辑既有记录时保留原时分, 即使当日分钟里没有它
  const timeChoices = tradeTime && !candidateTimes.includes(tradeTime)
    ? [tradeTime, ...candidateTimes]
    : candidateTimes
  const useSelect = bars.length > 0 && !manualTime
  const basisLegacy = dayQuery.data?.basis === 'legacy'

  const error = validate()
  const inputClass = 'h-9 w-full rounded-btn border border-border bg-base px-3 text-xs text-foreground'

  function validate(): string | null {
    if (!dateReady) return '成交日期必须是 YYYY-MM-DD'
    if (tradeTime.trim() !== '' && !/^([01]\d|2[0-3]):[0-5]\d$/.test(tradeTime.trim())) return '成交时间必须是 HH:MM'
    if (!validPrice) return '成交价必须是正数'
    const quantityNumber = Number(quantity)
    if (!quantity.trim() || !Number.isInteger(quantityNumber) || quantityNumber <= 0) return '成交数量必须是正整数'
    if (fee.trim() !== '') {
      const feeNumber = Number(fee)
      if (!Number.isFinite(feeNumber) || feeNumber < 0) return '费用不能为负数'
    }
    return null
  }

  function changeDate(value: string) {
    setTradeDate(value)
    // 换日期后原时分不再是当日候选, 清空避免误存
    if (value !== tradeDate) setTradeTime('')
    setManualTime(false)
  }

  function changePrice(value: string) {
    setPrice(value)
    if (!bars.length) return
    const next = Number(value)
    const allowed = value.trim() !== '' && Number.isFinite(next) && next > 0
      ? timesAtPrice(bars, next)
      : bars.map(bar => bar.time)
    if (allowed.length && tradeTime && !allowed.includes(tradeTime)) setTradeTime('')
  }

  function changeTime(value: string) {
    if (value === '__manual__') {
      setManualTime(true)
      return
    }
    setTradeTime(value)
  }

  function submit() {
    if (error) return
    onSave({
      symbol,
      side,
      trade_date: tradeDate,
      trade_time: tradeTime.trim() || null,
      price: Number(price),
      quantity: Number(quantity),
      fee: fee.trim() === '' ? 0 : Number(fee),
      note: note.trim() || null,
    })
  }

  return (
    <Modal
      onClose={onClose}
      ariaLabel={`录入 ${symbol} 成交记录`}
      panelClassName="w-[92vw] max-w-md bg-surface border border-border rounded-card shadow-xl"
    >
      <div className="space-y-3 p-4">
        <div>
          <div className="text-sm font-medium text-foreground">{record ? '编辑成交记录' : '录入成交记录'}</div>
          <div className="mt-0.5 text-[11px] text-muted">{name || symbol} · 买入标注 B，卖出标注 S，盈亏按 FIFO 计算</div>
        </div>

        <div className="inline-flex items-center rounded border border-border/60 bg-base/60 p-0.5">
          {(['buy', 'sell'] as const).map(item => (
            <button
              key={item}
              type="button"
              aria-pressed={side === item}
              onClick={() => setSide(item)}
              className={cn(
                'h-7 rounded px-3 text-xs transition-colors',
                side === item
                  ? item === 'buy'
                    ? 'bg-bull/20 font-medium text-bull'
                    : 'bg-bear/20 font-medium text-bear'
                  : 'text-muted hover:bg-elevated/60 hover:text-secondary',
              )}
            >
              {item === 'buy' ? '买入' : '卖出'}
            </button>
          ))}
        </div>

        <div className="grid grid-cols-2 gap-2.5">
          <Field label="成交日期 *">
            <input type="date" value={tradeDate} onChange={e => changeDate(e.target.value)} className={inputClass} />
          </Field>
          <Field label="成交时分">
            {useSelect ? (
              <select
                aria-label="成交时分"
                value={tradeTime}
                onChange={e => changeTime(e.target.value)}
                className={inputClass}
              >
                <option value="">请选择…</option>
                {timeChoices.map(time => <option key={time} value={time}>{time}</option>)}
                <option value="__manual__">手动输入…</option>
              </select>
            ) : (
              <input
                type="time"
                aria-label="成交时分"
                value={tradeTime}
                onChange={e => setTradeTime(e.target.value)}
                className={inputClass}
              />
            )}
          </Field>
          <Field label="成交价 *">
            <input
              type="text"
              inputMode="decimal"
              list={PRICE_LIST_ID}
              value={price}
              placeholder="可选可填"
              onChange={e => changePrice(e.target.value)}
              className={inputClass}
            />
            <datalist id={PRICE_LIST_ID}>
              {priceOptions.map(option => <option key={option} value={option} />)}
            </datalist>
          </Field>
          <Field label="数量（股）*">
            <input type="number" min={1} step={1} value={quantity} onChange={e => setQuantity(e.target.value)} className={inputClass} />
          </Field>
          <Field label="费用（元）">
            <input type="number" min={0} step="any" value={fee} placeholder="佣金+印花税" onChange={e => setFee(e.target.value)} className={inputClass} />
          </Field>
          <Field label="备注">
            <input type="text" value={note} maxLength={200} onChange={e => setNote(e.target.value)} className={inputClass} />
          </Field>
        </div>

        <div className="flex items-center justify-between gap-2 text-[11px] text-muted">
          <span>{timeHint()}</span>
          {bars.length > 0 && manualTime && (
            <button type="button" onClick={() => setManualTime(false)} className="shrink-0 underline hover:text-secondary">
              改用下拉
            </button>
          )}
        </div>
        {basisLegacy && (
          <div className="text-[11px] text-muted">分钟数据仍是旧复权基准，候选价可能偏移；建议先迁移到原始价</div>
        )}

        {error && <div className="rounded border border-danger/30 bg-danger/5 px-2 py-1.5 text-[11px] text-danger">{error}</div>}

        <div className="flex justify-end gap-2 pt-1">
          <button type="button" onClick={onClose} className="h-8 rounded-btn border border-border px-3 text-xs text-secondary hover:bg-elevated">
            取消
          </button>
          <button
            type="button"
            onClick={submit}
            disabled={!!error || saving}
            className="h-8 rounded-btn bg-accent px-3 text-xs font-medium text-white hover:bg-accent/90 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {saving ? '保存中…' : '保存'}
          </button>
        </div>
      </div>
    </Modal>
  )

  function timeHint(): string {
    if (!dateReady) return '先选成交日期'
    if (dayQuery.isLoading) return '正在加载当日分钟…'
    if (dayQuery.isError || !dayQuery.data?.has_data) return '该日无分钟数据，时间请手动填写'
    if (validPrice && matchedTimes.length === 0) return `当日无分钟触及 ${priceNumber.toFixed(2)}，已列出全天 ${allTimes.length} 个分钟`
    if (validPrice) return `当日触及 ${priceNumber.toFixed(2)} 的分钟共 ${matchedTimes.length} 个`
    return `未选价格时列出全天 ${allTimes.length} 个分钟`
  }
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="block space-y-1">
      <span className="text-[10px] text-muted">{label}</span>
      {children}
    </label>
  )
}
