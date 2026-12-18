import React from 'react';
import type { ScreenRoute } from '../types/arena';
import './ui.css';

interface NavProps {
  current: ScreenRoute;
  onNavigate: (route: ScreenRoute) => void;
  mode: 'sample' | 'loading' | 'live' | 'error';
  onOpenSessionModal: () => void;
  onRefresh?: () => void;
  guideHref?: string | null;
}

const BOTTOM_TABS: Array<{ id: ScreenRoute; label: string }> = [
  { id: 'home', label: '首页' },
  { id: 'catalog', label: '题库' },
  { id: 'journey', label: '练习' },
  { id: 'reminder', label: '复习' },
  { id: 'report', label: '报告' },
];
const SAMPLE_TABS: Array<{ id: ScreenRoute; label: string }> = [
  { id: 'home', label: '首页' },
  { id: 'report', label: '报告' },
  { id: 'journey', label: '练习' },
  { id: 'reminder', label: '复习' },
];

/* 桌面侧栏（≥1001px）。参考洛谷的分组结构：主导航图标行 + 「更多功能」小字组 + 说明区，
   只取我们真有的入口，网校/比赛/讨论区/排名那类不照搬。 */
const SIDEBAR_MAIN: Array<{ id: ScreenRoute; label: string }> = [
  { id: 'home', label: '首页' },
  { id: 'catalog', label: '题库' },
  { id: 'journey', label: '练习' },
  { id: 'reminder', label: '复习' },
  { id: 'report', label: '报告' },
];
const SIDEBAR_MORE: Array<{ id: ScreenRoute; label: string }> = [
  { id: 'workspace', label: '工作台' },
  { id: 'evidence', label: '练习过程' },
  { id: 'feynman', label: '复盘思路' },
];

/** 子页面归到它所属的主入口上，避免侧栏同时亮两项。 */
function sidebarActive(route: ScreenRoute): ScreenRoute {
  if (route === 'evidence' || route === 'feynman') return 'report';
  if (route === 'workspace' || route === 'hints' || route === 'transfer' || route === 'training') return 'journey';
  return route;
}

const SideIcon: React.FC<{ route: ScreenRoute | 'guide' }> = ({ route }) => {
  const paths: Partial<Record<ScreenRoute | 'guide', React.ReactNode>> = {
    guide: <><circle cx="12" cy="12" r="9" /><path d="M9.6 8.9a2.6 2.6 0 0 1 5 .9c0 1.7-2.6 2.1-2.6 3.5" /><path d="M12 17h.01" /></>,
    home: <><path d="m3.5 10 8.5-7 8.5 7v9a1.5 1.5 0 0 1-1.5 1.5h-14A1.5 1.5 0 0 1 3.5 19v-9Z" /><path d="M9 20.5v-6h6v6" /></>,
    catalog: <><path d="M4 19.5v-15A2.5 2.5 0 0 1 6.5 2H20v20H6.5a2.5 2.5 0 0 1 0-5H20" /></>,
    journey: <><circle cx="12" cy="12" r="9" /><path d="m9 15 2-6 5-1-1 5-6 2Z" /></>,
    reminder: <><rect x="3.5" y="5" width="17" height="16" rx="2.5" /><path d="M8 3v4M16 3v4M3.5 10h17m-11 5 2 2 3.5-4" /></>,
    report: <><rect x="5" y="3" width="14" height="18" rx="2.5" /><path d="M8.5 8h7M8.5 12h7M8.5 16h4.5" /></>,
  };
  return (
    <svg className="apple-sidebar__icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {paths[route]}
    </svg>
  );
};

const TabIcon: React.FC<{ route: ScreenRoute }> = ({ route }) => {
  const paths: Record<'home' | 'report' | 'journey' | 'reminder' | 'catalog', React.ReactNode> = {
    home: <><path d="m3.5 10 8.5-7 8.5 7v9a1.5 1.5 0 0 1-1.5 1.5h-14A1.5 1.5 0 0 1 3.5 19v-9Z" /><path d="M9 20.5v-6h6v6" /></>,
    report: <><rect x="5" y="3" width="14" height="18" rx="2.5" /><path d="M8.5 8h7M8.5 12h7M8.5 16h4.5" /></>,
    journey: <><circle cx="12" cy="12" r="9" /><path d="m9 15 2-6 5-1-1 5-6 2Z" /></>,
    reminder: <><rect x="3.5" y="5" width="17" height="16" rx="2.5" /><path d="M8 3v4M16 3v4M3.5 10h17m-11 5 2 2 3.5-4" /></>,
    catalog: <><path d="M4 19.5v-15A2.5 2.5 0 0 1 6.5 2H20v20H6.5a2.5 2.5 0 0 1 0-5H20" /></>,
  };
  return (
    <svg className="apple-bottom-nav__icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {paths[route as keyof typeof paths]}
    </svg>
  );
};

export const Nav: React.FC<NavProps> = ({
  current,
  onNavigate,
  mode,
  onOpenSessionModal,
  onRefresh,
  guideHref,
}) => {
  const tabs = mode === 'sample' ? SAMPLE_TABS : BOTTOM_TABS;
  const activeTab =
    current === 'home' || current === 'catalog' || current === 'report' || current === 'journey' || current === 'reminder'
      ? current
      : current === 'evidence' || current === 'feynman'
      ? 'report'
      : 'journey';
  const activeTabIndex = tabs.findIndex((tab) => tab.id === activeTab);
  const modeLabel = { sample: '离线样例', loading: '连接中', live: '真实会话', error: '连接失败' }[mode];
  const isHome = current === 'home';
  const pageTitle: Record<ScreenRoute, string> = {
    home: '学习首页', report: '报告', journey: '练习', reminder: '复习',
    training: '下一题', transfer: '换题试试', hints: '提示',
    evidence: '练习过程', feynman: '复盘思路',
    workspace: '工作台', catalog: '题库',
  };

  return (
    <>
      <header className={`apple-topbar${isHome ? ' apple-topbar--home' : ''}`}>
        <div className="container apple-topbar__inner">
          <div className="arena-brand">
            <span className="arena-brand__mark" aria-hidden="true">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
                <path d="m5 17 7-12 7 12M8.5 14h7M4 20h16" />
              </svg>
            </span>
            <span key={current} className="apple-topbar__title">{pageTitle[current]}</span>
          </div>
          <div className="apple-topbar__actions">
          {mode === 'live' && onRefresh && <button type="button" className="apple-topbar__refresh" onClick={onRefresh} aria-label="刷新数据" title="刷新数据"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M20 11a8 8 0 1 0-2.1 6.2M20 4v7h-7" /></svg></button>}
          <button
            type="button"
            className={`apple-topbar__session ${mode === 'live' ? 'apple-topbar__session--live' : ''}`}
            aria-label={`切换数据模式：${modeLabel}`}
            onClick={onOpenSessionModal}
          >
            <span className="apple-topbar__status" aria-hidden="true" />
            <span className="apple-topbar__mode">{modeLabel}</span>
            <svg viewBox="0 0 12 12" fill="none" aria-hidden="true"><path d="m3.5 4.5 2.5 2.5 2.5-2.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" /></svg>
          </button>
          </div>
        </div>
      </header>

      <nav className="apple-bottom-nav-wrap" aria-label="底部主导航">
        <div className="apple-bottom-nav" style={{ '--active-tab': activeTabIndex, '--tabs': tabs.length } as React.CSSProperties}>
          {activeTabIndex >= 0 && <span className="apple-bottom-nav__selection" aria-hidden="true" />}
          {tabs.map((tab) => (
            <button
              key={tab.id}
              type="button"
              className="apple-bottom-nav__item"
              aria-current={activeTab === tab.id ? 'page' : undefined}
              onClick={() => onNavigate(tab.id)}
            >
              <TabIcon route={tab.id} />
              <span>{tab.label}</span>
            </button>
          ))}
        </div>

        {/* 桌面侧栏：只有 ≥1001px 才显示；窄屏仍走上面那排底部 tab */}
        <div className="apple-sidebar">
          <strong className="arena-wordmark">Agent Arena</strong>
          <div className="apple-sidebar__group">
            {SIDEBAR_MAIN.map((item) => (
              <button
                key={item.id}
                type="button"
                className="apple-sidebar__item"
                aria-current={sidebarActive(current) === item.id ? 'page' : undefined}
                onClick={() => onNavigate(item.id)}
              >
                <SideIcon route={item.id} />
                <span>{item.label}</span>
              </button>
            ))}
            {guideHref && (
              <a
                className="apple-sidebar__item apple-sidebar__item--link"
                href={guideHref}
                target="_blank"
                rel="noreferrer"
              >
                <SideIcon route="guide" />
                <span>新手指南</span>
              </a>
            )}
          </div>

          <div className="apple-sidebar__group">
            <p className="apple-sidebar__label">更多功能</p>
            {SIDEBAR_MORE.map((item) => (
              <button
                key={item.id}
                type="button"
                className="apple-sidebar__link"
                aria-current={sidebarActive(current) === item.id ? 'page' : undefined}
                onClick={() => onNavigate(item.id)}
              >
                {item.label}
              </button>
            ))}
          </div>

          <div className="apple-sidebar__group">
            <p className="apple-sidebar__label">当前数据</p>
            <button
              type="button"
              className="apple-sidebar__link apple-sidebar__link--meta"
              onClick={onOpenSessionModal}
            >
              {modeLabel}
            </button>
            <a className="apple-sidebar__link apple-sidebar__link--account" href="/password">修改密码</a>
            <a className="apple-sidebar__link apple-sidebar__link--account" href="/logout">退出登录</a>
          </div>
        </div>
      </nav>
    </>
  );
};
