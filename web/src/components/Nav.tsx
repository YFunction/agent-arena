import React from 'react';
import type { ScreenRoute } from '../types/arena';
import './ui.css';

interface NavProps {
  current: ScreenRoute;
  onNavigate: (route: ScreenRoute) => void;
  taskLabel: string;
  isLive: boolean;
  onOpenSessionModal: () => void;
}

const BOTTOM_TABS: Array<{ id: ScreenRoute; label: string; icon: string }> = [
  { id: 'home', label: '概览', icon: '◎' },
  { id: 'report', label: '报告', icon: '◫' },
  { id: 'journey', label: '练习', icon: '◈' },
  { id: 'reminder', label: '队列', icon: '◷' },
];

export const Nav: React.FC<NavProps> = ({
  current,
  onNavigate,
  taskLabel,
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
            className={`apple-tag ${isLive ? 'apple-tag--pass' : 'apple-tag--neutral'}`}
            style={{ border: 'none', cursor: 'pointer' }}
            onClick={onOpenSessionModal}
          >
            {taskLabel} · {isLive ? '在线会话' : '离线样例'}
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
              <span aria-hidden="true" style={{ fontSize: 15, lineHeight: 1 }}>{tab.icon}</span>
              <span>{tab.label}</span>
            </button>
          ))}
        </div>
      </nav>
    </>
  );
};
