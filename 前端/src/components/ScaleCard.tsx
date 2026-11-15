import { useId, useState } from 'react';
import type { ScalePayload } from '../lib/types';

export interface ScaleCardProps {
  payload: ScalePayload;
  /** 不含本题的历史累计分 */
  accumulated?: number;
  onSelect?: (v: number) => void;
  onPrev?: () => void;
  onConfirm?: (v: number | null) => void;
}

const FOCUS = '#2563EB';

export default function ScaleCard({
  payload,
  accumulated = 0,
  onSelect,
  onPrev,
  onConfirm,
}: ScaleCardProps) {
  const questionId = useId();
  const [picked, setPicked] = useState<number | null>(payload.prevValue ?? null);
  // 题号变化时重置（不随 payload 引用变化重置，避免父组件重渲染清空已选答案）
  const [lastIndex, setLastIndex] = useState<number>(payload.index);
  if (payload.index !== lastIndex) {
    setLastIndex(payload.index);
    setPicked(payload.prevValue ?? null);
  }

  const { scale, scaleTitle, index, total, question, options, supportLine } = payload;
  const percent = total > 0 ? Math.min(100, Math.round((index / total) * 100)) : 0;
  const canConfirm = picked !== null;

  const handleSelect = (value: number) => {
    setPicked(value);
    onSelect?.(value);
  };

  return (
    <section
      className="w-full rounded-card border border-line bg-white p-4"
      aria-labelledby={questionId}
    >
      <header>
        <p className="font-mono text-[12px] leading-4 text-ink-sub">
          {scale} · 第 {index} 题 / 共 {total} 题
        </p>
        <h2 id={questionId} className="mt-1 text-[16px] font-semibold leading-6 text-ink">
          {question}
        </h2>
        <p className="mt-1 text-[12px] leading-4 text-ink-sub">{scaleTitle}</p>
        {/* 轻量进度 */}
        <div
          className="mt-2 h-[3px] w-full overflow-hidden rounded-full"
          style={{ backgroundColor: 'rgba(26, 58, 92, 0.12)' }}
          role="progressbar"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={percent}
          aria-label={`${scale} 完成 ${percent}%`}
        >
          <div
            className="h-full rounded-full transition-[width] duration-300 ease-out"
            style={{ width: `${percent}%`, backgroundColor: '#2E5D8F' }}
          />
        </div>
      </header>

      <ul className="mt-3 space-y-1.5" role="radiogroup" aria-labelledby={questionId}>
        {options.map((option, i) => {
          const selected = picked === option.value;
          return (
            <li key={`${i}-${option.value}`}>
              <button
                type="button"
                role="radio"
                aria-checked={selected}
                onClick={() => handleSelect(option.value)}
                className={[
                  'flex w-full items-center gap-3 rounded-btn border px-4 py-2.5 text-left transition-colors',
                  'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#2563EB]',
                  selected
                    ? 'border-line border-l-[3px] border-l-[#2563EB] bg-[#EEF3FB]'
                    : 'border-line border-l-[3px] border-l-transparent hover:bg-[#EEF3FB]',
                ].join(' ')}
              >
                <span
                  className={`flex h-4 w-4 shrink-0 items-center justify-center rounded-full border ${
                    selected ? 'border-[#2563EB]' : 'border-[#9CA3AF]'
                  }`}
                >
                  {selected ? <span className="h-2 w-2 rounded-full bg-[#2563EB]" /> : null}
                </span>
                <span className="min-w-0 flex-1 text-[14px] leading-5 text-ink">{option.label}</span>
                <span className="shrink-0 font-mono text-[12px] leading-4 tabular-nums text-ink-sub">
                  {option.value} 分
                </span>
              </button>
            </li>
          );
        })}
      </ul>

      <footer className="mt-3 border-t border-[rgba(0,0,0,0.08)] pt-3">
        {/* 未作答不显示计分（避免把"未作答"与"0 分"混淆） */}
        {picked !== null ? (
          <p className="text-[11px] leading-4 text-[#B0B7C3]">
            本题计 {picked} 分 · 累计 {accumulated + picked} 分
          </p>
        ) : (
          <p className="text-[11px] leading-4 text-[#B0B7C3]">请选择后计分</p>
        )}
        {supportLine ? (
          <p className="mt-1 text-[12px] leading-4 text-ink-sub">{supportLine}</p>
        ) : null}

        <div className="mt-3 flex items-center justify-between gap-3">
          <button
            type="button"
            onClick={onPrev}
            disabled={!onPrev}
            className="rounded-[4px] px-4 py-2.5 text-[14px] font-medium leading-5 text-[#2563EB] transition-colors hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#2563EB] disabled:cursor-not-allowed disabled:text-[#9CA3AF] disabled:no-underline"
          >
            ← 上一题
          </button>
          <button
            type="button"
            onClick={() => onConfirm?.(picked)}
            disabled={!canConfirm}
            className={[
              'rounded-[4px] px-4 py-2.5 text-[14px] font-medium leading-5 transition-colors',
              'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#2563EB]',
              canConfirm
                ? 'bg-[#2563EB] text-white hover:opacity-90'
                : 'cursor-not-allowed bg-[#DDE3EC] text-[#9CA3AF]',
            ].join(' ')}
          >
            确认 →
          </button>
        </div>
      </footer>
    </section>
  );
}
