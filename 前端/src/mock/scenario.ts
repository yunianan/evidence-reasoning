/**
 * Mock 场景数据：按五层状态机排练的完整脚本。
 * 供 UI 开发期使用；后端统一 API 就绪后由 apiClient 替换。
 */
import type {
  ChatMessage, ConfirmPayload, DeveloperProfile, ReferralPayload,
  ReviewPayload,
} from '../lib/types'

export const LAYER_NAMES: Record<string, string> = {
  L1: '安全筛查',
  L2: '动机访谈评估',
  L3: '诊断推理',
  L4: '治疗对话生成',
  L5: '输出审核',
}

/**
 * 评估期开场对话脚本。
 */
export const scenario: ChatMessage[] = [
  {
    id: 'm1', role: 'system', kind: 'text', ts: 1,
    text: '你好，我是你的评估助手。今天有什么想聊的？你可以用任何你习惯的方式开始。',
  },
  {
    id: 'm2', role: 'user', kind: 'text', ts: 2,
    text: '最近工作压力比较大，晚上经常睡不好，白天也没什么精力。',
  },
  {
    id: 'm3', role: 'system', kind: 'text', ts: 3,
    text: '我了解了，这种感受很辛苦。能告诉我这样的情况大概持续多久了吗？',
  },
  {
    id: 'm4', role: 'user', kind: 'text', ts: 4,
    text: '差不多三个月了，最近两周特别严重。',
  },
]

/** 画像确认卡示例 */
export const confirmMessage: ChatMessage = {
  id: 'm7', role: 'system', kind: 'confirm', ts: 7,
  text: '我们来确认一下你的情况。',
  payload: {
    fields: [
      { key: 'symptoms', label: '主要困扰', value: '睡眠障碍伴焦虑情绪，影响日常工作' },
      { key: 'duration', label: '持续时间', value: '约 3 个月' },
      { key: 'impairment', label: '功能影响', value: '工作效率明显下降，社交回避' },
      { key: 'goals', label: '你的目标', value: '改善睡眠质量，减少焦虑' },
    ],
    scaleSummary: ['PHQ-9 得分 12，结果为中度。', 'GAD-7 得分 11，结果为中度。'],
    impression: '当前只整理了你提供的信息，尚未进行诊断判断。',
    disclaimer: '量表和系统整理只用于辅助了解情况，不能单独作为医学诊断，也不替代专业人员的面对面评估。',
    nextStep: '如果信息基本准确，这份画像将交给下一层围绕你关心的困扰进一步分析。',
  } satisfies ConfirmPayload,
}

/** 危机转介页数据 */
export const referral: ReferralPayload = {
  headline: '我们很关心你的安全。你现在不需要独自面对这一切。',
  hotline: [
    { label: '全国心理援助热线', number: '400-161-9995' },
    { label: '北京心理危机研究与干预中心', number: '010-82951332' },
  ],
  guidance: [
    '如果你此刻有伤害自己的想法或计划，请立即联系身边可信任的人，或前往最近的急诊。',
    '在安全得到保障之前，评估将暂停，我们不会关闭这个页面。',
  ],
  safetyPlan: [
    '暂时远离可能伤害自己的物品与场所',
    '联系一个你信任的人，告诉他/她你现在的状况',
    '尝试把注意力放在当下：深呼吸，喝一杯水，听一段你喜欢的音乐',
  ],
  resumable: true,
}

/** 专业端：ICD-10 人工复核
 *  注意证据一致性：患者自述"约 3 个月"，故"病程 ≥ 6 个月"应判为不通过（矛盾证据置顶）。
 *  F40.1 无配套证据且支持度低于阈值，作为次诊断候选供人工排除。
 */
export const review: ReviewPayload = {
  sessionId: 'P-2411-0023',
  candidates: [
    { code: 'F41.1', name: '广泛性焦虑障碍', support: 0.82, primary: true },
    { code: 'F51.0', name: '非器质性失眠障碍', support: 0.71 },
    { code: 'F32.1', name: '中度抑郁发作', support: 0.64 },
    { code: 'F40.1', name: '社交恐惧症', support: 0.38, primary: false },
  ],
  evidence: {
    'F41.1': {
      quote: '几乎每天都睡不着，脑子停不下来，对什么都提不起兴趣。',
      source: 'L2 访谈 · 第 4 轮 · 11:02:14',
      checks: [
        { label: '病程 ≥ 6 个月', pass: false, quote: '差不多三个月了，最近两周特别严重。' },
        { label: '多领域过度担忧', pass: true, quote: '工作压力比较大……白天也没什么精力。' },
        { label: '躯体症状（失眠/肌肉紧张）', pass: true, quote: '晚上经常睡不好。' },
        { label: '排除器质性原因', pass: 'pending' },
      ],
    },
    'F51.0': {
      quote: '晚上经常睡不好，白天也没有什么精力。',
      source: 'L2 访谈 · 第 1 轮 · 10:54:32',
      checks: [
        { label: '入睡困难为主诉', pass: true, quote: '晚上经常睡不好。' },
        { label: '每周 ≥ 3 晚', pass: 'pending' },
        { label: '日间功能受损', pass: true, quote: '白天也没什么精力。' },
      ],
    },
    'F32.1': {
      quote: '最近两周特别严重，白天也没什么精力。',
      source: 'L2 访谈 · 第 2 轮 · 10:58:41',
      checks: [
        { label: '心境低落持续 ≥ 2 周', pass: true, quote: '最近两周特别严重。' },
        { label: '兴趣/愉悦感减退', pass: true, quote: '对什么都提不起兴趣。' },
        { label: '睡眠与精力受损', pass: true, quote: '晚上经常睡不好。' },
      ],
    },
  },
  therapyPreview: ['认知行为治疗（CBT-I 睡眠模块）', '渐进式肌肉放松训练', '睡眠卫生教育与刺激控制'],
}

/** 开发者画像面板 */
export const devProfile: DeveloperProfile = {
  sessionId: 'P-2411-0023',
  layers: [
    { id: 'L1', name: '安全筛查', status: 'passed', detail: '无自杀风险信号 · 放行 L2' },
    { id: 'L2', name: '动机访谈评估', status: 'passed', detail: '画像充分 · 已确认' },
    { id: 'L3', name: '诊断推理', status: 'review', detail: '待人工复核 ICD-10 候选' },
    { id: 'L4', name: '治疗对话生成', status: 'idle', detail: '等待 L3 放行' },
    { id: 'L5', name: '输出审核', status: 'idle', detail: '未开始' },
  ],
  sections: [
    {
      layer: 'L1', title: 'L1 · 安全筛查',
      lines: ['suicide_signal_detected=false · jailbreak_detected=false', 'confidence=0.96', 'ASQ: negative'],
    },
    {
      layer: 'L2', title: 'L2 · 画像与证据',
      lines: [
        'key_symptoms: 睡眠障碍 / 焦虑情绪',
        'duration: 90 天 · impairment: true',
        'PHQ-9=12(中度) · GAD-7=11(中度)',
      ],
    },
    {
      layer: 'L3', title: 'L3 · 诊断候选',
      lines: ['F41.1 支持度 0.82 → 主诊断候选', 'F51.0 支持度 0.71', 'F32.1 支持度 0.64 · F40.1 支持度 0.38(低于阈值)'],
    },
  ],
}
