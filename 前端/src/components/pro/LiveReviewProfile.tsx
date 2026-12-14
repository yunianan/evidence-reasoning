import { useCallback, useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { ApiError, fetchReviewProfile, SessionExpired, submitClinicalReview } from '../../lib/chatApi';
import type { ChatReply, ProfileEvidenceNode, ProfileField, ReviewProfile } from '../../lib/chatApi';

interface Props {
  sessionId?: string;
  waiting: boolean;
  onReturn: () => void;
  onApproved?: (result: ChatReply) => void;
}

const PANEL = 'rounded-[12px] border border-line bg-white p-4 sm:p-5';
const INPUT = 'w-full rounded-btn border border-line bg-white px-3 py-2 text-sm text-ink';
const BUTTON = 'min-h-11 rounded-btn bg-navy px-4 text-sm font-medium text-white disabled:opacity-45';
const FIELD_STATE = { present: '已报告', absent: '明确否认', unknown: '待核实', conflict: '有矛盾' };
const MISSING = { not_asked: '尚未询问', unclear: '信息不足', skipped: '已跳过', scope_unclear: '情境待核实', conflict: '陈述有矛盾' };
const FOLLOW_UP_STATUS: Record<string, string> = { pending: '待回答', answered: '已回答', unresolved: '待核实', conflict: '有矛盾' };
const CRITERION_STATUS: Record<string, string> = { yes: '符合', no: '不符合', unknown: '待核实' };

function EvidenceFields({
  fields, labels, evidence,
}: {
  fields: ProfileField[];
  labels: Record<string, string>;
  evidence: ReadonlyMap<string, ProfileEvidenceNode>;
}) {
  return (
    <dl className="divide-y divide-line">
      {fields.map((field) => {
        const observations = field.observations.filter(({ evidence_id }) => evidence.has(evidence_id));
        const showStatus = field.state !== 'unknown' || observations.length > 0
          || (field.missing_reason && field.missing_reason !== 'not_asked');
        return (
          <div key={field.field} className="grid gap-1 py-3 sm:grid-cols-[minmax(0,2fr)_minmax(0,3fr)] sm:gap-4">
            <dt className="min-w-0 text-sm font-medium text-ink">
              <span className="block break-words">
                {labels[field.field] ?? field.field}
              </span>
              {labels[field.field] && <span className="block break-words font-mono text-xs font-normal text-ink-sub">{field.field}</span>}
            </dt>
            <dd className="min-w-0 text-sm leading-6">
              {field.state === 'unknown' && observations.length === 0 && (
                <span className="mr-2 text-ink-sub">待诊断</span>
              )}
              {showStatus && (
                <span className={field.state === 'conflict' ? 'text-crisis' : 'text-xs text-ink-sub'}>
                  {field.missing_reason ? MISSING[field.missing_reason] : FIELD_STATE[field.state]}
                </span>
              )}
              {observations.map(({ evidence_id, context, state, context_evidence_id }, index) => {
                const source = evidence.get(evidence_id);
                const contextSource = context_evidence_id ? evidence.get(context_evidence_id) : undefined;
                return source && (
                  <p key={`${evidence_id}-${index}`} className="mt-1 break-words text-ink">
                    <span className="text-ink-sub">第 {source.turn_index} 轮 · {FIELD_STATE[state]} · </span>
                    「{source.quote}」
                    {context && context !== source.quote && <span> · 情境「{contextSource?.quote ?? context}」</span>}
                  </p>
                );
              })}
            </dd>
          </div>
        );
      })}
    </dl>
  );
}

function errorText(error: unknown) {
  if (error instanceof SessionExpired) return '当前会话已过期，请返回访谈。';
  return error instanceof ApiError ? error.message : '暂时无法连接会话服务，请重试。';
}

export default function LiveReviewProfile({
  sessionId, waiting, onReturn, onApproved,
}: Props) {
  const [profile, setProfile] = useState<ReviewProfile>();
  const [error, setError] = useState('');
  const [loadError, setLoadError] = useState('');
  const [busy, setBusy] = useState(false);
  const [reviewer, setReviewer] = useState('');
  const [primary, setPrimary] = useState('');
  const [secondary, setSecondary] = useState<string[]>([]);
  const [severity, setSeverity] = useState('');
  const [rationale, setRationale] = useState('');
  const [reviewedVersion, setReviewedVersion] = useState('');
  const eligible = profile?.candidates.filter((item) => item.supported && (item.support ?? 0) >= 0.5) ?? [];
  const evidence = new Map(profile?.evidence_nodes.map((node) => [node.evidence_id, node]));
  const commonFields: ProfileField[] = profile?.scan_profile?.common_fields ?? profile?.common_field_order?.map((field) => ({
    field, state: 'unknown', missing_reason: 'not_asked', observations: [],
  })) ?? [];
  const versionChanged = Boolean(reviewedVersion && reviewedVersion !== profile?.updated_at);

  const loadProfile = useCallback(async (signal?: AbortSignal) => {
    if (!sessionId) return false;
    try {
      const updated = await fetchReviewProfile(sessionId, signal);
      if (signal?.aborted) return false;
      setProfile(updated);
      setLoadError('');
      return true;
    } catch (error) {
      if (signal?.aborted) return false;
      if (error instanceof ApiError && error.status === 409 && signal) return true;
      if (error instanceof SessionExpired) setProfile(undefined);
      setLoadError(errorText(error));
      return !(error instanceof SessionExpired);
    }
  }, [sessionId]);

  useEffect(() => {
    if (!sessionId) return;
    const controller = new AbortController();
    let timer: number | undefined;
    const refresh = async () => {
      if (document.visibilityState === 'visible' && !(await loadProfile(controller.signal))) return;
      if (!controller.signal.aborted) timer = window.setTimeout(refresh, 4000);
    };
    void refresh();
    return () => {
      controller.abort();
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [sessionId, loadProfile]);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!onApproved || !sessionId || !profile?.tree_session_id || !profile.can_submit || versionChanged || busy
      || !eligible.some(({ code }) => code === primary) || !severity || !reviewer.trim() || !rationale.trim()) return;
    setBusy(true);
    setError('');
    try {
      onApproved(await submitClinicalReview(sessionId, {
        tree_session_id: profile.tree_session_id,
        reviewer_id: reviewer.trim(),
        primary_code: primary,
        secondary_codes: secondary.filter((code) => code !== primary && eligible.some((item) => item.code === code)),
        severity_level: Number(severity),
        rationale: rationale.trim(),
      }, profile.updated_at));
    } catch (error) {
      setError(errorText(error));
      if (error instanceof ApiError && error.status === 409) await loadProfile();
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto max-w-5xl space-y-4 px-4 py-4">
        <header className={`flex flex-wrap items-center justify-between gap-3 ${PANEL}`}>
          <div>
            <h1 className="text-lg font-semibold text-navy">{onApproved ? '患者画像与专业复核' : '患者实时画像'}</h1>
            <p role="status" className="mt-1 text-sm text-ink-sub">
              {profile ? `${profile.phase} · 更新于 ${new Date(profile.updated_at).toLocaleTimeString('zh-CN')}`
                : waiting ? '当前会话等待专业人员核对' : '当前会话的实时画像'}
            </p>
          </div>
          <button type="button" className="min-h-11 rounded-btn border border-line px-3 text-sm text-navy" onClick={onReturn}>返回访谈</button>
        </header>
        {error && <p role="alert" className="rounded-btn border border-red-200 bg-red-50 px-4 py-2 text-sm text-crisis">{error}</p>}
        {loadError && <p role="alert" className="rounded-btn border border-red-200 bg-red-50 px-4 py-2 text-sm text-crisis">{loadError}</p>}
        {!sessionId ? <p className={PANEL}>开始访谈后，这里会显示该会话的画像。</p> : !profile ? (
          !loadError && <p className={PANEL}>正在读取会话画像…</p>
        ) : (
          <>
            <section className={PANEL}>
              <h2 className="text-base font-semibold text-navy">访谈画像</h2>
              <EvidenceFields fields={commonFields} labels={profile.field_labels} evidence={evidence} />
              {profile.scan_profile?.directions.map((direction) => (
                <details key={direction.branch} className="mt-3 rounded-btn border border-line px-3 py-2">
                  <summary className="cursor-pointer text-sm font-medium text-navy">
                    {profile.direction_labels[direction.branch] ?? direction.branch}
                  </summary>
                  {direction.evidence.map(({ evidence_id }, index) => {
                    const source = evidence.get(evidence_id);
                    return source && <p key={`${evidence_id}-${index}`} className="mt-2 break-words text-sm text-ink-sub">「{source.quote}」</p>;
                  })}
                  <EvidenceFields fields={direction.fields} labels={profile.field_labels} evidence={evidence} />
                </details>
              ))}
            </section>
            {profile.follow_up_tasks.length > 0 && (
              <section className={PANEL}>
                <h2 className="text-base font-semibold text-navy">补问记录</h2>
                <ul className="mt-2 space-y-2 text-sm">
                  {profile.follow_up_tasks.map(({ task_id, suggested_question, status, answer_evidence_refs }) => (
                    <li key={task_id}>
                      {suggested_question} <span className="text-ink-sub">· {FOLLOW_UP_STATUS[status]}</span>
                      {answer_evidence_refs.map((id) => {
                        const source = evidence.get(id);
                        return source && <p key={id} className="mt-1 break-words text-ink-sub">「{source.quote}」</p>;
                      })}
                    </li>
                  ))}
                </ul>
              </section>
            )}
            {(waiting || profile.candidates.length > 0) && (
              <section className={PANEL}>
                <h2 className="text-base font-semibold text-navy">ICD-10 候选与证据</h2>
                {profile.candidates.length === 0 && <p className="mt-2 text-sm text-ink-sub">当前没有可复核的诊断候选。</p>}
                {profile.candidates.map((candidate) => (
                  <details key={candidate.code} className="mt-3 rounded-btn border border-line bg-[#FBFCFE] px-3 py-2">
                    <summary className="cursor-pointer text-sm font-medium text-navy">
                      {candidate.code} {candidate.name} · {candidate.support === null
                        ? '判定分数未确定'
                        : `${candidate.supported ? '支持度' : '不支持度'} ${Math.round(candidate.support * 100)}%`}
                      {!candidate.supported && ' · 未形成可提交候选'}
                    </summary>
                    <ul className="mt-2 divide-y divide-line">
                      {candidate.criteria.map((item, index) => (
                        <li key={`${item.id}-${index}`} className="space-y-1 py-2 text-sm">
                          <p className="font-medium text-ink">{CRITERION_STATUS[item.answer] ?? item.answer} · {item.question || item.id}</p>
                          {item.clause && <p lang="en" className="text-ink-sub">{item.clause}</p>}
                          {item.document && <p className="text-xs text-ink-sub">{item.document}{item.page ? ` · PDF 第 ${item.page} 页` : ''}</p>}
                          {item.quotes.map((quote) => <p key={quote} className="break-words text-ink-sub">原话「{quote}」</p>)}
                        </li>
                      ))}
                    </ul>
                    {candidate.missing_nodes.length > 0 && (
                      <p className="mt-2 text-xs text-amber-900">缺少判定的条目 · {candidate.missing_nodes.join('、')}</p>
                    )}
                  </details>
                ))}
              </section>
            )}
            {profile.review && (
              <section className={PANEL}>
                <h2 className="font-semibold text-navy">已提交复核</h2>
                <p className="mt-2 text-sm text-ink">复核人 {profile.review.reviewer_id} · 主诊断 {profile.review.primary_code}</p>
                <p className="mt-1 whitespace-pre-wrap break-words text-sm text-ink-sub">{profile.review.rationale}</p>
              </section>
            )}
            {waiting && !profile.review && !profile.can_submit && (
              <p className={PANEL}>当前材料尚未满足治疗放行条件，可在上方查看访谈证据和待核实项目。</p>
            )}
            {onApproved && profile.can_submit && (
              <form className={`space-y-3 ${PANEL}`} onSubmit={submit}>
                <h2 className="text-base font-semibold text-navy">提交人工复核</h2>
                <div className="grid gap-3 sm:grid-cols-3">
                  <label className="space-y-1 text-sm"><span>复核人</span><input value={reviewer} onChange={(event) => setReviewer(event.target.value)} className={INPUT} required /></label>
                  <label className="space-y-1 text-sm"><span>主诊断</span>
                    <select value={primary} onChange={(event) => {
                      setPrimary(event.target.value);
                      setSecondary((codes) => codes.filter((code) => code !== event.target.value));
                    }} className={INPUT} required>
                      <option value="">请选择</option>
                      {eligible.map(({ code, name }) => <option key={code} value={code}>{code} {name}</option>)}
                    </select>
                  </label>
                  <label className="space-y-1 text-sm"><span>严重程度</span>
                    <select value={severity} onChange={(event) => setSeverity(event.target.value)} className={INPUT} required>
                      <option value="">请选择</option><option value="1">轻度</option><option value="2">中度</option><option value="3">重度</option>
                    </select>
                  </label>
                </div>
                {eligible.length > 1 && primary && (
                  <fieldset className="flex flex-wrap gap-3 text-sm">
                    <legend>次诊断（可选）</legend>
                    {eligible.filter(({ code }) => code !== primary).map(({ code, name }) => (
                      <label key={code} className="flex items-center gap-2">
                        <input type="checkbox" checked={secondary.includes(code)} onChange={(event) => {
                          setSecondary((codes) => event.target.checked ? [...codes, code] : codes.filter((value) => value !== code));
                        }} />{code} {name}
                      </label>
                    ))}
                  </fieldset>
                )}
                <label className="block space-y-1 text-sm">
                  <span>复核依据</span>
                  <textarea value={rationale} onChange={(event) => setRationale(event.target.value)} className={INPUT} rows={3} required />
                </label>
                <label className="flex items-start gap-2 text-sm text-ink">
                  <input type="checkbox" className="mt-1" checked={reviewedVersion === profile.updated_at} onChange={(event) => {
                    setReviewedVersion(event.target.checked ? profile.updated_at : '');
                  }} required />
                  <span>{versionChanged ? '会话材料已更新，请重新核对当前版本。' : '我已核对当前版本的画像、标准与原话证据。'}</span>
                </label>
                <button className={BUTTON} disabled={busy || reviewedVersion !== profile.updated_at}>
                  {busy ? '正在提交…' : '提交复核并继续原会话'}
                </button>
              </form>
            )}
          </>
        )}
      </div>
    </main>
  );
}
