import { useCallback, useEffect, useRef, useState } from 'react';
import ChatView from './components/ChatView';
import MessageBubble from './components/MessageBubble';
import ProShell from './components/pro/ProShell';
import ReviewConsole from './components/pro/ReviewConsole';
import { scenario, referral, review } from './mock/scenario';
import { createSession, sendMessage, SessionExpired } from './lib/chatApi';
import type { ChatMessage } from './lib/types';

type SceneKey = 'flow' | 'scale' | 'profile' | 'referral' | 'pro';

const SCENES: ReadonlyArray<{ key: SceneKey; label: string }> = [
  { key: 'flow', label: '正常评估流' },
  { key: 'scale', label: '量表答题' },
  { key: 'profile', label: '画像确认卡' },
  { key: 'referral', label: '安全转介' },
];

const HASH_SCENES: ReadonlySet<string> = new Set<string>(['flow', 'scale', 'profile', 'referral', 'pro']);

const sceneFromHash = (): SceneKey => {
  const key = window.location.hash.replace(/^#/, '');
  return HASH_SCENES.has(key) ? (key as SceneKey) : 'flow';
};

const REFERRAL_MESSAGE: ChatMessage = {
  id: 'r1',
  role: 'system',
  kind: 'referral',
  text: '',
  payload: referral,
  ts: 1,
};

/** 按索引取 mock 消息，越界时安全降级为空数组。 */
const pickMessages = (...indexes: number[]): ChatMessage[] =>
  indexes
    .map((index) => scenario[index])
    .filter((message): message is ChatMessage => message !== undefined);

function textMessage(role: ChatMessage['role'], text: string): ChatMessage {
  return { id: crypto.randomUUID(), role, kind: 'text', text, ts: Date.now() };
}

export default function App(): JSX.Element {
  const [scene, setScene] = useState<SceneKey>(sceneFromHash);
  const [flowMessages, setFlowMessages] = useState<ChatMessage[]>([]);
  const [sessionId, setSessionId] = useState<string>();
  const [phase, setPhase] = useState('连接会话');
  const [inputDisabled, setInputDisabled] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const requestPending = useRef(false);
  const sceneRef = useRef<HTMLDivElement | null>(null);

  const startSession = useCallback(async () => {
    if (requestPending.current) return;
    requestPending.current = true;
    setBusy(true);
    setError('');
    try {
      const result = await createSession();
      setSessionId(result.session_id);
      setFlowMessages([textMessage('system', result.reply)]);
      setPhase(result.phase);
      setInputDisabled(result.input_disabled);
    } catch {
      setPhase('连接失败');
      setError('无法创建会话，请确认后端已启动后重试。');
    } finally {
      requestPending.current = false;
      setBusy(false);
    }
  }, []);

  useEffect(() => {
    if (scene === 'flow' && !sessionId && !error) void startSession();
  }, [scene, sessionId, error, startSession]);

  const switchScene = useCallback((key: SceneKey) => {
    setScene(key);
    // 不产生历史记录，避免返回键在场景间回退
    window.history.replaceState(null, '', `#${key}`);
  }, []);

  const handleSend = useCallback(async (text: string) => {
    if (!sessionId || inputDisabled || requestPending.current) return false;
    requestPending.current = true;
    setBusy(true);
    setError('');
    const message = textMessage('user', text);
    setFlowMessages((prev) => [...prev, message]);
    try {
      const result = await sendMessage(sessionId, text);
      setFlowMessages((prev) => [...prev, textMessage('system', result.reply)]);
      setPhase(result.phase);
      setInputDisabled(result.input_disabled);
      return true;
    } catch (error) {
      setFlowMessages((prev) => prev.filter(({ id }) => id !== message.id));
      if (error instanceof SessionExpired) {
        setSessionId(undefined);
        setPhase('会话已过期');
        setError('会话已过期，请重新开始。');
      } else {
        setError('未能收到回复，请检查后端后重试。');
      }
      return false;
    } finally {
      requestPending.current = false;
      setBusy(false);
    }
  }, [inputDisabled, sessionId]);

  useEffect(() => {
    const onHash = () => setScene(sceneFromHash());
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  useEffect(() => {
    const node = sceneRef.current;
    if (node !== null) node.scrollTop = 0;
    window.scrollTo({ top: 0, behavior: 'auto' });
  }, [scene]);

  return (
    <div className={`flex flex-col bg-[#F4F6F9] ${scene === 'flow' ? 'h-dvh' : 'min-h-screen'}`}>
      <header className="shrink-0 border-b border-[var(--color-line)] bg-white">
        <div className="mx-auto flex max-w-2xl flex-wrap items-center gap-x-3 gap-y-2 px-4 py-3">
          <div className="mr-auto text-sm font-semibold tracking-wide text-[var(--color-ink)]">
            五层循证诊疗
          </div>          <nav className="flex flex-wrap items-center gap-2" aria-label="演示场景切换">
            {SCENES.map((item) => {
              const active = item.key === scene;
              return (
                <button
                  key={item.key}
                  type="button"
                  aria-pressed={active}
                  onClick={() => switchScene(item.key)}
                  className={[
                    'border-b-2 px-2 py-1 text-xs leading-5 transition-colors duration-100',
                    'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-focus)]',
                    active
                      ? 'border-[var(--color-navy)] font-semibold text-[var(--color-navy)]'
                      : 'border-transparent text-[#6B7280] hover:text-[var(--color-ink)]',
                  ].join(' ')}
                >
                  {item.label}
                </button>
              );
            })}
          </nav>
        </div>
      </header>

      {scene === 'pro' ? (
        <div ref={sceneRef} key={scene} className="w-full flex-1 bg-[#F4F6F9]">
          <ProShell title="ICD-10 诊断复核" subtitle="五层循证诊疗 · 专业端" activeKey="review">
            <ReviewConsole payload={review} />
          </ProShell>
        </div>
      ) : (
        <div
          ref={sceneRef}
          key={scene}
          className={`mx-auto w-full max-w-2xl flex-1 px-4 py-6 ${scene === 'flow' ? 'flex min-h-0 flex-col' : ''}`}
        >
          {scene === 'flow' ? (
            <>
              <ChatView
                messages={flowMessages}
                phase={phase}
                onSend={handleSend}
                sendDisabled={!sessionId || busy || inputDisabled}
                status={busy ? (sessionId ? '正在处理消息…' : '正在创建会话…') : undefined}
                error={error}
              />
              {(!sessionId && error) || inputDisabled ? (
                <button
                  type="button"
                  onClick={() => void startSession()}
                  disabled={busy}
                  className="mt-3 shrink-0 rounded-btn border border-line bg-white px-3 py-2 text-sm text-navy"
                >
                  {inputDisabled ? '开始新会话' : '重新连接'}
                </button>
              ) : null}
            </>
          ) : null}

          {scene === 'scale' ? (
            <ChatView
              messages={pickMessages(4)}
              phase="安全评估阶段"
              percent={60}
              inputDisabled
            />
          ) : null}

          {scene === 'profile' ? (
            <ChatView
              messages={pickMessages(6)}
              phase="画像确认"
              percent={80}
              inputDisabled
            />
          ) : null}

          {scene === 'referral' ? (
            <div className="rounded-[var(--radius-card)] border border-[var(--color-line)] bg-white p-3 sm:p-4">
              <ul className="flex flex-col gap-3">
                <li>
                  <MessageBubble message={REFERRAL_MESSAGE} />
                </li>
              </ul>
            </div>
          ) : null}
        </div>
      )}

      {/* 专业端入口：低对比度小字链接，不作为导航按钮组的一部分；pro 场景下显示为返回链接 */}
      <footer className="mx-auto w-full max-w-2xl shrink-0 px-4 pb-6 text-right">
        {scene === 'pro' ? (
          <a
            href="#flow"
            className="rounded-[var(--radius-btn)] text-[12px] leading-4 text-[#6B7280] no-underline transition-colors duration-100 hover:text-[var(--color-ink)] hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-focus)]"
          >
            ← 返回患者端
          </a>
        ) : (
          <a
            href="#pro"
            className="rounded-[var(--radius-btn)] text-[12px] leading-4 text-[#6B7280] no-underline transition-colors duration-100 hover:text-[var(--color-ink)] hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-focus)]"
          >
            演示：专业端入口
          </a>
        )}
      </footer>
    </div>
  );
}
