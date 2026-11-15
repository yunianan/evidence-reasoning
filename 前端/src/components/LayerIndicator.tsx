export interface LayerIndicatorProps {
  phase: string;
  percent: number;
  tone?: 'normal' | 'crisis';
}

const TRACK = '#DDE3EC';
const FILL = '#1E7F5E';

export default function LayerIndicator({
  phase,
  percent,
  tone = 'normal',
}: LayerIndicatorProps) {
  const safePercent = Number.isFinite(percent)
    ? Math.min(100, Math.max(0, Math.round(percent)))
    : 0;
  const isCrisis = tone === 'crisis';

  return (
    <section
      className="w-full rounded-2xl border border-line bg-paper px-4 py-3"
      aria-label={isCrisis ? '干预进度（需关注）' : '干预进度'}
      data-tone={tone}
    >
      <div className="flex items-baseline justify-between gap-3">
        <div className="flex min-w-0 items-baseline gap-2">
          <span className="shrink-0 text-[12px] leading-4 text-[#6B7280]">当前阶段</span>
          <span className="truncate text-[14px] font-medium leading-5 text-[#111827]">
            {phase}
          </span>
        </div>
        <span className="shrink-0 font-mono text-[12px] leading-4 tabular-nums text-[#6B7280]">
          {safePercent}%
        </span>
      </div>

      <div
        className="mt-2 h-[3px] w-full overflow-hidden rounded-full"
        style={{ backgroundColor: 'rgba(26, 58, 92, 0.12)' }}
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={safePercent}
        aria-valuetext={`${phase}，已完成 ${safePercent}%`}
      >
        <div
          className="h-full rounded-full transition-[width] duration-300 ease-out"
          style={{ width: `${safePercent}%`, backgroundColor: isCrisis ? '#C0392B' : '#2E5D8F' }}
        />
      </div>
    </section>
  );
}
