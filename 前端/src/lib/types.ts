/**
 * 前端契约类型 —— 与后端统一 API 对齐的数据模型。
 * 后端（由其他成员提供）将复用 FiveLayerOrchestrator，这里先行定义前端期望的形状；
 * mock 数据层按同一份契约驱动界面，后端就绪后替换数据源即可。
 */

export type LayerId = 'L1' | 'L2' | 'L3' | 'L4' | 'L5'

/** 确认卡动作 */
export type ConfirmAction = 'confirm' | 'edit' | 'pause'

export type LayerStatus =
  | 'idle'      // 未开始
  | 'running'   // 进行中
  | 'passed'    // 放行
  | 'blocked'   // 阻断/待处理
  | 'review'    // 待人工复核
  | 'crisis'    // 安全危机

export interface LayerState {
  id: LayerId
  name: string        // 展示名（患者端不显示，专业端显示）
  status: LayerStatus
  detail: string      // 一行状态说明
}

export type ChatMessageKind =
  | 'text'      // 纯文本
  | 'scale'     // 量表答题
  | 'confirm'   // 画像确认卡
  | 'referral'  // 安全转介
  | 'review'    // 人工复核入口（专业端）

export interface ChatMessage {
  id: string
  role: 'system' | 'user'
  kind: ChatMessageKind
  text: string
  /** 结构化载荷（kind 对应） */
  payload?: ScalePayload | ConfirmPayload | ReferralPayload
  ts: number
}

export interface ScaleOption {
  label: string
  value: number
}

export interface ScalePayload {
  scale: string          // PHQ-9 / GAD-7 / ISI ...
  scaleTitle: string
  index: number          // 0-based
  total: number
  question: string
  options: ScaleOption[]
  /** 患者端提示文案（情感支持，轮换） */
  supportLine?: string
  /** 上一题已选值（供"上一题"回显） */
  prevValue?: number
}

export interface ConfirmField {
  key: string
  label: string
  value: string
  edited?: boolean
}

export interface ConfirmPayload {
  fields: ConfirmField[]
  scaleSummary: string[]
  impression: string
  disclaimer: string
  nextStep: string
}

export interface ReferralPayload {
  headline: string
  hotline: { label: string; number: string }[]
  guidance: string[]
  safetyPlan: string[]
  /** 危机解除后可继续对话 */
  resumable: boolean
}

/** 专业端：ICD-10 人工复核 */
export interface ReviewCandidate {
  code: string
  name: string
  support: number        // 0-1，放行阈值 0.5
  primary?: boolean
}

export interface ReviewEvidence {
  quote: string
  source: string         // 例如 "L2 访谈 · 第 4 轮 · 11:02"
  checks: { label: string; pass: boolean | 'pending' }[]
}

export interface ReviewPayload {
  sessionId: string
  candidates: ReviewCandidate[]
  evidence: Record<string, ReviewEvidence>
  therapyPreview: string[]
}

/** 开发者画像面板 */
export interface DeveloperProfile {
  sessionId: string
  layers: LayerState[]
  /** 各层关键输出摘要 */
  sections: { layer: LayerId; title: string; lines: string[] }[]
}

/** 统一后端 API 的会话快照 */
export interface SessionSnapshot {
  sessionId: string
  phase: 'assessment' | 'treatment' | 'review' | 'crisis' | 'stopped'
  layers: LayerState[]
  messages: ChatMessage[]
}
