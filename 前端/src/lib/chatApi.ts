import type { PatientConfirmation } from './types';

export type SafetyStage = 'assessment' | 'urgent_referral' | 'professional_referral';

export type PatientStage =
  | 'interview' | 'follow_up' | 'diagnosis_retry' | 'profile_confirmation' | 'review' | 'treatment'
  | 'safety_assessment' | 'safety_referral' | 'paused' | 'stopped' | 'ended';

export interface ChatReply {
  session_id: string;
  reply: string;
  phase: string;
  stage: PatientStage;
  input_disabled: boolean;
  paused: boolean;
  confirmation?: PatientConfirmation | null;
  safety: SafetyStage | null;
  referral_saved?: boolean;
  message_accepted?: boolean;
}

interface SessionSnapshot {
  status: ChatReply;
  messages: { role: 'patient' | 'system'; text: string }[];
}

export class SessionExpired extends Error {}

export class ApiError extends Error {
  constructor(readonly status: number, detail: string) {
    super(detail);
  }
}

type ProfileState = 'present' | 'absent' | 'unknown' | 'conflict';

interface ProfileObservation {
  evidence_id: string;
  state: Exclude<ProfileState, 'conflict'>;
  context: string | null;
  context_evidence_id: string | null;
}

export interface ProfileEvidenceNode {
  evidence_id: string;
  quote: string;
  turn_index: number;
  message_id: string;
}

export interface ProfileField {
  field: string;
  state: ProfileState;
  missing_reason: 'not_asked' | 'unclear' | 'skipped' | 'scope_unclear' | 'conflict' | null;
  observations: ProfileObservation[];
}

export interface ClinicalReview {
  tree_session_id: string;
  reviewer_id: string;
  primary_code: string;
  secondary_codes: string[];
  rationale: string;
  severity_level: number;
}

export interface ReviewProfile {
  session_id: string;
  updated_at: string;
  phase: string;
  scan_profile: {
    common_fields: ProfileField[];
    directions: { branch: string; evidence: ProfileObservation[]; fields: ProfileField[] }[];
  } | null;
  common_field_order: string[];
  field_labels: Record<string, string>;
  direction_labels: Record<string, string>;
  evidence_nodes: ProfileEvidenceNode[];
  follow_up_tasks: {
    task_id: string;
    field: string;
    node_id: string;
    suggested_question: string;
    status: 'pending' | 'answered' | 'unresolved' | 'conflict';
    answer_evidence_refs: string[];
  }[];
  tree_session_id: string | null;
  tree_status: string | null;
  can_submit: boolean;
  candidates: {
    code: string;
    name: string;
    support: number | null;
    supported: boolean;
    missing_nodes: string[];
    criteria: {
      id: string;
      question: string | null;
      answer: string;
      clause: string | null;
      document: string | null;
      page: number | null;
      quotes: string[];
    }[];
  }[];
  review: ClinicalReview | null;
}

async function request<T = ChatReply>(path: string, options: RequestInit = { method: 'POST' }): Promise<T> {
  const response = await fetch(path, options);
  if (path !== '/v1/session' && response.status === 404) throw new SessionExpired();
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new ApiError(response.status, typeof body?.detail === 'string' ? body.detail : '会话请求失败');
  }
  return response.json();
}

export function fetchReviewProfile(sessionId: string, signal?: AbortSignal) {
  return request<ReviewProfile>(`/v1/session/${encodeURIComponent(sessionId)}/profile`, {
    method: 'GET',
    signal,
  });
}

export function submitClinicalReview(sessionId: string, review: ClinicalReview, snapshotUpdatedAt: string) {
  return request(`/v1/session/${encodeURIComponent(sessionId)}/review`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ review, snapshot_updated_at: snapshotUpdatedAt }),
  });
}

export function createSession() {
  return request('/v1/session');
}

export function restoreSession(sessionId: string) {
  return request<SessionSnapshot>(`/v1/session/${encodeURIComponent(sessionId)}`, { method: 'GET' });
}

export function sendMessage(sessionId: string, text: string) {
  return request('/v1/message', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ session_id: sessionId, text }),
  });
}

export function resumeSession(sessionId: string) {
  return request(`/v1/session/${encodeURIComponent(sessionId)}/resume`);
}

export function endSession(sessionId: string) {
  return request(`/v1/session/${encodeURIComponent(sessionId)}/end`);
}

export function saveReferral(sessionId: string) {
  return request<{ saved: boolean }>(`/v1/session/${encodeURIComponent(sessionId)}/save-referral`);
}
