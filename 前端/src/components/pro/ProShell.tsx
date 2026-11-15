import { useEffect, useState, type ReactNode } from 'react';

export interface ProNavItem {
  key: string;
  label: string;
  badge?: number;
}

export interface ProShellProps {
  children?: ReactNode;
  activeKey?: string;
  onNavigate?: (key: string) => void;
  title?: string;
  subtitle?: string;
  footerNote?: string;
}

/** #11 左侧导航固定宽度：160px（原 200px） */
export const PRO_NAV_WIDTH = 160;

/** #18 页面底色 */
export const PRO_PAGE_BG = '#F4F6F9';
/** #18 导航深靛蓝底（向蓝绿色偏 2% 以与主色同族） */
export const PRO_NAV_BG = '#162130';

const PRO_NAV_ITEMS: readonly ProNavItem[] = [
  { key: 'review', label: '复核工作台', badge: 3 },
  { key: 'queue', label: '待办队列' },
  { key: 'patients', label: '患者档案' },
  { key: 'plans', label: '治疗方案' },
  { key: 'stats', label: '质控统计' },
  { key: 'settings', label: '设置' },
];

export default function ProShell({
  children,
  activeKey,
  onNavigate,
  title = '专业端',
  subtitle,
  footerNote = '仅供临床决策参考',
}: ProShellProps) {
  const [current, setCurrent] = useState<string>(activeKey ?? PRO_NAV_ITEMS[0].key);

  useEffect(() => {
    if (activeKey && activeKey !== current) {
      setCurrent(activeKey);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeKey]);

  const handleNav = (key: string): void => {
    setCurrent(key);
    onNavigate?.(key);
  };

  const activeItem =
    PRO_NAV_ITEMS.find((item) => item.key === current) ?? PRO_NAV_ITEMS[0];

  return (
    <div
      className="flex h-screen w-full overflow-hidden"
      style={{ backgroundColor: PRO_PAGE_BG, color: '#111827' }}
    >
      {/* 左侧导航：固定 160px，深靛蓝底保持不变 */}
      <aside
        className="flex shrink-0 flex-col text-white"
        style={{ width: PRO_NAV_WIDTH, minWidth: PRO_NAV_WIDTH, backgroundColor: PRO_NAV_BG }}
      >
        <div className="flex h-[56px] items-center gap-2 px-4">
          <span className="rounded-[6px] border border-white/30 px-1.5 py-0.5 font-mono text-[11px] font-bold leading-none text-white/80">
            L4
          </span>
          <span className="text-[16px] font-bold leading-[22px]">{title}</span>
        </div>

        <nav className="flex-1 overflow-y-auto px-2 py-2" aria-label="主导航">
          <ul className="flex flex-col gap-1">
            {PRO_NAV_ITEMS.map((item) => {
              const active = item.key === current;
              return (
                <li key={item.key}>
                  <button
                    type="button"
                    onClick={() => handleNav(item.key)}
                    aria-current={active ? 'page' : undefined}
                    className={[
                      'flex min-h-[36px] w-full items-center justify-between rounded-[8px] px-2 text-left',
                      'text-[14px] leading-[20px] transition-colors',
                      'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white',
                      active
                        ? 'bg-white/14 font-bold text-white'
                        : 'text-white/55 hover:bg-white/8 hover:text-white',
                    ].join(' ')}
                  >
                    <span className="truncate">{item.label}</span>
                    {typeof item.badge === 'number' && item.badge > 0 ? (
                      <span className="ml-1 flex h-[18px] min-w-[18px] items-center justify-center rounded-full bg-[#DC2626] px-[5px] text-[11px] font-bold leading-none text-white">
                        {item.badge}
                      </span>
                    ) : null}
                  </button>
                </li>
              );
            })}
          </ul>
        </nav>

        <div className="border-t border-white/12 px-3 py-3">
          <p className="text-[12px] leading-[16px] text-white/50">{footerNote}</p>
        </div>
      </aside>

      {/* 右侧主区域 */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-[56px] shrink-0 items-center justify-between border-b border-[#DDE3EC] bg-white px-5">
          <div className="flex min-w-0 items-baseline gap-3">
            <h1 className="truncate text-[16px] font-bold leading-[22px] text-[#111827]">
              {activeItem.label}
            </h1>
            {subtitle ? (
              <span className="truncate text-[12px] leading-[16px] text-[#6B7280]">
                {subtitle}
              </span>
            ) : null}
          </div>
          <div className="flex items-center gap-3">
            <span className="whitespace-nowrap text-[12px] leading-[16px] text-[#6B7280]">
              复核医生 · 张医生
            </span>
          </div>
        </header>

        <main
          className="min-h-0 flex-1 overflow-y-auto p-4"
          style={{ backgroundColor: PRO_PAGE_BG }}
        >
          {children}
        </main>
      </div>
    </div>
  );
}
