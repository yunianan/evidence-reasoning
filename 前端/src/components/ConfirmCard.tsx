import { useState } from 'react';
import type { ConfirmationDecision, ConfirmAction, ConfirmField, ConfirmPayload, PatientConfirmation } from '../lib/types';

/* 组件内样式常量：集中复用，避免重复书写 */
const CARD =
  'rounded-[12px] border border-[var(--color-line)] bg-white p-4 shadow-[0_4px_20px_rgba(16,24,40,0.06)] sm:p-5';
const TITLE = 'text-[16px] font-bold leading-6 text-[var(--color-navy)]';
const META = 'font-mono text-[12px] leading-4 text-[#6B7280]';
const ROW = 'flex items-start gap-2 border-b border-[rgba(0,0,0,0.06)] py-2.5 last:border-b-0';
const LABEL = 'w-[72px] shrink-0 pt-0.5 text-[12px] leading-5 text-[#6B7280]';
const VALUE = 'min-w-0 flex-1 text-[14px] leading-5 break-words text-[#111827]';
const FOCUS =
  'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-focus)]';
const BTN = `rounded-[var(--radius-btn)] px-3 py-2 text-[14px] leading-none transition-colors duration-100 ${FOCUS}`;
const BTN_GHOST = `${BTN} border border-[var(--color-line)] bg-white text-[#6B7280] hover:bg-[var(--color-mist)]`;
const BTN_PRIMARY = `${BTN} bg-[var(--color-navy)] text-white hover:opacity-90`;
const BTN_SM = `rounded-[var(--radius-btn)] px-2 py-1.5 text-[12px] leading-none transition-colors duration-100 ${FOCUS}`;
const BTN_SM_PRIMARY = `${BTN_SM} bg-[var(--color-navy)] text-white hover:opacity-90`;
const BTN_SM_GHOST = `${BTN_SM} border border-[var(--color-line)] bg-white text-[#6B7280] hover:bg-[var(--color-mist)]`;
const LINK = `inline-flex shrink-0 items-center rounded-[var(--radius-btn)] px-2 py-2 text-[12px] leading-4 text-[#2563EB] no-underline transition-colors duration-100 hover:underline ${FOCUS}`;
const INPUT =
  'w-full rounded-[var(--radius-btn)] border border-[var(--color-line)] bg-white px-2 py-1.5 text-[14px] ' +
  'text-[#111827] outline-none transition-colors duration-100 ' +
  'focus:border-[var(--color-focus)] focus:ring-2 focus:ring-[var(--color-focus)]/30';
/* 已修改标记：浅蓝底 + 品牌蓝描边 + 深靛蓝文字 */
const TAG =
  'shrink-0 rounded-[3px] border border-[#2563EB] bg-[#EEF3FB] px-1.5 py-px text-[12px] leading-tight text-[#1A3A5C]';

/** 量表徽章：数字用 monospace；按严重程度着色（纯色低饱和底，无描边）
 *  顺序关键：先判"明确否定/轻度"，再判"重度"，避免"未达到重度"被误标红。 */
function severityTone(text: string): string {
  if (/未达到|未达|未见|无明显|未发现|轻度|很轻|正常|无异常/.test(text)) {
    return 'bg-[#DCFCE7] text-[#166534]';
  }
  if (/中重度|极重|非常严重|重度|严重/.test(text)) {
    return 'bg-[#FEE2E2] text-[#991B1B]';
  }
  if (/中度|筛查提示|进一步关注/.test(text)) {
    return 'bg-[#FCF3E7] text-[#8F5E10]';
  }
  return 'bg-[#EEF3FB] text-[#1A3A5C]';
}

/** 量表徽章：数字用 monospace、其余保留标签色 */
function ScaleBadge({ text }: { text: string }) {
  const m = /^(.*?)(\d+(?:\.\d+)?)(.*)$/.exec(text);
  return (
    <span className={`shrink-0 rounded-[4px] px-2 py-0.5 text-[12px] leading-tight ${severityTone(text)}`}>
      {m ? (
        <>
          {m[1]}
          <span className="font-mono">{m[2]}</span>
          {m[3]}
        </>
      ) : (
        text
      )}
    </span>
  );
}

const PATIENT_ACTIONS = [
  { action: 'pause', label: '暂停评估', className: BTN_GHOST },
  { action: 'revise', label: '需要修改', className: BTN_GHOST },
  { action: 'continue', label: '确认', className: BTN_PRIMARY },
] as const;

interface PatientConfirmationCardProps {
  payload: PatientConfirmation;
  onDecision?: (decision: ConfirmationDecision) => void;
  busy?: boolean;
}

export function PatientConfirmationCard({ payload, onDecision, busy }: PatientConfirmationCardProps) {
  return (
    <section className={CARD}>
      <h2 className={TITLE}>{payload.title}</h2>
      {payload.profile_summary.length > 0 && (
        <ul className="mt-3 space-y-2 text-sm text-ink">
          {payload.profile_summary.map((summary, index) => <li key={index}>{summary}</li>)}
        </ul>
      )}
      {(payload.scale_summary?.length ?? 0) > 0 && (
        <div className="mt-3 flex flex-wrap gap-2">
          {payload.scale_summary.map((summary, index) => <ScaleBadge key={index} text={summary} />)}
        </div>
      )}
      <p className="mt-3 text-sm text-ink">{payload.initial_impression}</p>
      <p className="mt-2 text-xs leading-relaxed text-ink-sub">{payload.disclaimer}</p>
      {onDecision && (
        <>
          <p className="mt-2 text-sm text-ink">{payload.next_step}</p>
          <div className="mt-4 flex flex-wrap justify-end gap-2">
            {PATIENT_ACTIONS.filter(({ action }) => payload.actions.includes(action)).map(({ action, label, className }) => (
              <button
                key={action}
                type="button"
                disabled={busy}
                className={`${className} disabled:opacity-50`}
                onClick={() => onDecision(action)}
              >
                {label}
              </button>
            ))}
          </div>
        </>
      )}
    </section>
  );
}

interface Props {
  payload: ConfirmPayload;
  onSubmit?: (action: ConfirmAction, edits?: Record<string, string>) => void;
}

export default function ConfirmCard({ payload, onSubmit }: Props) {
  const [editingKey, setEditingKey] = useState<string | null>(null);
  const [draft, setDraft] = useState('');
  const [values, setValues] = useState<Record<string, string>>({});
  const [editedKeys, setEditedKeys] = useState<string[]>([]);
  const [done, setDone] = useState(false);


  const startEdit = (f: ConfirmField) => {
    setEditingKey(f.key);
    setDraft(values[f.key] ?? f.value);
  };

  const cancelEdit = () => {
    setEditingKey(null);
    setDraft('');
  };

  const saveEdit = (f: ConfirmField) => {
    const next = draft.trim();
    if (!next) return;
    setValues((prev) => ({ ...prev, [f.key]: next }));
    setEditedKeys((prev) => (prev.includes(f.key) ? prev : [...prev, f.key]));
    setEditingKey(null);
    onSubmit?.('edit', { [f.key]: next });
  };

  /** 单一确认动作：无论是否修改，都发送 confirm 并携带完整 edits */
  const handleConfirm = () => {
    if (editingKey !== null) return; // 有未保存草稿时先保存/取消
    setDone(true);
    const edits = Object.keys(values).length > 0 ? values : undefined;
    onSubmit?.('confirm', edits);
  };

  return (
    <section className={CARD}>
      {/* 1. 标题行 */}
      <header className="mb-3 flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <h2 className={TITLE}>患者画像确认</h2>
        <span className={META}>访谈示例</span>
      </header>

      {/* 2. 字段区 */}
      <ul className="border-t border-[var(--color-line)]">
        {payload.fields.map((f) => {
          const editing = editingKey === f.key;
          const isEdited = f.edited || editedKeys.includes(f.key);
          const shown = values[f.key] ?? f.value;
          return (
            <li key={f.key} className={ROW}>
              <span className={LABEL}>{f.label}</span>

              {editing ? (
                <div className="min-w-0 flex-1">
                  <input
                    autoFocus
                    aria-label={f.label}
                    className={INPUT}
                    value={draft}
                    onChange={(e) => setDraft(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') saveEdit(f);
                      if (e.key === 'Escape') cancelEdit();
                    }}
                  />
                  <div className="mt-1.5 flex gap-1.5">
                    <button type="button" className={BTN_SM_PRIMARY} onClick={() => saveEdit(f)}>
                      保存
                    </button>
                    <button type="button" className={BTN_SM_GHOST} onClick={cancelEdit}>
                      取消
                    </button>
                  </div>
                </div>
              ) : (
                <>
                  <span className={VALUE}>{shown}</span>
                  <div className="ml-auto flex shrink-0 items-center justify-end gap-1.5">
                    {isEdited && <span className={TAG}>已修改</span>}
                    <button
                      type="button"
                      className={LINK}
                      aria-label={`修改${f.label}`}
                      onClick={() => startEdit(f)}
                    >
                      修改
                    </button>
                  </div>
                </>
              )}
            </li>
          );
        })}
      </ul>

      {/* 3. 量表摘要行 */}
      {payload.scaleSummary.length > 0 && (
        <div className="mt-3 flex flex-wrap gap-2">
          {payload.scaleSummary.map((s, i) => (
            <ScaleBadge key={`${i}-${s}`} text={s} />
          ))}
        </div>
      )}

      {/* 4. 免责声明（信息性图标用中性灰蓝，不与量表语义色冲突） */}
      <p className="mt-3 text-[12px] leading-relaxed text-[#6B7280]">
        <span aria-hidden="true" className="mr-1 text-[#6B7FA3]">ⓘ </span>
        {payload.disclaimer}
      </p>

      {/* 5. 按钮行 / 成功态 */}
      <div className="mt-4 flex justify-end" aria-live="polite">
        {done ? (
          <p tabIndex={-1} ref={(el) => el?.focus()} className="text-[14px] text-[var(--color-pass)]">
            ✓ 已确认示例画像
          </p>
        ) : (
          <div className="flex w-full flex-wrap justify-end gap-2">
            {onSubmit && <button
              type="button"
              className={BTN_GHOST}
              onClick={() => {
                if (window.confirm('确定要暂停评估吗？之后可以随时恢复。')) {
                  onSubmit?.('pause');
                }
              }}
            >
              暂停评估
            </button>}
            <button type="button" className={BTN_PRIMARY} onClick={handleConfirm}>
              确认
            </button>
          </div>
        )}
      </div>
    </section>
  );
}
