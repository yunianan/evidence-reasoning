import type { DeveloperProfile, LayerStatus } from '../../lib/types'
import { devProfile } from '../../mock/scenario'

const STATUS_COLOR: Record<LayerStatus, string> = {
  idle: 'var(--color-ink-sub)',
  running: 'var(--color-progress)',
  passed: 'var(--color-pass)',
  blocked: 'var(--color-crisis)',
  review: 'var(--color-review)',
  crisis: 'var(--color-crisis)',
}

const DOT_KEYFRAMES = `
@keyframes devpanel-dot-pulse {
  0%, 100% { transform: scale(1); opacity: .8; }
  50% { transform: scale(1.15); opacity: 1; }
}
@media (prefers-reduced-motion: reduce) {
  [data-devpulse="on"] { animation: none !important; }
}
`

interface DevPanelProps {
  profile: DeveloperProfile
}

export function DevPanel({ profile = devProfile }: DevPanelProps) {
  const statusOfLayer = new Map(profile.layers.map((layer) => [layer.id, layer.status]))

  return (
    <>
      <style>{DOT_KEYFRAMES}</style>
      <section
        aria-label="开发者画像面板"
        className="w-full"
        style={{
          background: 'var(--color-paper)',
          border: '1px solid var(--color-line)',
          borderRadius: 'var(--radius-card)',
        }}
      >
        <header
          className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1"
          style={{
            padding: '16px 18px 12px',
            borderBottom: '1px solid var(--color-line)',
          }}
        >
          <span
            className="font-mono text-[13px] font-semibold tracking-[0.01em]"
            style={{ color: 'var(--color-focus)' }}
          >
            {profile.sessionId}
          </span>
          <span className="text-[11px]" style={{ color: 'var(--color-ink-sub)' }}>
            仅开发者可见 · 不含患者密钥
          </span>
        </header>

        <div
          className="grid grid-cols-2 gap-2.5 md:grid-cols-3 lg:grid-cols-5"
          style={{ padding: '16px 18px' }}
        >
          {profile.layers.map((layer) => {
            const color = STATUS_COLOR[layer.status]
            const pulsing = layer.status === 'running'
            return (
              <div
                key={layer.id}
                className="flex min-w-0 flex-col gap-1.5"
                style={{
                  background: 'var(--color-paper)',
                  border: '1px solid var(--color-line)',
                  borderRadius: 'var(--radius-card)',
                  padding: '10px 11px',
                }}
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div
                      className="font-mono text-[12px] font-semibold leading-tight"
                      style={{ color: 'var(--color-ink)' }}
                    >
                      {layer.id}
                    </div>
                    <div
                      className="truncate text-[11px] leading-tight"
                      style={{ color: 'var(--color-ink-sub)', marginTop: 2 }}
                    >
                      {layer.name}
                    </div>
                  </div>
                  <span
                    aria-hidden="true"
                    data-devpulse={pulsing ? 'on' : undefined}
                    className="shrink-0"
                    style={{
                      display: 'inline-block',
                      width: 8,
                      height: 8,
                      marginTop: 4,
                      borderRadius: 999,
                      background: color,
                      animation: pulsing
                        ? 'devpanel-dot-pulse 1.4s ease-in-out infinite'
                        : undefined,
                    }}
                  />
                </div>
                <p
                  className="text-[11px] leading-[1.45]"
                  style={{
                    color: 'var(--color-ink-sub)',
                    display: '-webkit-box',
                    WebkitBoxOrient: 'vertical',
                    WebkitLineClamp: 2,
                    overflow: 'hidden',
                  }}
                >
                  {layer.detail}
                </p>
              </div>
            )
          })}
        </div>

        <div className="flex flex-col gap-2.5" style={{ padding: '0 18px 18px' }}>
          {profile.sections.map((section, sectionIndex) => {
            const layerStatus = statusOfLayer.get(section.layer)
            const accent = layerStatus ? STATUS_COLOR[layerStatus] : 'var(--color-line)'
            return (
              <article
                key={`${section.layer}-${sectionIndex}`}
                style={{
                  background: 'var(--color-paper)',
                  border: '1px solid var(--color-line)',
                  borderRadius: 'var(--radius-card)',
                  overflow: 'hidden',
                }}
              >
                <h3
                  className="text-[13px] font-semibold leading-snug"
                  style={{
                    color: 'var(--color-navy)',
                    padding: '10px 12px',
                    borderLeft: `3px solid ${accent}`,
                  }}
                >
                  {section.title}
                </h3>
                <div
                  className="flex flex-col gap-1"
                  style={{
                    background: 'var(--color-mist)',
                    borderTop: '1px solid var(--color-line)',
                    padding: '10px 12px',
                  }}
                >
                  {section.lines.length === 0 ? (
                    <p className="font-mono text-[12px]" style={{ color: 'var(--color-ink-sub)' }}>
                      —
                    </p>
                  ) : (
                    section.lines.map((line, lineIndex) => (
                      <p
                        key={lineIndex}
                        className="whitespace-pre-wrap break-words font-mono text-[12px] leading-[1.6]"
                        style={{ color: 'var(--color-ink)' }}
                      >
                        {line}
                      </p>
                    ))
                  )}
                </div>
              </article>
            )
          })}
        </div>
      </section>
    </>
  )
}

export default DevPanel
