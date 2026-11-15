import { useState } from "react";
import type { ReferralPayload } from "../lib/types";
import { referral } from "../mock/scenario";

interface ReferralViewProps {
  payload?: ReferralPayload;
}

const FOCUS =
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-crisis";
const DEEP_RED = "text-[#8E2B21]";
const SECTION_TITLE = "text-[13px] font-medium tracking-[0.01em] text-ink-sub";

function CheckIcon() {
  return (
    <svg
      viewBox="0 0 12 12"
      className="h-3 w-3"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M2 6.4 4.6 9 10 3.2" />
    </svg>
  );
}

export default function ReferralView({ payload = referral }: ReferralViewProps) {
  const [checked, setChecked] = useState<boolean[]>(() =>
    payload.safetyPlan.map(() => false),
  );

  const flags = payload.safetyPlan.map((_, i) => Boolean(checked[i]));
  const checkedCount = flags.filter(Boolean).length;

  const toggle = (index: number) =>
    setChecked((prev) => prev.map((v, i) => (i === index ? !v : v)));

  return (
    <main className="min-h-dvh bg-[#F6F7F9] px-4 py-6 sm:py-10">
      <section
        aria-labelledby="referral-headline"
        className="mx-auto w-full max-w-[560px] overflow-hidden rounded-card border border-line bg-white"
      >
        {/* 1. 标题区 */}
        <div className="relative border-b border-[#F2D9D5] bg-[#FBEFEE] py-5 pl-5 pr-4">
          <span
            aria-hidden="true"
            className="absolute inset-y-0 left-0 w-[3px] bg-crisis"
          />
          <h1
            id="referral-headline"
            className={`text-[26px] font-semibold leading-[1.35] ${DEEP_RED}`}
          >
            {payload.headline}
          </h1>
          <p className={`mt-2 text-[13px] leading-5 ${DEEP_RED} opacity-80`}>
            我们的团队会暂停评估，直到确认你安全。
          </p>
        </div>

        <div className="px-5 pb-5 pt-5 sm:px-6">
          {/* 2. 热线区 */}
          <section aria-labelledby="referral-hotline">
            <h2 id="referral-hotline" className={SECTION_TITLE}>
              可以立即联系
            </h2>
            <ul className="mt-2.5 space-y-2">
              {payload.hotline.map((item) => (
                <li key={item.number}>
                  <a
                    href={`tel:${item.number.replace(/[^\d+]/g, "")}`}
                    className={`flex items-baseline justify-between gap-3 rounded-[6px] border border-line bg-white px-3 py-2.5 transition-colors hover:border-crisis/40 hover:bg-[#FDF7F6] ${FOCUS}`}
                  >
                    <span className="text-[13px] text-ink-sub">{item.label}</span>
                    <span className="font-mono text-[20px] font-semibold tracking-tight text-crisis">
                      {item.number}
                    </span>
                  </a>
                </li>
              ))}
            </ul>
          </section>

          {/* 3. 指引区 */}
          <section aria-labelledby="referral-guidance" className="mt-6">
            <h2 id="referral-guidance" className={SECTION_TITLE}>
              请立即
            </h2>
            <ul className="mt-3 space-y-2.5">
              {payload.guidance.map((line, i) => (
                <li key={`${i}-${line}`} className="flex gap-3">
                  <span
                    aria-hidden="true"
                    className="mt-[9px] h-1.5 w-1.5 shrink-0 rounded-full bg-crisis"
                  />
                  <p className="text-[14px] leading-7 text-ink">{line}</p>
                </li>
              ))}
            </ul>
          </section>

          {/* 4. 安全计划区 */}
          <section aria-labelledby="referral-plan" className="mt-6">
            <div className="flex items-baseline justify-between gap-3">
              <h2 id="referral-plan" className={SECTION_TITLE}>
                安全计划
              </h2>
              <span
                className="text-[12px] tabular-nums text-ink-sub/80"
                aria-live="polite"
              >
                {checkedCount}/{payload.safetyPlan.length}
              </span>
            </div>
            <p className="mt-1 text-[12px] leading-5 text-ink-sub/80">
              点击逐项确认，可以随时取消。
            </p>
            <ul className="mt-1.5 -mx-1">
              {payload.safetyPlan.map((item, i) => {
                const done = flags[i];
                return (
                  <li key={`${i}-${item}`}>
                    <button
                      type="button"
                      role="checkbox"
                      aria-checked={done}
                      onClick={() => toggle(i)}
                      className={`flex w-full items-start gap-3 rounded-[6px] px-1 py-2 text-left transition-colors hover:bg-[#F7F8FA] ${FOCUS}`}
                    >
                      <span
                        aria-hidden="true"
                        className={`mt-[3px] grid h-5 w-5 shrink-0 place-items-center rounded-[5px] border transition-colors ${
                          done
                            ? "border-pass bg-pass text-white"
                            : "border-line bg-white text-transparent"
                        }`}
                      >
                        <CheckIcon />
                      </span>
                      <span
                        className={`text-[14px] leading-6 transition-colors ${
                          done
                            ? "text-ink-sub line-through decoration-ink-sub/40"
                            : "text-ink"
                        }`}
                      >
                        {item}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          </section>

          {/* 5. 底部说明 */}
          <footer className="mt-6 border-t border-line pt-4">
            <p className="text-[12px] leading-5 text-ink-sub">
              在安全得到保障之前，评估将暂停；本页面保持打开。危机解除后，你可以回到对话继续。
            </p>
            {payload.resumable && (
              <div className="mt-3 flex justify-end">
                <button
                  type="button"
                  className={`rounded-[6px] border border-line bg-white px-4 py-2 text-[13px] font-medium text-ink transition-colors hover:border-ink-sub/40 hover:bg-[#F7F8FA] ${FOCUS}`}
                >
                  回到对话
                </button>
              </div>
            )}
          </footer>
        </div>
      </section>
    </main>
  );
}
