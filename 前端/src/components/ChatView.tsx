import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { KeyboardEvent } from 'react';
import MessageBubble from './MessageBubble';
import LayerIndicator from './LayerIndicator';
import type { ChatMessage } from '../lib/types';

export interface ChatViewProps {
  messages: ChatMessage[];
  phase: string;
  percent?: number;
  onSend?: (text: string) => Promise<boolean>;
  sendDisabled?: boolean;
  status?: string;
  error?: string;
  /** 量表/确认卡等结构化环节禁用自由输入（避免输入被静默吞掉） */
  inputDisabled?: boolean;
}

const MAX_INPUT_HEIGHT = 120;
const EMERGENCY_NOTICE = '⚑ 如有紧急需要，拨打 400-161-9995';

export default function ChatView({
  messages,
  phase,
  percent,
  onSend,
  sendDisabled = false,
  status,
  error,
  inputDisabled = false,
}: ChatViewProps) {
  const [draft, setDraft] = useState('');
  const messageListRef = useRef<HTMLElement>(null);
  const followLatest = useRef(true);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  useLayoutEffect(() => {
    const list = messageListRef.current;
    if (list && followLatest.current) list.scrollTop = list.scrollHeight;
  }, [messages]);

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
    if (!text || sendDisabled || !onSend) return;
    setDraft('');
    inputRef.current?.focus({ preventScroll: true });
    if (!(await onSend(text))) setDraft(draft);
  }, [draft, onSend, sendDisabled]);

  const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key !== 'Enter' || event.shiftKey) return;
    // 中文输入法组合期间的回车不发送
    if (event.nativeEvent.isComposing) return;
    event.preventDefault();
    submit();
  };

  return (
    <div className="flex min-h-0 w-full flex-1 flex-col bg-paper">
      {/* 1. 顶栏 */}
      <header className="flex shrink-0 items-center justify-between gap-3 border-b border-[var(--color-line)] bg-white px-4 py-3">
        <h1 className="shrink-0 text-[15px] font-semibold leading-5 text-[var(--color-navy)]">
          心理评估
        </h1>
        {percent === undefined ? (
          <span className="text-sm text-[var(--color-ink)]">{phase}</span>
        ) : (
          <div className="w-2/5 min-w-[120px] max-w-[220px]">
            <LayerIndicator phase={phase} percent={percent} />
          </div>
        )}
      </header>

      {/* 2. 消息滚动区 */}
      <main
        ref={messageListRef}
        onScroll={({ currentTarget: list }) => {
          followLatest.current = list.scrollHeight - list.clientHeight - list.scrollTop <= 24;
        }}
        className="min-h-0 flex-1 overflow-y-auto overscroll-contain bg-paper px-4 py-4"
      >
        <div className="flex flex-col gap-3">
          {messages.map((message) => (
            <MessageBubble key={message.id} message={message} />
          ))}
        </div>
      </main>

      {/* 3. 输入区 + 底部常驻提示 */}
      <div className="shrink-0 border-t border-[var(--color-line)] bg-white px-3 pb-[calc(env(safe-area-inset-bottom)+8px)] pt-1.5">
        {status && <p role="status" className="py-1 text-sm text-ink-sub">{status}</p>}
        {error && <p role="alert" className="py-1 text-sm text-crisis">{error}</p>}
        {inputDisabled ? (
          <p className="py-2 text-center text-[12px] leading-4 text-[#9CA3AF]">
            本环节请通过上方选项作答
          </p>
        ) : (
          <div className="flex items-end gap-2">
            <textarea
              ref={inputRef}
              value={draft}
              rows={1}
              readOnly={sendDisabled}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={handleKeyDown}
              placeholder="你的回复…"
              aria-label="输入你的回复"
              className="min-h-[40px] max-h-[120px] w-full resize-none border-0 border-b border-[var(--color-line)] bg-transparent px-1 py-2 text-[14px] leading-6 text-[#111827] outline-none ring-0 placeholder:text-[#6B7280] focus:border-[var(--color-focus)] focus:outline-none focus:ring-0"
            />
            <button
              type="button"
              onClick={submit}
              disabled={!canSend || sendDisabled}
              aria-label="发送"
              className="mb-[2px] shrink-0 rounded-btn bg-[var(--color-navy)] px-3.5 py-2 text-sm font-medium text-white transition-opacity duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus)] disabled:cursor-not-allowed disabled:opacity-40"
            >
              发送 ↵
            </button>
          </div>
        )}
        <p className="mt-1 text-center text-[12px] leading-4 text-[#6B7280]">
          ⚑ 如有紧急需要，拨打{' '}
          <a href="tel:4001619995" className="text-[var(--color-navy)] underline underline-offset-2">
            400-161-9995
          </a>
        </p>
      </div>
    </div>
  );
}
