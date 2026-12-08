import React from 'react';
import type { ScreenRoute } from '../types/arena';
import './ui.css';

interface NavProps {
  current: ScreenRoute;
  onNavigate: (route: ScreenRoute) => void;
  mode: 'sample' | 'loading' | 'live' | 'error';
  onOpenSessionModal: () => void;
  onRefresh?: () => void;
}

const BOTTOM_TABS: Array<{ id: ScreenRoute; label: string }> = [
  { id: 'home', label: '首页' },
  { id: 'report', label: '报告' },
  { id: 'journey', label: '练习' },
  { id: 'reminder', label: '复习' },
];
const SAMPLE_TABS: Array<{ id: ScreenRoute; label: string }> = [
  { id: 'home', label: '首页' },
  { id: 'report', label: '报告' },
  { id: 'journey', label: '练习' },
  { id: 'reminder', label: '复习' },
];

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
}) => {
  const tabs = mode === 'sample' ? SAMPLE_TABS : BOTTOM_TABS;
  const activeTab =
    current === 'home' || current === 'report' || current === 'journey' || current === 'reminder'
      ? current
      : current === 'evidence' || current === 'feynman'
      ? 'report'
      : 'journey';
  const activeTabIndex = tabs.findIndex((tab) => tab.id === activeTab);
  const modeLabel = { sample: '离线样例', loading: '连接中', live: '真实会话', error: '连接失败' }[mode];
  const isHome = current === 'home';
  const pageTitle: Record<ScreenRoute, string> = {
    home: '你的进度', report: '报告', journey: '练习', reminder: '复习',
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
        <div className="apple-bottom-nav" style={{ '--active-tab': activeTabIndex } as React.CSSProperties}>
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
      </nav>
    </>
  );
};
