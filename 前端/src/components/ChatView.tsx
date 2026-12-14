import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { KeyboardEvent } from 'react';
import MessageBubble from './MessageBubble';
import ChatAvatar from './ChatAvatar';
import type { ChatMessage, ConfirmationDecision } from '../lib/types';

export interface WelcomeCard {
  title: string;
  desc: string;
  chips: string[];
}

export interface ChatViewProps {
  messages: ChatMessage[];
  phase: string;
  onSend?: (text: string) => Promise<boolean>;
  sendDisabled?: boolean;
  status?: string;
  error?: string;
  /** 需要暂停自由输入时，由会话状态控制。 */
  inputDisabled?: boolean;
  inputDisabledMessage?: string;
  activeConfirmationId?: string;
  onPatientDecision?: (decision: ConfirmationDecision) => void;
  /** 开场欢迎卡（仅正常评估流使用） */
  welcome?: WelcomeCard;
  /** 读回转介会话时显示，不开放普通评估。 */
  crisis?: boolean;
  safetyAssessment?: boolean;
}

const MAX_INPUT_HEIGHT = 120;

export default function ChatView({
  messages,
  phase,
  onSend,
  sendDisabled = false,
  status,
  error,
  inputDisabled = false,
  inputDisabledMessage = '本环节请通过上方选项作答',
  activeConfirmationId,
  onPatientDecision,
  welcome,
  crisis = false,
  safetyAssessment = false,
}: ChatViewProps) {
  const [draft, setDraft] = useState('');
  const listRef = useRef<HTMLElement>(null);
  const followLatest = useRef(true);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const crisisRef = useRef<HTMLDivElement>(null);

  // 消息更新后：仅在用户已贴底时自动滚动（避免打断向上翻阅）
  useLayoutEffect(() => {
    const list = listRef.current;
    if (list && followLatest.current) list.scrollTop = list.scrollHeight;
  }, [messages]);

  // 危机切换：聚焦求助标题（键盘/读屏用户知道"下一步在哪"）
  useEffect(() => {
    if (crisis) crisisRef.current?.focus();
  }, [crisis]);

  // 输入内容变化后自动增高（超过上限后内部滚动）
  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, MAX_INPUT_HEIGHT)}px`;
    el.style.overflowY = el.scrollHeight > MAX_INPUT_HEIGHT ? 'auto' : 'hidden';
  }, [draft]);

  const canSend = draft.trim().length > 0;

  const submit = useCallback(async () => {
    const text = draft.trim();
    if (!text || !onSend || sendDisabled || inputDisabled) return;
    setDraft('');
    inputRef.current?.focus({ preventScroll: true });
    if (!(await onSend(text))) setDraft(draft);
  }, [draft, onSend, sendDisabled, inputDisabled]);

  const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === 'Escape' && draft.length > 0) {
      event.preventDefault();
      setDraft('');
      inputRef.current?.focus();
      return;
    }
    if (event.key !== 'Enter' || event.shiftKey) return;
    // 中文输入法组合期间的回车不发送
    if (event.nativeEvent.isComposing) return;
    event.preventDefault();
    submit();
  };

  return (
    <div className="flex h-full min-h-0 w-full flex-col bg-[linear-gradient(180deg,#F7F9FD_0%,#EDF2F9_100%)]">
      {/* 1. 顶栏：毛玻璃 */}
      <header className="flex shrink-0 items-center justify-between gap-3 border-b border-[rgba(26,58,92,0.08)] bg-white/80 px-4 py-3 backdrop-blur-md">
        <div className="min-w-0">
          <h1 className="truncate text-[15px] font-semibold leading-5 text-[var(--color-navy)]">
            心理评估
          </h1>
          <p className="truncate text-[11px] leading-4 text-[#6B7280]">
            AI 循证心理支持
          </p>
        </div>
        <p role="status" className={`w-2/5 min-w-[110px] max-w-[220px] shrink-0 text-right text-xs font-medium ${crisis ? 'text-crisis' : 'text-navy'}`}>
          {phase}
        </p>
      </header>

      {/* 危机态全局告警条（L1 安全筛查接管） */}
      {crisis ? (
        <div
          ref={crisisRef}
          tabIndex={-1}
          role="alert"
          className="shrink-0 border-b border-[#F0C4BE] bg-[#FDF0EE] px-4 py-2.5"
        >
          <p className="flex items-center gap-1.5 text-[13px] font-semibold leading-5 text-[#9F2D20]">
            <span aria-hidden="true">⚠</span> 安全转介进行中 · 普通评估已暂停
          </p>
        </div>
      ) : null}

      {/* 2. 消息滚动区：role="log" 让读屏播报新增回复 */}
      <main
        ref={listRef}
        onScroll={({ currentTarget }) => {
          followLatest.current = currentTarget.scrollHeight - currentTarget.scrollTop - currentTarget.clientHeight < 80;
        }}
        role="log"
        aria-live="polite"
        aria-relevant="additions"
        className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 py-5"
      >
        <div className="flex flex-col gap-4">
          {welcome ? (
            <section
              aria-label="开场引导"
              className="relative overflow-hidden rounded-[18px] border border-[rgba(26,58,92,0.08)] bg-[linear-gradient(135deg,#E9F1FC_0%,#F2EDFB_100%)] p-4 shadow-[0_6px_24px_rgba(16,24,40,0.06)]"
            >
              <div className="flex items-center gap-2">
                <ChatAvatar role="doctor" welcome />
                <div>
                  <p className="text-[15px] font-semibold leading-5 text-[#1A3A5C]">{welcome.title}</p>
                  <p className="mt-0.5 text-[12px] leading-4 text-[#5B6B80]">{welcome.desc}</p>
                </div>
              </div>
              <div className="mt-3 flex flex-wrap gap-2" role="group" aria-label="快捷问题">
                {welcome.chips.map((chip) => (
                  <button
                    key={chip}
                    type="button"
                    onClick={() => {
                      setDraft(chip);
                      inputRef.current?.focus({ preventScroll: true });
                    }}
                    disabled={inputDisabled || sendDisabled}
                    className="rounded-full border border-white/80 bg-white/85 px-3 py-1.5 text-[12px] leading-4 text-[#1A3A5C] shadow-[0_1px_4px_rgba(16,24,40,0.06)] transition-all duration-150 hover:-translate-y-px hover:bg-white hover:shadow-[0_4px_12px_rgba(26,58,92,0.12)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-focus)]"
                  >
                    {chip}
                  </button>
                ))}
              </div>
              <p className="mt-3 text-[11px] leading-4 text-[#7A8AA0]">
                选择快捷问题，或直接输入你的疑问
              </p>
            </section>
          ) : null}
          {messages.map((message) => (
            <MessageBubble
              key={message.id}
              message={message}
              status={crisis ? 'crisis' : 'normal'}
              onPatientDecision={message.id === activeConfirmationId ? onPatientDecision : undefined}
              busy={sendDisabled}
            />
          ))}
        </div>
      </main>

      {/* 3. 输入区 + 底部常驻提示 */}
      <div className="shrink-0 px-3 pb-[calc(env(safe-area-inset-bottom)+10px)] pt-1.5">
        {status && <p role="status" className="mb-1 text-xs text-ink-sub">{status}</p>}
        {error && <p role="alert" className="mb-1 text-xs text-crisis">{error}</p>}
        {inputDisabled ? (
          <p className="rounded-[14px] border border-[#DDE3EC] bg-white/90 py-2.5 text-center text-[12px] leading-4 text-[#6B7280]">
            {inputDisabledMessage}
          </p>
        ) : (
          <div className="flex items-end gap-2 rounded-[16px] border border-[rgba(26,58,92,0.10)] bg-white p-2 shadow-[0_6px_24px_rgba(16,24,40,0.08)]">
            <textarea
              ref={inputRef}
              value={draft}
              rows={1}
              readOnly={sendDisabled}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={handleKeyDown}
              placeholder="说说你的想法…"
              aria-label="输入你的回复"
              className="min-h-[36px] max-h-[120px] w-full resize-none border-0 bg-transparent px-2 py-1.5 text-[14px] leading-6 text-[#111827] outline-none ring-0 placeholder:text-[#9AA3B2] focus:outline-none focus:ring-0"
            />
            <button
              type="button"
              onClick={submit}
              disabled={!canSend || sendDisabled || !onSend}
              aria-label="发送"
              className="mb-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-[#1A3A5C] text-white shadow-[0_2px_8px_rgba(26,58,92,0.30)] transition-all duration-150 hover:brightness-110 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-focus)] disabled:cursor-not-allowed disabled:opacity-35 disabled:shadow-none"
            >
              <svg viewBox="0 0 24 24" className="h-4 w-4" fill="none" aria-hidden="true">
                <path
                  d="M12 19V6M6 12l6-6 6 6"
                  stroke="currentColor"
                  strokeWidth="2.2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            </button>
          </div>
        )}
        {!crisis && !safetyAssessment && <p className="mt-1.5 text-center text-[12px] leading-4 text-[#6B7280]">
          ⚑ 如有紧急需要，拨打{' '}
          <a href="tel:4001619995" className="text-[var(--color-navy)] underline underline-offset-2">
            400-161-9995
          </a>
        </p>}
      </div>
    </div>
  );
}
