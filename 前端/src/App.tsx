import { useCallback, useEffect, useRef, useState } from 'react';
import ChatView from './components/ChatView';
import ReferralView from './components/ReferralView';
import ProShell from './components/pro/ProShell';
import ReviewConsole from './components/pro/ReviewConsole';
import LiveReviewProfile from './components/pro/LiveReviewProfile';
import { review } from './mock/scenario';
import { createSession, endSession, restoreSession, resumeSession, saveReferral, sendMessage, SessionExpired } from './lib/chatApi';
import type { ChatReply, PatientStage, SafetyStage } from './lib/chatApi';
import type { ChatMessage, ConfirmationDecision } from './lib/types';

type SceneKey = 'flow' | 'profile' | 'referral' | 'pro';

const SCENES: ReadonlyArray<{ key: SceneKey; label: string }> = [
  { key: 'flow', label: '访谈评估' },
  { key: 'profile', label: '实时画像' },
  { key: 'referral', label: '安全转介' },
];

const HASH_SCENES: ReadonlySet<string> = new Set<string>([...SCENES.map(({ key }) => key), 'pro']);
const SESSION_KEY = 'five-layer-patient-session';
const WELCOME = {
  title: '你好，我是小安',
  desc: 'AI 循证心理支持 · 可从最近的一件小事说起',
  chips: ['我最近总是睡不好', '工作压力让我喘不过气', '我只是想找个人聊聊'],
};

const sceneFromHash = (): SceneKey => {
  const key = window.location.hash.replace(/^#/, '');
  return HASH_SCENES.has(key) ? (key as SceneKey) : 'flow';
};

let messageSequence = 0;
function textMessage(role: ChatMessage['role'], text: string): ChatMessage {
  return { id: String(++messageSequence), role, kind: 'text', text, ts: Date.now() };
}

function rememberSession(id?: string) {
  try {
    if (id) window.sessionStorage.setItem(SESSION_KEY, id);
    else window.sessionStorage.removeItem(SESSION_KEY);
  } catch {
    // 浏览器禁用本地存储时，会话仍可在当前页面使用。
  }
}

function rememberedSession() {
  try {
    return window.sessionStorage.getItem(SESSION_KEY);
  } catch {
    return null;
  }
}

const CONFIRMATION_MESSAGES: Record<ConfirmationDecision, string> = {
  continue: '信息准确并继续',
  revise: '需要修改',
  pause: '暂停',
};

export default function App(): JSX.Element {
  const [selectedScene, setScene] = useState<SceneKey>(sceneFromHash);
  const [flowMessages, setFlowMessages] = useState<ChatMessage[]>([]);
  const [sessionId, setSessionId] = useState<string>();
  const [phase, setPhase] = useState('连接会话');
  const [stage, setStage] = useState<PatientStage>();
  const [inputDisabled, setInputDisabled] = useState(false);
  const [paused, setPaused] = useState(false);
  const [endRequested, setEndRequested] = useState(false);
  const [safety, setSafety] = useState<{ stage: SafetyStage; reply: string; saved: boolean }>();
  const [viewingConversation, setViewingConversation] = useState(false);
  const [activeConfirmationId, setActiveConfirmationId] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [restored, setRestored] = useState(false);
  const [reviewReceipt, setReviewReceipt] = useState('');
  const requestPending = useRef(false);
  const lastStage = useRef<PatientStage>();
  const sceneRef = useRef<HTMLDivElement | null>(null);
  const scene = safety ? 'flow' : selectedScene;
  const hasLiveReview = !!sessionId && stage === 'review';
  const referralRequired = safety && safety.stage !== 'assessment';
  const canPauseInterview = stage === 'interview' && !safety && !inputDisabled && !endRequested;

  const showReply = useCallback((result: ChatReply, history?: ChatMessage[]) => {
    const messages: ChatMessage[] = [];
    if (result.reply && (!history?.length || history[history.length - 1].text !== result.reply)) {
      messages.push(textMessage('system', result.reply));
    }
    if (result.confirmation && !result.safety) {
      const card: ChatMessage = {
        ...textMessage('system', ''),
        kind: 'confirm',
        payload: result.confirmation,
      };
      messages.push(card);
      setActiveConfirmationId(card.id);
    } else if (history !== undefined || result.stage !== 'profile_confirmation' || result.safety) {
      setActiveConfirmationId(undefined);
    }
    setFlowMessages((prev) => [...(history ?? prev), ...messages]);
    setPhase(result.phase);
    setStage(result.stage);
    if (result.stage === 'review' && lastStage.current !== 'review' && !result.safety && sceneFromHash() !== 'pro') {
      setScene('profile');
      window.history.replaceState(null, '', '#profile');
    }
    lastStage.current = result.stage;
    setInputDisabled(result.input_disabled);
    setPaused(result.paused);
    setSafety(result.safety ? {
      stage: result.safety, reply: result.reply, saved: result.referral_saved === true,
    } : undefined);
    setViewingConversation(false);
  }, []);

  const startSession = useCallback(async (tryRestore = false) => {
    if (requestPending.current) return;
    requestPending.current = true;
    setBusy(true);
    setError('');
    setRestored(false);
    try {
      const savedId = tryRestore ? rememberedSession() : null;
      if (savedId) {
        try {
          const { status, messages } = await restoreSession(savedId);
          setSessionId(status.session_id);
          showReply(status, messages.map(({ role, text }) => textMessage(role === 'patient' ? 'user' : 'system', text)));
          setRestored(true);
          return;
        } catch (error) {
          if (!(error instanceof SessionExpired)) throw error;
          rememberSession();
        }
      }
      const result = await createSession();
      setSessionId(result.session_id);
      rememberSession(result.session_id);
      showReply(result, []);
    } catch {
      setPhase('连接失败');
      setError('暂时无法连接会话，请稍后重试。');
    } finally {
      requestPending.current = false;
      setBusy(false);
    }
  }, [showReply]);

  useEffect(() => {
    if (!sessionId && !error && (scene === 'flow' || ((scene === 'profile' || scene === 'pro') && rememberedSession()))) {
      void startSession(true);
    }
  }, [scene, sessionId, error, startSession]);

  const switchScene = useCallback((key: SceneKey) => {
    setScene(key);
    // 不产生历史记录，避免返回键在场景间回退
    window.history.replaceState(null, '', `#${key}`);
  }, []);

  const submitTurn = useCallback(async (
    request: (id: string) => Promise<ChatReply>,
    { text, failureMessage = '未能收到回复，请检查后端后重试。' }: {
      text?: string;
      failureMessage?: string;
    } = {},
  ) => {
    if (!sessionId || requestPending.current) return false;
    requestPending.current = true;
    setBusy(true);
    setError('');
    setRestored(false);
    const message = text === undefined ? undefined : textMessage('user', text);
    if (message) setFlowMessages((prev) => [...prev, message]);
    try {
      const result = await request(sessionId);
      if (result.message_accepted === false && message) {
        setFlowMessages((prev) => prev.filter(({ id }) => id !== message.id));
      }
      showReply(result);
      return result.message_accepted !== false;
    } catch (error) {
      if (message) setFlowMessages((prev) => prev.filter(({ id }) => id !== message.id));
      if (error instanceof SessionExpired) {
        rememberSession();
        setSessionId(undefined);
        setPaused(false);
        setEndRequested(false);
        setSafety(undefined);
        setActiveConfirmationId(undefined);
        setPhase('会话已过期');
        setStage(undefined);
        setError('会话已过期，请重新开始。');
      } else {
        setError(failureMessage);
      }
      return false;
    } finally {
      requestPending.current = false;
      setBusy(false);
    }
  }, [sessionId, showReply]);

  const handleSend = useCallback((text: string) => {
    if (inputDisabled || endRequested) return Promise.resolve(false);
    return submitTurn((id) => sendMessage(id, text), { text });
  }, [endRequested, inputDisabled, submitTurn]);

  const endCycle = async () => {
    setEndRequested(true);
    const saved = await submitTurn(endSession, { failureMessage: '未能保存本期总结，请重试保存。' });
    if (saved) setEndRequested(false);
  };

  const retryReferralSave = async () => {
    if (!sessionId || requestPending.current) return;
    requestPending.current = true;
    setBusy(true);
    setError('');
    try {
      const result = await saveReferral(sessionId);
      setSafety((previous) => previous ? { ...previous, saved: result.saved } : previous);
    } catch {
      setError('对话记录暂未保存，请重试。');
    } finally {
      requestPending.current = false;
      setBusy(false);
    }
  };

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
    <div className="app-viewport flex min-h-0 flex-col overflow-hidden bg-[linear-gradient(180deg,#FAFBFD_0%,#F1F4F9_100%)]">
      <header className="shrink-0 border-b border-[rgba(26,58,92,0.08)] bg-white/80 backdrop-blur-md">
        <div className="mx-auto flex max-w-2xl flex-wrap items-center gap-x-3 gap-y-2 px-4 py-3">
          <div className="mr-auto flex items-center gap-2">
            <span aria-hidden="true" className="flex h-6 w-6 items-center justify-center rounded-[8px] bg-[#1A3A5C]">
              <svg viewBox="0 0 24 24" className="h-3.5 w-3.5" fill="none">
                <path d="M12 6v12M6 12h12" stroke="#fff" strokeWidth="2.6" strokeLinecap="round" />
              </svg>
            </span>
            <span className="text-sm font-semibold tracking-wide text-ink">五层循证诊疗</span>
          </div>
          {!safety && <nav className="flex flex-wrap items-center gap-2" aria-label="演示场景切换">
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
          </nav>}
        </div>
      </header>

      {scene === 'pro' && hasLiveReview ? (
        <LiveReviewProfile
          key={`review-${sessionId}`}
          sessionId={sessionId}
          waiting
          onReturn={() => switchScene('flow')}
          onApproved={(result) => {
            showReply(result);
            switchScene('flow');
          }}
        />
      ) : scene === 'pro' ? (
        <div ref={sceneRef} key={scene} className="relative min-h-0 w-full flex-1">
          <ProShell title="ICD-10 诊断复核" subtitle="示例数据" activeKey="review">
            <ReviewConsole
              payload={review}
              onApprove={() => setReviewReceipt('已演示批准操作')}
              onReject={() => setReviewReceipt('已演示驳回操作')}
              onSubmit={() => setReviewReceipt('已演示提交操作')}
              onSaveDraft={() => setReviewReceipt('已演示草稿保存')}
            />
          </ProShell>
          {reviewReceipt && (
            <p role="status" className="pointer-events-none absolute bottom-6 right-6 rounded-[10px] bg-[#162130] px-4 py-2.5 text-[13px] font-medium text-white shadow-[0_8px_28px_rgba(16,24,40,0.28)]">
              {reviewReceipt}
            </p>
          )}
        </div>
      ) : scene === 'profile' ? (
        <LiveReviewProfile
          key={sessionId ?? 'no-session'}
          sessionId={sessionId}
          waiting={stage === 'review'}
          onReturn={() => switchScene('flow')}
        />
      ) : (
        <div
          ref={sceneRef}
          key={scene}
          className="mx-auto flex min-h-0 w-full max-w-2xl flex-1 flex-col px-4 py-4"
        >
          {referralRequired && !viewingConversation ? (
            <ReferralView
              live={{
                urgent: safety.stage === 'urgent_referral',
                guidance: safety.reply,
                saved: safety.saved,
                busy,
                error,
                onRetrySave: () => void retryReferralSave(),
              }}
              onReturn={() => setViewingConversation(true)}
            />
          ) : scene === 'flow' ? (
            <>
              <ChatView
                messages={flowMessages}
                phase={phase}
                welcome={!safety && !inputDisabled && !flowMessages.some(({ role }) => role === 'user') ? WELCOME : undefined}
                crisis={Boolean(referralRequired)}
                safetyAssessment={safety?.stage === 'assessment'}
                inputDisabled={inputDisabled || Boolean(referralRequired)}
                inputDisabledMessage={referralRequired ? '当前会话正在安全转介。' : phase}
                onSend={handleSend}
                activeConfirmationId={activeConfirmationId}
                onPatientDecision={(decision) => void handleSend(CONFIRMATION_MESSAGES[decision])}
                sendDisabled={!sessionId || busy || inputDisabled || endRequested}
                status={busy ? (sessionId ? '正在处理消息…' : '正在连接会话…') : restored ? '已恢复上次会话' : undefined}
                error={error}
              />
              {referralRequired && (
                <button
                  type="button"
                  onClick={() => setViewingConversation(false)}
                  className="mt-3 shrink-0 self-end rounded-btn border border-line bg-white px-3 py-2 text-sm text-navy"
                >
                  返回安全转介
                </button>
              )}
              {((!sessionId && error) || inputDisabled) && !endRequested && !referralRequired ? (
                <button
                  type="button"
                  onClick={() => {
                    if (paused || stage === 'diagnosis_retry') {
                      void submitTurn(resumeSession, { failureMessage: '暂时无法恢复进度，请重试。' });
                    } else {
                      void startSession(!sessionId);
                    }
                  }}
                  disabled={busy}
                  className="mt-3 shrink-0 rounded-btn border border-line bg-white px-3 py-2 text-sm text-navy"
                >
                  {stage === 'diagnosis_retry' ? '重试诊断核对' : paused ? '继续评估' : stage === 'ended' ? '开始下一期' : inputDisabled && sessionId ? '开始新会话' : '重新连接'}
                </button>
              ) : null}
              {sessionId && !safety && (!inputDisabled || paused || endRequested) && (
                <div className="mt-2 flex shrink-0 flex-wrap justify-end gap-2">
                  {canPauseInterview && (
                    <button
                      type="button"
                      onClick={() => void handleSend('我想暂停访谈。')}
                      disabled={busy}
                      className="min-h-11 rounded-btn border border-line bg-white px-3 text-sm text-navy disabled:opacity-50"
                    >
                      暂停访谈
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => void endCycle()}
                    disabled={busy}
                    className="min-h-11 rounded-btn border border-line bg-white px-3 text-sm text-navy disabled:opacity-50"
                  >
                    {endRequested ? '重试保存' : '结束本期'}
                  </button>
                </div>
              )}
            </>
          ) : null}

          {scene === 'referral' && (
            <ReferralView onReturn={() => switchScene('flow')} />
          )}

        </div>
      )}

      {/* 专业端入口：低对比度小字链接，不作为导航按钮组的一部分；pro 场景下显示为返回链接 */}
      {!safety && <footer className="mx-auto w-full max-w-2xl shrink-0 px-4 pb-6 text-right">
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
            {hasLiveReview ? '专业复核入口' : '演示：专业端入口'}
          </a>
        )}
      </footer>}
    </div>
  );
}
