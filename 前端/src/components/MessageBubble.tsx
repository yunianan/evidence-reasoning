import { useState } from 'react';
import type {
  ChatMessage,
  ConfirmAction,
  ConfirmPayload,
  ReferralPayload,
  ScalePayload,
} from '../lib/types';
import ScaleCard from './ScaleCard';
import ConfirmCard from './ConfirmCard';
import ReferralView from './ReferralView';

export type MessageRole = ChatMessage['role'] | 'patient';

export interface MessageBubbleProps {
  message: ChatMessage;
  status?: 'normal' | 'crisis';
  onConfirmAction?: (action: ConfirmAction, edits?: Record<string, string>) => void;
}

type MessageKind = 'text' | 'scale' | 'confirm' | 'referral';

/** 运行时读取 message 的最小结构，避免把契约绑死在某个具体判别联合上 */
interface MessageShape {
  id?: string;
  role?: MessageRole;
  kind?: MessageKind;
  content?: string;
  text?: string;
  meta?: string;
  payload?: unknown;
  accumulated?: number;
}

const BODY_TEXT = 'text-[14px] leading-5 text-[#111827]';
const SUB_TEXT = 'text-[12px] leading-4 text-[#6B7280]';

export default function MessageBubble({
  message,
  status = 'normal',
  onConfirmAction,
}: MessageBubbleProps) {
  const [pickedValue, setPickedValue] = useState<number | null>(null);

  const msg = message as unknown as MessageShape;
  const kind: MessageKind = msg.kind ?? 'text';
  const isPatient = msg.role === 'user' || msg.role === 'patient';
  const content = msg.content ?? msg.text ?? '';
  const dotClass = status === 'crisis' ? 'bg-[#B42318]' : 'bg-[#1E7F5E]';

  if (kind === 'scale') {
    return (
      <div className="w-full">
        {msg.meta ? <p className={`mb-1 ${SUB_TEXT}`}>{msg.meta}</p> : null}
        <ScaleCard
          payload={msg.payload as ScalePayload}
          accumulated={msg.accumulated}
          onSelect={(v: number) => setPickedValue(v)}
          onConfirm={(v: number | null) => {
            if (v === null) return;
            const action = { kind: 'scale', value: v } as unknown as ConfirmAction;
            onConfirmAction?.(action);
          }}
        />
      </div>
    );
  }

  if (kind === 'confirm') {
    return (
      <div className="w-full">
        {msg.meta ? <p className={`mb-1 ${SUB_TEXT}`}>{msg.meta}</p> : null}
        <ConfirmCard
          payload={msg.payload as ConfirmPayload}
          onSubmit={(action: ConfirmAction, edits?: Record<string, string>) => {
            onConfirmAction?.(action, edits);
          }}
        />
      </div>
    );
  }

  if (kind === 'referral') {
    return (
      <div className="w-full">
        {msg.meta ? <p className={`mb-1 ${SUB_TEXT}`}>{msg.meta}</p> : null}
        <ReferralView payload={msg.payload as ReferralPayload} />
      </div>
    );
  }

  if (isPatient) {
    return (
      <div className="flex w-full justify-end">
        <div className="flex max-w-[70%] flex-col items-end gap-1">
          {msg.meta ? <span className={SUB_TEXT}>{msg.meta}</span> : null}
          <div
            className={`whitespace-pre-wrap break-words rounded-[16px] bg-[#E8F0FD] px-4 py-[10px] ${BODY_TEXT}`}
          >
            {content}
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="flex w-full justify-start">
      <div className="flex max-w-[70%] items-start">
        <div className="flex min-w-0 flex-col gap-1">
          {msg.meta ? <span className={SUB_TEXT}>{msg.meta}</span> : null}
          <div
            className={`whitespace-pre-wrap break-words rounded-[16px] border bg-paper px-4 py-[10px] ${BODY_TEXT} ${
              status === 'crisis'
                ? 'border-l-[3px] border-l-[#C0392B] border-line'
                : 'border-l-[3px] border-l-[#1A5FA8] border-line'
            }`}
          >
            {content}
          </div>
        </div>
      </div>
    </div>
  );
}
