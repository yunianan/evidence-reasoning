import { useCallback, useEffect, useId, useRef, useState } from 'react';
import type { ReviewCheck, ReviewPayload } from '../../lib/types';

/* ------------------------------------------------------------------ *
 * 令牌类（全部来自 src/theme.css）
 * text-ink / text-ink-sub / bg-paper / bg-white / border-line
 * bg-evidence / text-focus / text-crisis / text-pass
 * text-[var(--color-review)] / font-mono / rounded-card / rounded-btn
 * ------------------------------------------------------------------ */

const SUPPORT_THRESHOLD = 0.5;
const SUPPORT_HIGH = 0.75;
const NOTE_MIN_HEIGHT = 96;
const NOTE_MAX_HEIGHT = 200;

export type SupportTone = 'high' | 'mid' | 'low';

function cx(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(' ');
}

/** 证据支持度分段色阶：≥75% 绿、50–74% 琥珀、<50% 灰 */
function supportTone(value: number): SupportTone {
  if (value >= SUPPORT_HIGH) return 'high';
  if (value >= SUPPORT_THRESHOLD) return 'mid';
  return 'low';
}

const SUPPORT_TEXT_CLASS: Record<SupportTone, string> = {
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

  // 会话隔离：切换患者（sessionId 变化）时重置草稿，避免跨患者复核状态残留
  useEffect(() => {
    setSelectedCandidateId(candidates.find((c) => c.primary)?.code ?? (candidates[0]?.code ?? null));
    setCheckedSecondaryIds([]);
    setNote('');
  }, [sessionId, candidates]);

  // 初始 96px，随内容增长，上限 200px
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

  // 拆分主诊断候选 vs 次诊断候选（primary: false 归入次诊断）
  const primaryCandidates = candidates.filter((c) => c.primary !== false);
  const secondaryCandidates = candidates.filter((c) => c.primary === false);

  // 选中候选的证据核对项：矛盾/缺证项置顶，先呈现矛盾证据再允许放行
  const selectedEvidence = selectedCandidateId ? _evidence[selectedCandidateId] : undefined;
  const sortedChecks: ReviewCheck[] = selectedEvidence
    ? [...selectedEvidence.checks].sort((a, b) => {
        const weight = (pass: boolean | 'pending') => (pass === true ? 1 : 0);
        return weight(a.pass) - weight(b.pass);
      })
    : [];

  // 存在矛盾（false）或缺证（pending）核对项时，未填写人工判断依据前不可一键批准
  const hasUnresolved = !sortedChecks.length || sortedChecks.some((check) => check.pass !== true)
    || checkedSecondaryIds.some((code) => !_evidence[code]?.checks.length
      || _evidence[code].checks.some((check) => check.pass !== true));
  const canRelease = selectedCandidateId !== null && (!hasUnresolved || note.trim().length > 0);

  const checkIcon = (pass: boolean | 'pending') =>
    pass === true ? '✓' : pass === false ? '✗' : '△';
  const checkIconClass = (pass: boolean | 'pending') =>
    pass === true ? 'text-pass' : pass === false ? 'text-crisis' : 'text-[var(--color-review)]';

  return (
    <section
      aria-label="诊断复核"
      className="flex w-full flex-col gap-4 rounded-card border border-line bg-white p-3 text-sm leading-5 text-ink sm:p-5"
    >
      {/* 顶部工具条 */}
      <header className="flex items-start justify-between gap-3">
        <div className="flex min-w-0 flex-col gap-0.5">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="shrink-0 whitespace-nowrap text-base font-bold leading-6 text-ink">
              诊断复核
            </h2>
            <span className="shrink-0 font-mono text-xs leading-4 text-ink-sub">{sessionId}</span>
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

      {/* 三栏 grid 布局：lg+ 200px | 1fr | 460px；小屏纵向堆叠 */}
      <div
        className="flex flex-col gap-4 xl:grid xl:grid-cols-[minmax(170px,0.8fr)_minmax(220px,1.2fr)_minmax(250px,1fr)] xl:items-start"
      >
        {/* 左栏：候选列表 */}
        <div className="flex flex-col gap-2" style={{ minWidth: 0 }}>
          <h3 className="text-xs font-medium leading-4 text-ink-sub">候选诊断</h3>
          <ul className="flex flex-col gap-1">
            {primaryCandidates.length === 0 ? (
              <li className="rounded-btn border border-dashed border-line px-3 py-4 text-center text-xs leading-4 text-ink-sub">
                暂无候选诊断
              </li>
            ) : (
              primaryCandidates.map((candidate) => {
                const belowThreshold = candidate.support < SUPPORT_THRESHOLD;
                const tone = supportTone(candidate.support);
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
                      <span className="flex flex-wrap items-baseline gap-2 break-words">
                        <span
                          className={cx(
                            'font-mono text-xs leading-4',
                            belowThreshold ? 'text-[#9CA3AF]' : 'text-ink-sub',
                          )}
                        >
                          {candidate.code}
                        </span>
                        <span
                          className={cx(
                            'break-words text-base font-bold leading-6',
                            belowThreshold ? 'text-[#9CA3AF]' : 'text-ink',
                          )}
                        >
                          {candidate.name}
                        </span>
                      </span>

                      <span className="flex flex-wrap items-center gap-2 text-xs leading-4">
                        <span
                          className={cx(
                            belowThreshold ? 'text-[#9CA3AF]' : SUPPORT_TEXT_CLASS[tone],
                          )}
                        >
                          证据支持度 {formatPercent(candidate.support)}
                        </span>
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

          <p className="mt-2 text-xs leading-4 text-ink-sub">支持度阈值 {SUPPORT_THRESHOLD}</p>
        </div>

        {/* 中栏：证据面板 */}
        <div className="flex min-w-0 flex-col gap-3 rounded-[10px] border border-line bg-[#FBFCFE] p-3">
          <h3 className="text-xs font-medium leading-4 text-ink-sub">支持证据</h3>
          {selectedCandidateId && selectedEvidence ? (
            <div className="flex flex-col gap-3">
              <blockquote
                className="break-words rounded-btn px-3 py-2 text-sm leading-5 text-ink"
                style={{
                  borderLeft: '3px solid var(--color-focus)',
                  background: 'var(--color-evidence)',
                }}
              >
                <p className="mb-1 break-words">{selectedEvidence.quote}</p>
                <footer className="text-xs leading-4 text-ink-sub">
                  — {selectedEvidence.source}
                </footer>
              </blockquote>

              {/* 标准核对：矛盾/缺证项置顶为"待补问"，并给出原话定位 */}
              <ul className="flex flex-col gap-1.5">
                {sortedChecks.map((check, idx) => {
                  const unresolved = check.pass !== true;
                  return (
                    <li key={idx} className="flex flex-col gap-0.5">
                      <div className="flex items-center gap-2 text-xs leading-4">
                        <span className={cx('shrink-0 font-mono font-bold', checkIconClass(check.pass))}>
                          {checkIcon(check.pass)}
                        </span>
                        <span className="break-words text-ink">{check.label}</span>
                        {check.pass === false ? (
                          <span className="shrink-0 rounded-[3px] bg-[#FEE2E2] px-1 py-px text-[11px] leading-4 text-[#991B1B]">
                            矛盾
                          </span>
                        ) : check.pass === 'pending' ? (
                          <span className="shrink-0 rounded-[3px] bg-[#FCF3E7] px-1 py-px text-[11px] leading-4 text-[#8F5E10]">
                            待补问
                          </span>
                        ) : null}
                      </div>
                      {unresolved && check.quote ? (
                        <p className="ml-5 break-words text-[11px] leading-4 text-[#6B7280]">
                          原话：「{check.quote}」
                        </p>
                      ) : null}
                    </li>
                  );
                })}
              </ul>
            </div>
          ) : (
            <div className="flex min-h-16 items-center justify-center rounded-btn border border-dashed border-line px-3 py-4">
              <p className="text-xs leading-4 text-ink-sub">
                {selectedCandidateId ? '当前候选缺少证据记录' : '请选择候选诊断'}
              </p>
            </div>
          )}

          <div className="mt-4 border-t border-line pt-3 text-left">
            <span className="text-xs leading-4 text-ink-sub">— 暂无更多记录 —</span>
          </div>
        </div>

        {/* 右栏：操作区 */}
        <div
          className="flex flex-col gap-3 rounded-[10px] border border-line bg-[#FBFCFE] p-3"
        >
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

          <div className="flex flex-col gap-1.5">
            <label htmlFor={noteId} className="text-xs font-medium leading-4 text-ink-sub">
              复核备注
            </label>
            <textarea
              id={noteId}
              ref={noteRef}
              value={note}
              rows={3}
              onChange={(event) => setNote(event.target.value)}
              placeholder={hasUnresolved ? '存在矛盾/缺证项，请补充人工判断依据后再放行' : '补充复核意见（可选）'}
              style={{ minHeight: NOTE_MIN_HEIGHT, maxHeight: NOTE_MAX_HEIGHT, resize: 'none' }}
              className="w-full rounded-btn border border-line bg-white px-2.5 py-2 text-sm leading-5 text-ink outline-none transition-colors placeholder:text-[#9CA3AF] focus:border-focus"
            />
            {hasUnresolved && !canRelease ? (
              <p className="text-xs leading-4 text-[#8F5E10]">
                需先处理上方"矛盾/待补问"项，或填写复核备注作为人工判断依据。
              </p>
            ) : null}
          </div>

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
                disabled={!canRelease}
                title={canRelease ? undefined : '存在矛盾/缺证项，请先补充复核备注'}
                className="h-11 flex-[1.6] rounded-btn text-sm font-medium leading-5 text-white transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus disabled:cursor-not-allowed disabled:opacity-45"
                style={{ background: 'var(--color-navy)' }}
              >
                批准并推进 L4 ✓
              </button>
            </div>

            <div className="border-t border-line pt-3">
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={handleSubmit}
                  disabled={!canRelease}
                  title={canRelease ? undefined : '存在矛盾/缺证项，请先补充复核备注'}
                  className="h-11 flex-1 whitespace-nowrap rounded-btn text-sm font-medium leading-5 text-white transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus disabled:cursor-not-allowed disabled:opacity-45"
                  style={{ background: 'var(--color-pass)' }}
                >
                  提交复核
                </button>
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

          {/* L4 治疗计划预览区 */}
          <div className="flex flex-col gap-2 rounded-btn p-2" style={{ background: '#F8F9FC' }}>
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
                  <div
                    className="flex min-h-16 items-center justify-center rounded-btn px-3 py-4"
                    style={{ border: '1px dashed var(--color-line)' }}
                  >
                    <p className="text-xs leading-4 text-ink-sub">完成诊断复核后自动生成</p>
                  </div>
                ) : (
                  <ul className="flex flex-col gap-2">
                    {therapyPreview.map((item, index) => (
                      <li key={index} className="rounded-btn border border-line bg-white px-2.5 py-2">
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
