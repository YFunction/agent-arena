import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { DiffViewer } from './components/DiffViewer';
import { PracticeCard, ReportSummary, ReviewQueue } from './components/ExperiencePanels';
import { Modal } from './components/Modal';
import { Nav } from './components/Nav';
import { Button, Card, Tag } from './components/Primitives';
import { TaskDeck, type TaskDeckCard } from './components/TaskDeck';
import { SAMPLE_FEYNMAN, SAMPLE_REMINDER, SAMPLE_REPORT, SAMPLE_TRAINING } from './data/mockAssets';
import { EvidencePage, HintsPage, SimpleFlowPage } from './pages/DetailPages';
import { ArrowIcon, ChevronIcon, LiveExperience } from './pages/LiveExperience';
import { loadLiveSession, type ArenaBundle, type LiveSessionData, type SessionConfig } from './services/arenaApi';
import type { ScreenRoute } from './types/arena';

export const App: React.FC = () => {
  const [route, setRoute] = useState<ScreenRoute>('home');
  const previousRoute = useRef(route);
  const page = useRef<HTMLElement>(null);
  const [session, setSession] = useState<SessionConfig | null>(null);
  const [modalOpen, setModalOpen] = useState(false);
  const [draftBaseUrl, setDraftBaseUrl] = useState('/api');
  const [draftToken, setDraftToken] = useState('');
  const [liveState, setLiveState] = useState<
    | { status: 'loading' }
    | { status: 'ready'; data: LiveSessionData }
    | { status: 'error'; error: string }
  >({ status: 'loading' });
  const [reloadKey, setReloadKey] = useState(0);
  const requestId = useRef(0);
  const [feynmanNotes, setFeynmanNotes] = useState<Record<string, string>>({});

  const bundle: ArenaBundle = {
    report: SAMPLE_REPORT,
    training: SAMPLE_TRAINING,
    feynman: SAMPLE_FEYNMAN,
    reminder: SAMPLE_REMINDER,
    isLive: false,
  };
  const sampleIssues = bundle.report.assertions.filter((item) => item.state !== 'pass');
  const samplePassed = bundle.report.assertions.filter((item) => item.state === 'pass');
  const reminderCards: TaskDeckCard[] = bundle.reminder.today.map((item, index) => ({
    id: index === 0 ? 'today' : `review-${index + 1}`,
    tone: index === 0 ? 'today' : 'review',
    label: index === 0 ? '今天' : index === 1 ? '复习' : `复习 ${index + 1}`,
    status: item.overdue_text,
    title: item.task_title ?? item.skill,
    subtitle: `${item.kind_label} · ${item.skill}`,
    action: '查看复习',
    onAction: () => setRoute('reminder'),
  }));
  const sampleCards: TaskDeckCard[] = [
    ...reminderCards.slice(0, 1),
    { id: 'past', tone: 'past', label: '上次', metric: `${Math.round(bundle.report.score.ratio * 100)}%`, title: bundle.feynman.task_title, subtitle: `${sampleIssues.length} 项未通过`, action: '查看报告', onAction: () => setRoute('report') },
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
        { transform: 'translateY(16px)', opacity: .55 },
        { transform: 'translateY(0)', opacity: 1 },
      ],
      { duration: 320, easing: 'cubic-bezier(.22, 1, .36, 1)' },
    );
    return () => animation?.cancel();
  }, [route]);

  useEffect(() => {
    let cancelled = false;
    const currentRequest = ++requestId.current;
    if (!session) return;
    setLiveState({ status: 'loading' });
    loadLiveSession(session)
      .then((data) => {
        if (!cancelled && requestId.current === currentRequest) setLiveState({ status: 'ready', data });
      })
      .catch((err) => {
        if (!cancelled && requestId.current === currentRequest) setLiveState({ status: 'error', error: err instanceof Error ? err.message : '连接失败' });
      });
    return () => {
      cancelled = true;
    };
  }, [session, reloadKey]);

  const applySession = () => {
    requestId.current += 1;
    setLiveState({ status: 'loading' });
    setSession(draftToken.trim() ? { baseUrl: draftBaseUrl.trim() || '/api', token: draftToken.trim() } : null);
    setRoute('home');
    setFeynmanNotes({});
    setModalOpen(false);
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
        onNavigate={setRoute}
        mode={!session ? 'sample' : liveState.status === 'ready' ? 'live' : liveState.status}
        onOpenSessionModal={() => setModalOpen(true)}
        onRefresh={refreshSession}
      />

      <main ref={page} className="container app-main">
        {session && liveState.status === 'loading' && <Card className="live-state-card"><h1>正在连接会话</h1><p>正在读取当前会话的数据…</p></Card>}
        {session && liveState.status === 'error' && <Card className="live-state-card"><h1>连接未完成</h1><p role="alert">{liveState.error}</p><div className="report-actions"><Button onClick={refreshSession}>重试</Button><Button variant="secondary" onClick={() => setModalOpen(true)}>更换会话</Button></div></Card>}
        {session && liveState.status === 'ready' && <LiveExperience key={`${session.baseUrl}:${session.token}`} session={session} data={liveState.data} route={route} onNavigate={setRoute} onRefresh={refreshSession} />}

        {!session && route === 'home' && (
          <div className="live-stack live-dashboard">
            <TaskDeck cards={sampleCards} />
          </div>
        )}

        {!session && route === 'report' && (
          <div className="live-stack">
            <header className="live-page-header"><h1>报告</h1></header>
            <ReportSummary
              score={`${Math.round(bundle.report.score.ratio * 100)}%`}
              task={bundle.feynman.task_title}
              result={sampleIssues.length ? `${sampleIssues.length} 项未通过` : '全部通过'}
            />
            {sampleIssues.length > 0 && <section className="live-report-section"><h2>未通过</h2><div className="live-issue-list">
              {sampleIssues.map((item) => <details key={item.id} className="live-issue"><summary><span className={`live-state-dot live-state-dot--${item.state}`} aria-hidden="true" /><span className="live-issue__title">{item.title}{item.state !== 'fail' && <small>{item.state === 'blocked' ? '受阻' : '未计分'}</small>}</span><ChevronIcon /></summary>
                <div className="live-issue__detail">{item.pattern_notes.map((note) => <p key={note.pattern_id}>{note.text}</p>)}<DiffViewer diffs={item.evidence.extra?.diffs} /></div>
              </details>)}
            </div></section>}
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
              <h1 style={{ fontSize: 'var(--text-h1)' }}>费曼复盘 · {bundle.feynman.task_title}</h1>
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
          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10, marginTop: 8 }}>
            <Button variant="secondary" onClick={() => { requestId.current += 1; setDraftToken(''); setSession(null); setRoute('home'); setModalOpen(false); }}>
              切回离线样例
            </Button>
            <Button onClick={applySession}>应用</Button>
          </div>
        </div>
      </Modal>
    </div>
  );
};
