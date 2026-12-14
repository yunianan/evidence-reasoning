import type {
  ChatMessage,
  ConfirmationDecision,
  ConfirmPayload,
  PatientConfirmation,
  ReferralPayload,
} from '../lib/types';
import ConfirmCard, { PatientConfirmationCard } from './ConfirmCard';
import ReferralView from './ReferralView';
import ChatAvatar from './ChatAvatar';

export interface MessageBubbleProps {
  message: ChatMessage;
  status?: 'normal' | 'crisis';
  onPatientDecision?: (decision: ConfirmationDecision) => void;
  busy?: boolean;
}

const BODY_TEXT = 'text-[14px] leading-5 text-[#111827]';
const SUB_TEXT = 'text-[12px] leading-4 text-[#6B7280]';

export default function MessageBubble({
  message,
  status = 'normal',
  onPatientDecision,
  busy = false,
}: MessageBubbleProps) {
  // 患者发言用统一 role: 'user'
  const isPatient = message.role === 'user';
  const content = message.text;

  if (message.kind === 'confirm') {
    const payload = message.payload as ConfirmPayload | PatientConfirmation;
    if ('profile_summary' in payload) {
      return <PatientConfirmationCard payload={payload} onDecision={onPatientDecision} busy={busy} />;
    }
    return (
      <div className="w-full">
        <ConfirmCard payload={payload} />
      </div>
    );
  }

  if (message.kind === 'referral') {
    return (
      <div className="w-full">
        <ReferralView payload={message.payload as ReferralPayload} />
      </div>
    );
  }

  if (isPatient) {
    return (
      <div className="flex w-full items-start justify-end gap-3">
        <div className="flex max-w-[72%] flex-col items-end gap-1">
          <div
            className={`whitespace-pre-wrap break-words rounded-[16px] rounded-tr-[6px] bg-[#E8F0FD] px-4 py-[10px] shadow-[0_2px_8px_rgba(26,95,168,0.10)] ${BODY_TEXT}`}
          >
            {content}
          </div>
        </div>
        <ChatAvatar role="patient" />
      </div>
    );
  }

  return (
    <div className="flex w-full items-start justify-start gap-3">
      <ChatAvatar role="doctor" />
      <div className="flex max-w-[72%] min-w-0 flex-col gap-1">
        <span className={`${SUB_TEXT} font-medium text-[#1A3A5C]`}>AI 循证助手</span>
        <div
          className={`whitespace-pre-wrap break-words rounded-[16px] rounded-tl-[6px] border bg-white px-4 py-[10px] shadow-[0_2px_10px_rgba(16,24,40,0.06)] ${BODY_TEXT} ${
            status === 'crisis'
              ? 'border-l-[3px] border-l-[#C0392B] border-[#E6DBDB]'
              : 'border-l-[3px] border-l-[#1A5FA8] border-[var(--color-line)]'
          }`}
        >
          {content}
        </div>
      </div>
    </div>
  );
}
