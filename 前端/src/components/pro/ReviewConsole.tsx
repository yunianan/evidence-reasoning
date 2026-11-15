import { useCallback, useEffect, useId, useRef, useState } from 'react';
import type { ReviewPayload } from '../../lib/types';

/* ------------------------------------------------------------------ *
 * 令牌类（全部来自 src/theme.css）
 * text-ink / text-ink-sub / bg-paper / bg-white / border-line
 * bg-evidence / text-focus / text-crisis / text-pass
 * text-[var(--color-review)] / font-mono / rounded-card / rounded-btn
 * ------------------------------------------------------------------ */

const SUPPORT_THRESHOLD = 0.5;
const CONFIDENCE_HIGH = 0.8;
const CONFIDENCE_MID = 0.6;
const NOTE_MIN_HEIGHT = 96;
const NOTE_MAX_HEIGHT = 200;

export type ConfidenceTone = 'high' | 'mid' | 'low';

function cx(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(' ');
}

function confidenceTone(value: number): ConfidenceTone {
  if (value >= CONFIDENCE_HIGH) return 'high';
  if (value >= CONFIDENCE_MID) return 'mid';
  return 'low';
}

const CONFIDENCE_TEXT_CLASS: Record<ConfidenceTone, string> = {
  high: 'text-pass',
  mid: 'text-[var(--color-review)]',
  low: 'text-ink-sub',
};

function formatPercent(value: number): string {
  const safe = Number.isFinite(value) ? Math.min(Math.max(value, 0), 1) : 0;
  return `${Math.round(safe * 100)}%`;
}

export interface ReviewConsoleProps {
  payload: ReviewPayload;
  updatedAt?: string;
  onReject?: (note: string) => void;
  onApprove?: (candidateId: string | null, note: string) => void;
  onSubmit?: (payload: { candidateId: string | null; secondaryIds: string[]; note: string }) => void;
  onSaveDraft?: (payload: { candidateId: string | null; secondaryIds: string[]; note: string }) => void;
}

export default function ReviewConsole({
  payload,
  updatedAt = '',
  onReject,
  onApprove,
  onSubmit,
  onSaveDraft,
}: ReviewConsoleProps) {
  const uid = useId();
  const noteId = `${uid}-note`;
  const planPanelId = `${uid}-plan`;

  const { sessionId, candidates, evidence: _evidence, therapyPreview } = payload;

  const [selectedCandidateId, setSelectedCandidateId] = useState<string | null>(
    candidates.find((c) => c.primary)?.code ?? (candidates[0]?.code ?? null),
  );
  const [checkedSecondaryIds, setCheckedSecondaryIds] = useState<string[]>([]);
  const [note, setNote] = useState<string>('');
  const [planOpen, setPlanOpen] = useState<boolean>(true);
  const noteRef = useRef<HTMLTextAreaElement | null>(null);

  /* #15 初始 96px，随内容增长，上限 200px */
  useEffect(() => {
    const el = noteRef.current;
    if (!el) return;
    el.style.height = 'auto';
    const next = Math.min(Math.max(el.scrollHeight, NOTE_MIN_HEIGHT), NOTE_MAX_HEIGHT);
    el.style.height = `${next}px`;
    el.style.overflowY = el.scrollHeight > NOTE_MAX_HEIGHT ? 'auto' : 'hidden';
  }, [note]);

  const toggleSecondary = useCallback((code: string) => {
    setCheckedSecondaryIds((prev) =>
      prev.includes(code) ? prev.filter((item) => item !== code) : [...prev, code],
    );
  }, []);

  const buildPayload = () => ({
    candidateId: selectedCandidateId,
    secondaryIds: checkedSecondaryIds,
    note: note.trim(),
  });

  const handleReject = () => { onReject?.(note.trim()); };
  const handleApprove = () => { onApprove?.(selectedCandidateId, note.trim()); };
  const handleSubmit = () => { onSubmit?.(buildPayload()); };
  const handleSaveDraft = () => { onSaveDraft?.(buildPayload()); };

  /* 拆分主诊断候选 vs 次诊断 */
  const primaryCandidates = candidates.filter((c) => c.primary !== false);
  const secondaryCandidates = candidates.filter((c) => c.primary === false);

  return (
    <section
      aria-label="诊断复核"
      className="flex w-full flex-col gap-4 rounded-card border border-line bg-white p-5 text-sm leading-5 text-ink"
    >
      {/* #19 顶部工具条 */}
      <header className="flex items-start justify-between gap-3">
        <div className="flex min-w-0 flex-col gap-0.5">
          <div className="flex flex-wrap items-center gap-2">
            {/* N-03 标题截断 */}
            <h2 className="shrink-0 whitespace-nowrap text-base font-bold leading-6 text-ink">
              诊断复核
            </h2>
            <span className="shrink-0 font-mono text-xs leading-4 text-ink-sub">{sessionId}</span>
            {/* N-04 「待复核」填充色 pill 徽章：琥珀橙底浅字 */}
            <span
              className="shrink-0 rounded-full px-2 py-0.5 text-xs font-medium leading-4"
              style={{ background: '#FEF3C7', color: '#B45309' }}
            >
              ⚑ 待复核
            </span>
          </div>
        </div>
        {updatedAt ? (
          <time dateTime={updatedAt} className="shrink-0 text-xs leading-4 text-ink-sub">
            {updatedAt}
          </time>
        ) : null}
      </header>

      {/* ── N-02 三栏 grid 布局 ── */}
      {/* lg+: 220px | 1fr | 320px；小屏纵向堆叠 */}
      <div
        className="flex flex-col gap-4 lg:grid lg:items-start lg:gap-4"
        style={{
          gridTemplateColumns: '200px 1fr 460px',
        } as React.CSSProperties}
      >
        {/* ── 左栏：候选列表 ── */}
        <div className="flex flex-col gap-2" style={{ minWidth: 0 }}>
          <h3 className="text-xs font-medium leading-4 text-ink-sub">候选诊断</h3>
          <ul className="flex flex-col gap-1">
            {primaryCandidates.length === 0 ? (
              /* #16 空状态虚线框 */
              <li className="rounded-btn border border-dashed border-line px-3 py-4 text-center text-xs leading-4 text-ink-sub">
                暂无候选诊断
              </li>
            ) : (
              primaryCandidates.map((candidate) => {
                const belowThreshold = candidate.support < SUPPORT_THRESHOLD;
                const tone = confidenceTone(candidate.support);
                const active = selectedCandidateId === candidate.code;

                return (
                  <li key={candidate.code}>
                    <button
                      type="button"
                      aria-pressed={active}
                      onClick={() => setSelectedCandidateId(candidate.code)}
                      className={cx(
                        'flex w-full flex-col gap-0.5 rounded-btn px-2.5 py-2 text-left transition-colors',
                        active ? 'bg-evidence' : 'border border-transparent hover:bg-paper',
                      )}
                      style={
                        active
                          ? {
                              borderLeft: '3px solid var(--color-focus)',
                              borderTop: '1px solid var(--color-line)',
                              borderRight: '1px solid var(--color-line)',
                              borderBottom: '1px solid var(--color-line)',
                              background: 'rgba(37, 99, 235, 0.06)',
                            }
                          : undefined
                      }
                    >
                      {/* #12 编码 + 名称：break-words 防溢出 */}
                      <span className="flex flex-wrap items-baseline gap-2 break-words">
                        <span
                          className={cx(
                            'font-mono text-xs leading-4',
                            belowThreshold ? 'text-[#9CA3AF]' : 'text-ink-sub',
                          )}
                        >
                          {candidate.code}
                        </span>
                        {/* #12 名称 16px bold */}
                        <span
                          className={cx(
                            'break-words text-base font-bold leading-6',
                            belowThreshold ? 'text-[#9CA3AF]' : 'text-ink',
                          )}
                        >
                          {candidate.name}
                        </span>
                      </span>

                      {/* #12 置信度第二行语义色 */}
                      <span className="flex flex-wrap items-center gap-2 text-xs leading-4">
                        <span
                          className={cx(
                            belowThreshold ? 'text-[#9CA3AF]' : CONFIDENCE_TEXT_CLASS[tone],
                          )}
                        >
                          置信度 {formatPercent(candidate.support)}
                        </span>
                        {/* #13 低于阈值：灰色+斜体 */}
                        {belowThreshold ? (
                          <span className="italic text-[#9CA3AF]">低于阈值</span>
                        ) : null}
                      </span>
                    </button>
                  </li>
                );
              })
            )}
          </ul>

          {/* #14 次诊断 checkbox，与主诊断区隔 20px */}
          {secondaryCandidates.length > 0 ? (
            <div className="mt-5 flex flex-col gap-1">
              <h3 className="text-xs font-medium leading-4 text-ink-sub">次诊断</h3>
              {secondaryCandidates.map((item) => {
                const checked = checkedSecondaryIds.includes(item.code);
                const inputId = `${uid}-sec-${item.code}`;
                return (
                  <label
                    key={item.code}
                    htmlFor={inputId}
                    className="flex min-h-[44px] cursor-pointer items-center gap-2 rounded-btn px-2.5 py-1.5 transition-colors hover:bg-paper"
                  >
                    <input
                      id={inputId}
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggleSecondary(item.code)}
                      className="h-4 w-4 shrink-0 cursor-pointer rounded focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus"
                      style={{ accentColor: 'var(--color-pass)' }}
                    />
                    <span className="break-words text-sm leading-5 text-ink">{item.name}</span>
                    <span className="shrink-0 font-mono text-xs leading-4 text-ink-sub">
                      {item.code}
                    </span>
                  </label>
                );
              })}
            </div>
          ) : null}

          {/* 底部说明行 */}
          <p className="mt-2 text-xs leading-4 text-ink-sub">支持度阈值 {SUPPORT_THRESHOLD}</p>
        </div>

        {/* ── 中栏：证据面板 ── */}
        {/* min-w-0 防止 flex/grid 子元素溢出 */}
        <div className="flex min-w-0 flex-col gap-3">
          <h3 className="text-xs font-medium leading-4 text-ink-sub">支持证据</h3>
          {selectedCandidateId && _evidence[selectedCandidateId] ? (
            <div className="flex flex-col gap-3">
              {/* 引用原文 blockquote */}
              <blockquote
                className="break-words rounded-btn px-3 py-2 text-sm leading-5 text-ink"
                style={{
                  borderLeft: '3px solid var(--color-focus)',
                  background: 'var(--color-evidence)',
                }}
              >
                <p className="mb-1 break-words">{_evidence[selectedCandidateId].quote}</p>
                <footer className="text-xs leading-4 text-ink-sub">
                  — {_evidence[selectedCandidateId].source}
                </footer>
              </blockquote>

              {/* 标准核对 */}
              <ul className="flex flex-col gap-1">
                {_evidence[selectedCandidateId].checks.map((check, idx) => {
                  const icon =
                    check.pass === true ? '✓' : check.pass === false ? '✗' : '△';
                  const iconClass =
                    check.pass === true
                      ? 'text-pass'
                      : check.pass === false
                      ? 'text-crisis'
                      : 'text-[var(--color-review)]';
                  return (
                    <li key={idx} className="flex items-center gap-2 text-xs leading-4">
                      <span className={cx('shrink-0 font-mono font-bold', iconClass)}>{icon}</span>
                      <span className="break-words text-ink">{check.label}</span>
                    </li>
                  );
                })}
              </ul>
            </div>
          ) : (
            /* #16 空状态虚线框 */
            <div className="flex min-h-16 items-center justify-center rounded-btn border border-dashed border-line px-3 py-4">
              <p className="text-xs leading-4 text-ink-sub">选择候选诊断后显示支持证据</p>
            </div>
          )}

          {/* 中栏结尾标记：左对齐 + 上分割线，像内容区自然结尾 */}
          <div className="mt-4 border-t border-line pt-3 text-left">
            <span className="text-xs leading-4 text-ink-sub">— 暂无更多记录 —</span>
          </div>
        </div>

        {/* ── 右栏：操作区 ── */}
        {/* min-w-0 + min-width 280px 防止内容被挤压逐字竖排 */}
        <div
          className="flex flex-col gap-3"
          style={{ minWidth: '280px' }}
        >
          {/* 主 / 次编码显示 */}
          {selectedCandidateId ? (
            <div className="rounded-btn border border-line bg-paper px-3 py-2">
              <p className="text-xs leading-4 text-ink-sub">主诊断编码</p>
              <p className="mt-0.5 break-all font-mono text-xs font-bold leading-4 text-ink">
                {selectedCandidateId}
              </p>
              {checkedSecondaryIds.length > 0 ? (
                <>
                  <p className="mt-2 text-xs leading-4 text-ink-sub">次诊断</p>
                  {checkedSecondaryIds.map((code) => (
                    <p key={code} className="mt-0.5 break-all font-mono text-xs leading-4 text-ink">
                      {code}
                    </p>
                  ))}
                </>
              ) : null}
            </div>
          ) : null}

          {/* #15 备注 textarea：96px auto-grow 200px */}
          <div className="flex flex-col gap-1.5">
            <label
              htmlFor={noteId}
              className="text-xs font-medium leading-4 text-ink-sub"
            >
              复核备注
            </label>
            <textarea
              id={noteId}
              ref={noteRef}
              value={note}
              rows={3}
              onChange={(event) => setNote(event.target.value)}
              placeholder="补充复核意见（可选）"
              style={{
                minHeight: NOTE_MIN_HEIGHT,
                maxHeight: NOTE_MAX_HEIGHT,
                resize: 'none',
              }}
              className="w-full rounded-btn border border-line bg-white px-2.5 py-2 text-sm leading-5 text-ink outline-none transition-colors placeholder:text-[#9CA3AF] focus:border-focus"
            />
          </div>

          {/* #17 操作按钮组（置于 L4 预览之前，主 CTA 始终可见） */}
          <footer className="flex flex-col gap-3">
            {/* 驳回 + 批准：批准更宽（1.6:1）体现默认流向 */}
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={handleReject}
                className="h-11 flex-[1] rounded-btn border-[1.5px] border-[#DC2626] bg-white text-sm font-medium leading-5 text-[#DC2626] transition-colors hover:bg-[#FEF2F2] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus"
              >
                驳回 ✗
              </button>
              <button
                type="button"
                onClick={handleApprove}
                className="h-11 flex-[1.6] rounded-btn text-sm font-medium leading-5 text-white transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus"
                style={{ background: 'var(--color-navy)' }}
              >
                批准并推进 L4 ✓
              </button>
            </div>

            {/* 1px 分隔线 */}
            <div className="border-t border-line pt-3">
              {/* #17 提交复核 + 保存草稿同行，各自 nowrap */}
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={handleSubmit}
                  className="h-11 flex-1 whitespace-nowrap rounded-btn text-sm font-medium leading-5 text-white transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus"
                  style={{ background: 'var(--color-pass)' }}
                >
                  提交复核
                </button>
                {/* #17 保存草稿：ghost，whitespace-nowrap 防截断 */}
                <button
                  type="button"
                  onClick={handleSaveDraft}
                  className="h-11 shrink-0 whitespace-nowrap rounded-btn border border-line bg-transparent px-4 text-sm font-medium leading-5 text-ink-sub transition-colors hover:bg-paper hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus"
                >
                  保存草稿
                </button>
              </div>
            </div>
          </footer>

          {/* N-07 L4 治疗计划预览区：浅背景与备注区明确区隔（置于最底部） */}
          <div
            className="flex flex-col gap-2 rounded-btn p-2"
            style={{ background: '#F8F9FC' }}
          >
            <button
              type="button"
              aria-expanded={planOpen}
              aria-controls={planPanelId}
              onClick={() => setPlanOpen((prev) => !prev)}
              className="flex w-full items-center justify-between gap-3 rounded-btn border border-line bg-white px-2.5 py-2 text-left transition-colors hover:bg-paper focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus"
            >
              <span className="flex min-w-0 flex-col gap-0.5">
                <span className="whitespace-nowrap text-sm font-medium leading-5 text-ink">
                  L4 治疗计划预览
                </span>
                <span className="text-xs leading-4 text-ink-sub">依据当前诊断自动生成</span>
              </span>
              <span className="shrink-0 text-xs leading-4 text-ink-sub">
                {planOpen ? '收起 ▲' : '展开 ▼'}
              </span>
            </button>

            {planOpen ? (
              <div id={planPanelId} className="flex flex-col gap-2">
                {therapyPreview.length === 0 ? (
                  /* #16 空状态：1px 虚线边框 */
                  <div
                    className="flex min-h-16 items-center justify-center rounded-btn px-3 py-4"
                    style={{ border: '1px dashed var(--color-line)' }}
                  >
                    <p className="text-xs leading-4 text-ink-sub">完成诊断复核后自动生成</p>
                  </div>
                ) : (
                  <ul className="flex flex-col gap-2">
                    {therapyPreview.map((item, index) => (
                      <li
                        key={index}
                        className="rounded-btn border border-line bg-white px-2.5 py-2"
                      >
                        <p className="break-words text-sm leading-5 text-ink">
                          <span className="mr-1.5 font-mono text-xs leading-4 text-ink-sub">
                            L4-{String(index + 1).padStart(2, '0')}
                          </span>
                          {item}
                        </p>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            ) : null}
          </div>
        </div>
      </div>
    </section>
  );
}
