import React from 'react';
import { Palette } from './Palette';
import type { ScreenRoute } from '../types/arena';
import './ui.css';

interface NavProps {
  onPractice: () => void;
  current: ScreenRoute;
  onNavigate: (route: ScreenRoute) => void;
  mode: 'sample' | 'loading' | 'live' | 'error';
  onOpenSessionModal: () => void;
  onRefresh?: () => void;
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
  onPractice,
  current,
  onNavigate,
  mode,
  onOpenSessionModal,
  onRefresh,
}) => {
  const tabs = mode === 'sample' ? SAMPLE_TABS : BOTTOM_TABS;
  const activeTab =
    current === 'guide' ? null
      : current === 'home' || current === 'catalog' || current === 'report' || current === 'journey' || current === 'reminder'
      ? current
      : current === 'evidence' || current === 'feynman'
      ? 'report'
      : 'journey';
  const activeTabIndex = tabs.findIndex((tab) => tab.id === activeTab);
  const modeLabel = { sample: '离线样例', loading: '连接中', live: '真实会话', error: '连接失败' }[mode];
  const [dark, setDark] = React.useState(() => {
    try { return localStorage.getItem('arena-theme') === 'phosphor'; } catch { return false; }
  });
  React.useLayoutEffect(() => {
    const theme = dark ? 'phosphor' : 'daylight';
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem('arena-theme', theme); } catch { /* private browsing */ }
  }, [dark]);
  const menu = React.useRef<HTMLDetailsElement>(null);
  return (
    <>
      <header className="site-bar">
        <button className="arena-brand" onClick={() => onNavigate('home')}>
          <span className="arena-brand__mark" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="m3 19 9-15 9 15M8 16h8"/></svg>
          </span>Agent Arena
        </button>
        <nav aria-label="主导航">
          {tabs.map(t => <button key={t.id} aria-current={activeTab === t.id ? 'page' : undefined}
            onClick={() => t.id === 'journey' ? onPractice() : onNavigate(t.id)}>{t.label}</button>)}
          <button aria-current={current === 'guide' ? 'page' : undefined} onClick={() => onNavigate('guide')}>新手指南</button>
        </nav>
        <Palette key={String(dark)} dark={dark} />
        <button className="theme-toggle" aria-label={dark ? '浅色模式' : '深色模式'} onClick={() => setDark(!dark)}>{dark ? '☀' : '☾'}</button>
        <details ref={menu} onBlur={e => { if (!e.currentTarget.contains(e.relatedTarget)) e.currentTarget.open = false; }}
          onKeyDown={e => { if (e.key === 'Escape') e.currentTarget.open = false; }}>
          <summary>我的 ▾</summary>
          <div onClick={() => { if (menu.current) menu.current.open = false; }}>
            <button onClick={onOpenSessionModal} title={modeLabel}>切换会话</button>
            {mode === 'live' && <>
              <button onClick={onRefresh}>刷新数据</button>
              <button onClick={() => onNavigate('journey')}>练习选项</button>
              <button onClick={() => onNavigate('workspace')}>当前工作台</button>
              <button aria-current={current === 'guide' ? 'page' : undefined} onClick={() => onNavigate('guide')}>新手指南</button>
              <a href="/password">修改密码</a><a href="/logout">退出登录</a>
            </>}
            <button onClick={() => onNavigate('evidence')}>练习过程</button>
            <button onClick={() => onNavigate('feynman')}>复盘思路</button>
          </div>
        </details>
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
              onClick={() => tab.id === 'journey' ? onPractice() : onNavigate(tab.id)}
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
