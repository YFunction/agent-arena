import React from 'react';
import type { ScreenRoute } from '../types/arena';
import './ui.css';

interface NavProps {
  current: ScreenRoute;
  onNavigate: (route: ScreenRoute) => void;
  isLive: boolean;
  onOpenSessionModal: () => void;
}

const BOTTOM_TABS: Array<{ id: ScreenRoute; label: string }> = [
  { id: 'home', label: '概览' },
  { id: 'report', label: '报告' },
  { id: 'journey', label: '练习' },
  { id: 'reminder', label: '队列' },
];

const TabIcon: React.FC<{ route: ScreenRoute }> = ({ route }) => {
  const paths: Record<'home' | 'report' | 'journey' | 'reminder', React.ReactNode> = {
    home: <><rect x="3.5" y="3.5" width="17" height="17" rx="5" /><path d="M8 13.5 11 16l5-7" /></>,
    report: <><rect x="4" y="3.5" width="16" height="17" rx="3" /><path d="M8 8h8M8 12h8M8 16h5" /></>,
    journey: <><path d="M4 17.5 10 11l3 3 7-7" /><path d="M15.5 7H20v4.5" /><path d="M4 21h16" /></>,
    reminder: <><rect x="4" y="5" width="16" height="15" rx="3" /><path d="M8 3v4M16 3v4M4 10h16M9 15l2 2 4-4" /></>,
  };
  return (
    <svg className="apple-bottom-nav__icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {paths[route as keyof typeof paths]}
    </svg>
  );
};

export const Nav: React.FC<NavProps> = ({
  current,
  onNavigate,
  isLive,
  onOpenSessionModal,
}) => {
  const activeTab =
    current === 'home' || current === 'report' || current === 'journey' || current === 'reminder'
      ? current
      : current === 'evidence' || current === 'feynman'
      ? 'report'
      : 'journey';

  return (
    <>
      <header className="apple-topbar">
        <div className="container apple-topbar__inner">
          <span className="apple-topbar__title">Agent Arena</span>
          <button
            type="button"
            className={`apple-topbar__session ${isLive ? 'apple-topbar__session--live' : ''}`}
            aria-label={`切换数据模式：${isLive ? '在线会话' : '离线样例'}`}
            onClick={onOpenSessionModal}
          >
            <span className="apple-topbar__status" aria-hidden="true" />
            <span className="apple-topbar__mode">{isLive ? '在线会话' : '离线样例'}</span>
            <svg viewBox="0 0 12 12" fill="none" aria-hidden="true"><path d="m3.5 4.5 2.5 2.5 2.5-2.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" /></svg>
          </button>
        </div>
      </header>

      <nav className="apple-bottom-nav-wrap" aria-label="底部主导航">
        <div className="apple-bottom-nav">
          {BOTTOM_TABS.map((tab) => (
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
