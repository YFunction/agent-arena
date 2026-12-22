import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { DiffViewer } from './components/DiffViewer';
import { AssertionMark } from './components/AssertionMark';
import { ASSERTION_LABEL } from './components/assertionState';
import { VerdictStrip } from './components/VerdictStrip';
import { PracticeCard, ReportSummary, ReviewQueue } from './components/ExperiencePanels';
import { Modal } from './components/Modal';
import { Nav } from './components/Nav';
import { Button, Card } from './components/Primitives';
import { TaskDeck, type TaskDeckCard } from './components/TaskDeck';
import { SAMPLE_FEYNMAN, SAMPLE_REMINDER, SAMPLE_REPORT, SAMPLE_TRAINING } from './data/mockAssets';
import { EvidencePage, HintsPage, SimpleFlowPage } from './pages/DetailPages';
import { ArrowIcon, ChevronIcon, LiveExperience } from './pages/LiveExperience';
import { PracticeWorkspace } from './pages/PracticeWorkspace';
import { CatalogPage, defaultFilters } from './pages/CatalogPage';
import { GuidePage } from './pages/GuidePage';
import './styles/workflows.css';
import { loadLiveSession, ApiError, bootstrapSession, defaultBaseUrl, persistSession, syncSessionUrl, type ArenaBundle, type LiveSessionData, type SessionConfig, type StartedSession, type SubmittedSession } from './services/arenaApi';
import type { ScreenRoute } from './types/arena';

export const App: React.FC = () => {
  const [filters, setFilters] = useState(defaultFilters);
  const [route, setRoute] = useState<ScreenRoute>('home');
  const previousRoute = useRef(route);
  const page = useRef<HTMLElement>(null);
  const [bootstrap] = useState(() => bootstrapSession());
  const [session, setSession] = useState<SessionConfig | null>(bootstrap);
  const [modalOpen, setModalOpen] = useState(false);
  const [draftBaseUrl, setDraftBaseUrl] = useState(bootstrap?.baseUrl ?? defaultBaseUrl());
  const [draftToken, setDraftToken] = useState(bootstrap?.token ?? '');
  const [flash, setFlash] = useState<{ text: string; href: string } | null>(null);
  useEffect(() => {
    if (!flash) return;
    const timer = window.setTimeout(() => setFlash(null), 2600);
    return () => clearTimeout(timer);
  }, [flash]);
  const [notice, setNotice] = useState<string | null>(null);
  const [liveState, setLiveState] = useState<
    | { status: 'loading' }
    | { status: 'ready'; data: LiveSessionData }
    | { status: 'error'; error: string }
  >({ status: 'loading' });
  const [reloadKey, setReloadKey] = useState(0);
  const requestId = useRef(0);
  const lastFocusRefresh = useRef(0);
  const [feynmanNotes, setFeynmanNotes] = useState<Record<string, string>>({});

  const bundle: ArenaBundle = {
    report: SAMPLE_REPORT,
    training: SAMPLE_TRAINING,
    feynman: SAMPLE_FEYNMAN,
    reminder: SAMPLE_REMINDER,
    isLive: false,
  };
  const sampleIssues = bundle.report.assertions.filter((item) => item.state !== 'pass');
  const sampleIssueGroups = (['fail', 'blocked', 'unscored'] as const).map((state) => ({
    state,
    items: sampleIssues.filter((item) => item.state === state),
  })).filter((group) => group.items.length > 0);
  const sampleResult = sampleIssueGroups.map((group) => `${group.items.length} 项${ASSERTION_LABEL[group.state]}`).join('，') || '全部通过';
  const samplePassed = bundle.report.assertions.filter((item) => item.state === 'pass');
  const reminderCards: TaskDeckCard[] = bundle.reminder.today.map((item, index) => ({
    id: index === 0 ? 'today' : `review-${index + 1}`,
    tone: index === 0 ? 'today' : 'review',
    label: index === 0 ? '今天' : index === 1 ? '复习' : `复习 ${index + 1}`,
    status: item.overdue_text,
    title: item.task_title ?? item.skill,
    subtitle: item.skill,
    action: '查看复习',
    onAction: () => setRoute('reminder'),
  }));
  const sampleCards: TaskDeckCard[] = [
    ...reminderCards.slice(0, 1),
    { id: 'past', tone: 'past', label: '上次', metric: `${Math.round(bundle.report.score.ratio * 100)}%`, title: bundle.feynman.task_title, subtitle: sampleResult, action: '查看报告', onAction: () => setRoute('report') },
    ...reminderCards.slice(1),
    { id: 'next', tone: 'next', label: '接下来', title: bundle.training.next.title, action: '查看题目', onAction: () => setRoute('training') },
  ];

  useLayoutEffect(() => {
    if (previousRoute.current === route) return;
    previousRoute.current = route;
    window.scrollTo({ top: 0, behavior: 'instant' });
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    const animation = page.current?.animate(
      [
        { transform: 'translateY(6px)', opacity: .78 },
        { transform: 'translateY(0)', opacity: 1 },
      ],
      { duration: 225, easing: 'cubic-bezier(.2, .72, .3, 1)' },
    );
    return () => animation?.cancel();
  }, [route]);

  useEffect(() => {
    let cancelled = false;
    const currentRequest = ++requestId.current;
    if (!session) return;
    // 同一会话切回窗口时保留当前画面，避免进度卡片闪烁、对话框消失。
    setLiveState(current => current.status === 'ready' ? current : { status: 'loading' });
    loadLiveSession(session)
      .then((data) => {
        if (!cancelled && requestId.current === currentRequest) setLiveState({ status: 'ready', data });
      })
      .catch((err) => {
        if (cancelled || requestId.current !== currentRequest) return;
        if (err instanceof ApiError && err.status === 404) {
          // 典型场景：换了一次性库、或老师作废了链接。留着旧 token 只会每次打开都报错。
          persistSession(null);
          setSession(null);
          setNotice('这个会话已失效（链接已作废或服务端换了库），已回到离线样例。请用老师新发的链接进入。');
          return;
        }
        setLiveState({ status: 'error', error: err instanceof Error ? err.message : '连接失败' });
      });
    return () => {
      cancelled = true;
    };
  }, [session, reloadKey]);

  useEffect(() => {
    persistSession(session);
    syncSessionUrl(session);
  }, [session]);

  useEffect(() => {
    if (!session) return;
    // 做题页在另一个标签页里交卷；回到工作台时自动刷新一次，不需要用户再找刷新按钮。
    const refreshIfVisible = () => {
      if (document.visibilityState !== 'visible') return;
      const now = Date.now();
      if (now - lastFocusRefresh.current < 1500) return;
      lastFocusRefresh.current = now;
      setReloadKey((key) => key + 1);
    };
    const onVisibility = () => {
      if (document.visibilityState === 'visible') refreshIfVisible();
    };
    window.addEventListener('focus', refreshIfVisible);
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      window.removeEventListener('focus', refreshIfVisible);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [session]);

  const openSessionModal = () => {
    setDraftBaseUrl(session?.baseUrl ?? defaultBaseUrl());
    setDraftToken(session?.token ?? '');
    setModalOpen(true);
  };

  const applySession = () => {
    const token = draftToken.trim();
    requestId.current += 1;
    setLiveState({ status: 'loading' });
    setNotice(null);
    setFlash(null);
    setFilters(defaultFilters);
    setRoute('home');
    setFeynmanNotes({});
    setModalOpen(false);
    setSession(token ? { baseUrl: draftBaseUrl.trim() || defaultBaseUrl(), token } : null);
  };

  const useSampleMode = () => {
    requestId.current += 1;
    setDraftToken('');
    setLiveState({ status: 'loading' });
    setSession(null);
    setNotice(null);
    setFlash(null);
    setFilters(defaultFilters);
    setRoute('home');
    setFeynmanNotes({});
    setModalOpen(false);
  };

  const switchSession = (token: string) => {
    setLiveState({ status: 'loading' });
    setSession((current) => current ? { ...current, token } : { baseUrl: defaultBaseUrl(), token });
    setDraftToken(token);
    setRoute('journey');
  };

  const handleStarted = (started: StartedSession) => {
    const submitted = started.state === 'submitted';
    setFlash({
      text: submitted ? '已打开上次交卷的记录' : started.reused ? '已回到原来的练习' : '新练习已准备好',
      href: started.url,
    });
    switchSession(started.session.token);
    setRoute(submitted ? 'report' : 'workspace');
  };

  const handleSubmitted = (result: SubmittedSession) => {
    if (!session) return;
    const currentRequest = ++requestId.current;
    setNotice(null);
    setLiveState((current) => current.status === 'ready' ? {
      status: 'ready',
      data: {
        ...current.data,
        report: result.report,
        practice: { ...current.data.practice, source_submission_id: result.submission_id },
      },
    } : current);
    setRoute('report');
    void loadLiveSession(session).then((data) => {
      if (requestId.current === currentRequest) setLiveState({ status: 'ready', data });
    }).catch((error) => {
      // 交卷响应已经带回报告；后台进度请求失败不能抹掉这份结果。
      console.warn('交卷后刷新进度失败', error);
    });
  };

  const refreshSession = () => {
    requestId.current += 1;
    setLiveState({ status: 'loading' });
    setReloadKey((key) => key + 1);
  };

  return (
    <div className="app-shell">
      <Nav
        current={route}
        onPractice={() => setRoute(session && liveState.status === 'ready' && !liveState.data.report ? 'workspace' : 'journey')}
        onNavigate={setRoute}
        mode={!session ? 'sample' : liveState.status === 'ready' ? 'live' : liveState.status}
        onOpenSessionModal={openSessionModal}
        onRefresh={refreshSession}
      />

      <main ref={page} className="container app-main">
        {flash && <div className="live-flash" role="status">
          <span>{flash.text}</span>
          <button type="button" onClick={() => setFlash(null)} aria-label="关闭提示">×</button>
        </div>}
        {notice && <div className="live-flash live-flash--notice" role="status">
          <span>{notice}</span>
          <button type="button" onClick={() => setNotice(null)} aria-label="关闭提示">×</button>
        </div>}
        {session && liveState.status === 'loading' && route !== 'workspace' && route !== 'catalog' && route !== 'guide' && <Card className="live-state-card"><h1>正在连接会话</h1><p>正在读取当前会话的数据…</p></Card>}
        {session && liveState.status === 'error' && route !== 'workspace' && route !== 'catalog' && route !== 'guide' && <Card className="live-state-card"><h1>连接未完成</h1><p role="alert">{liveState.error}</p><div className="report-actions"><Button onClick={refreshSession}>重试</Button><Button variant="secondary" onClick={openSessionModal}>更换会话</Button></div></Card>}
        {session && liveState.status === 'ready' && route !== 'workspace' && route !== 'catalog' && route !== 'guide' && <LiveExperience key={`${session.baseUrl}:${session.token}`} session={session} data={liveState.data} route={route} onSearch={q => { setFilters({ ...defaultFilters, query: q }); setRoute('catalog'); }} onNavigate={setRoute} onStarted={handleStarted} />}
        {session && route === 'workspace' && <PracticeWorkspace navigate={setRoute} onStarted={handleStarted} key={`${session.baseUrl}:${session.token}`} session={session} onSubmitted={handleSubmitted} />}
        {session && route === 'catalog' && <CatalogPage filters={filters} update={setFilters} key={`${session.baseUrl}:${session.token}`} session={session} onNavigate={setRoute} onStarted={handleStarted} />}
        {route === 'guide' && <GuidePage />}

        {!session && route === 'home' && (
          <div className="live-stack live-dashboard">
            <TaskDeck cards={sampleCards} />
          </div>
        )}

        {!session && route === 'report' && (
          <div className="live-stack phosphor">
            <header className="live-page-header"><h1>报告</h1></header>
            <ReportSummary
              score={`${Math.round(bundle.report.score.ratio * 100)}%`}
              task={bundle.feynman.task_title}
              result={sampleResult}
            />
            <VerdictStrip assertions={bundle.report.assertions} />
            {sampleIssueGroups.map((group) => <section key={group.state} className="live-report-section"><h2>{ASSERTION_LABEL[group.state]}</h2><div className="live-issue-list">
              {group.items.map((item) => <details key={item.id} className="live-issue"><summary><AssertionMark state={item.state} size={20} /><span className="live-issue__title">{item.title}</span><ChevronIcon /></summary>
                <div className="live-issue__detail">{group.state === 'unscored' ? <p>这项缺少可判定的证据，不作错误归因。</p> : <>{item.pattern_notes.map((note) => <p key={note.pattern_id}>{note.text}</p>)}<DiffViewer diffs={item.evidence.extra?.diffs} /></>}</div>
              </details>)}
            </div></section>)}
            {samplePassed.length > 0 && <details className="live-disclosure live-passed"><summary><span>已通过 {samplePassed.length} 项</span><ChevronIcon /></summary><ul>{samplePassed.map((item) => <li key={item.id}>{item.title}</li>)}</ul></details>}
            <div className="live-footer-links"><button type="button" onClick={() => setRoute('evidence')}>查看练习过程 <span aria-hidden="true">→</span></button><button type="button" onClick={() => setRoute('feynman')}>复盘思路 <span aria-hidden="true">→</span></button></div>
          </div>
        )}

        {!session && route === 'journey' && (
          <div className="live-stack">
            <header className="live-page-header"><h1>练习</h1></header>
            <PracticeCard label="下一题" title={bundle.training.next.title}>
              <Button onClick={() => setRoute('training')}>查看题目 <span aria-hidden="true">→</span></Button>
            </PracticeCard>
            {bundle.reminder.today.length > 0 && <button className="live-quiet-row" type="button" onClick={() => setRoute('reminder')}><span>今日复习</span><strong>{bundle.reminder.today.length} 项</strong><ArrowIcon /></button>}
            <details className="live-disclosure live-more"><summary><span>更多方式</span><ChevronIcon /></summary><div className="live-more__items">
              <button type="button" onClick={() => setRoute('hints')}>查看提示 <ArrowIcon /></button>
              <button type="button" onClick={() => setRoute('transfer')}>换题试试 <ArrowIcon /></button>
              <button type="button" onClick={() => setRoute('feynman')}>复盘思路 <ArrowIcon /></button>
            </div></details>
          </div>
        )}

        {/* 题库与工作台要读服务端数据：离线样例下给出可执行的下一步，而不是白屏 */}
        {!session && (route === 'catalog' || route === 'workspace') && (
          <div className="live-stack">
            <header className="live-page-header"><h1>{route === 'catalog' ? '题库' : '接入 Agent'}</h1></header>
            <Card className="live-empty">
              <h2>需要连接真实会话</h2>
              <p>离线样例只有一份固定报告；{route === 'catalog' ? '题库' : '接入 Agent'}要读服务端数据。请用老师发的链接或下面的按钮连接。</p>
              <Button onClick={openSessionModal}>连接会话</Button>
            </Card>
          </div>
        )}

        {!session && route === 'evidence' && <EvidencePage bundle={bundle} onBack={() => setRoute('report')} />}
        {!session && route === 'hints' && <HintsPage bundle={bundle} session={null} onBack={() => setRoute('journey')} />}
        {!session && route === 'reminder' && (
          <div className="live-stack">
            <header className="live-page-header"><h1>复习</h1></header>
            <ReviewQueue tasks={bundle.reminder.today.map((item) => ({
              id: `${item.task_title}-${item.skill}`,
              title: item.task_title,
              due: item.overdue_text,
            }))} />
          </div>
        )}
        {!session && (route === 'training' || route === 'transfer') && (
          <SimpleFlowPage route={route} bundle={bundle} onBack={() => setRoute('home')} />
        )}

        {!session && route === 'feynman' && (
          <div style={{ display: 'grid', gap: 'var(--space-4)', maxWidth: 760, marginInline: 'auto' }}>
            <div className="page-heading">
              <h1 style={{ fontSize: 'var(--text-h1)' }}>费曼复盘</h1>
              <Button variant="secondary" onClick={() => setRoute('report')}>返回报告</Button>
            </div>
            {bundle.feynman.questions.map((q) => (
              <Card key={q.key}>
                <h3 style={{ fontSize: 'var(--text-h3)', marginBottom: 10 }}>{q.text}</h3>
                <textarea
                  className="apple-input"
                  rows={3}
                  placeholder="输入你的复盘思考..."
                  value={feynmanNotes[q.key] ?? ''}
                  onChange={(e) => setFeynmanNotes({ ...feynmanNotes, [q.key]: e.target.value })}
                />
              </Card>
            ))}
          </div>
        )}
      </main>

      <Modal open={modalOpen} title="切换数据模式" onClose={() => setModalOpen(false)}>
        <div style={{ display: 'grid', gap: 12 }}>
          <label style={{ fontSize: 'var(--text-small)', color: 'var(--color-text-secondary)' }}>
            后端服务地址
            <input
              className="apple-input"
              style={{ marginTop: 6 }}
              placeholder={defaultBaseUrl() || '与当前页面同源（留空即可）'}
              value={draftBaseUrl}
              onChange={(e) => setDraftBaseUrl(e.target.value)}
            />
          </label>
          <label style={{ fontSize: 'var(--text-small)', color: 'var(--color-text-secondary)' }}>
            学习者会话 Token（留空则使用离线样例）
            <input
              className="apple-input"
              style={{ marginTop: 6 }}
              placeholder="例如 s_tok_..."
              value={draftToken}
              onChange={(e) => setDraftToken(e.target.value)}
            />
          </label>
          <p style={{ margin: 0, fontSize: 'var(--text-small)', color: 'var(--color-text-secondary)', lineHeight: 1.5 }}>
            直接打开老师发的 <code>/s/…/app</code> 链接会自动连接，不需要在这里粘贴。
            Android 真机把服务地址填成电脑的局域网地址（如 <code>http://192.168.1.20:8080</code>），模拟器可用 <code>http://10.0.2.2:8080</code>。
          </p>
          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10, marginTop: 8 }}>
            <Button variant="secondary" onClick={useSampleMode}>切回离线样例</Button>
            <Button onClick={applySession}>应用</Button>
          </div>
        </div>
      </Modal>
    </div>
  );
};
