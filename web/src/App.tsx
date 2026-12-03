import React, { useEffect, useState } from 'react';
import { DiffViewer } from './components/DiffViewer';
import { Modal } from './components/Modal';
import { Nav } from './components/Nav';
import { Button, Card, Tag } from './components/Primitives';
import { SAMPLE_FEYNMAN, SAMPLE_REMINDER, SAMPLE_REPORT, SAMPLE_TRAINING } from './data/mockAssets';
import { EvidencePage, HintsPage, QualityPage, SimpleFlowPage } from './pages/DetailPages';
import { loadArenaBundle, type ArenaBundle, type SessionConfig } from './services/arenaApi';
import type { ScreenRoute } from './types/arena';

export const App: React.FC = () => {
  const [route, setRoute] = useState<ScreenRoute>('home');
  const [session, setSession] = useState<SessionConfig | null>(null);
  const [modalOpen, setModalOpen] = useState(false);
  const [draftBaseUrl, setDraftBaseUrl] = useState('/api');
  const [draftToken, setDraftToken] = useState('');
  const [syncError, setSyncError] = useState<string | null>(null);
  const [feynmanNotes, setFeynmanNotes] = useState<Record<string, string>>({});

  const [bundle, setBundle] = useState<ArenaBundle>({
    report: SAMPLE_REPORT,
    training: SAMPLE_TRAINING,
    feynman: SAMPLE_FEYNMAN,
    reminder: SAMPLE_REMINDER,
    isLive: false,
  });

  useEffect(() => {
    let cancelled = false;
    loadArenaBundle(session)
      .then((res) => {
        if (!cancelled) {
          setBundle(res);
          setSyncError(null);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setSyncError(err instanceof Error ? err.message : '连接失败，已保留离线样例');
        }
      });
    return () => {
      cancelled = true;
    };
  }, [session]);

  const applySession = () => {
    setSession(draftToken.trim() ? { baseUrl: draftBaseUrl, token: draftToken.trim() } : null);
    setModalOpen(false);
  };

  return (
    <div className="app-shell">
      <Nav
        current={route}
        onNavigate={setRoute}
        isLive={bundle.isLive}
        onOpenSessionModal={() => setModalOpen(true)}
      />

      <main className="container app-main">
        {syncError && (
          <div style={{ maxWidth: 860, marginInline: 'auto', marginBottom: 16 }}>
            <Tag tone="warn">在线会话同步失败（{syncError}），当前展示离线样例</Tag>
          </div>
        )}

        {route === 'home' && (
          <div style={{ display: 'grid', gap: 'var(--space-5)', maxWidth: 860, marginInline: 'auto' }}>
            <header className="page-heading">
              <h1 style={{ fontSize: 'var(--text-h1)' }}>今日概览</h1>
              <Button onClick={() => setRoute('training')}>继续下一题</Button>
            </header>

            <Card className="overview-score">
              <span className="overview-score__label">最近得分</span>
              <div className="overview-score__value">
                <strong>{bundle.report.score.weighted_sum}</strong>
                <span>/ {bundle.report.score.total_weight}</span>
              </div>
            </Card>

            <div>
              <h2 className="section-label">待处理事项</h2>
              <div className="apple-list-group">
                <button type="button" className="apple-list-row" onClick={() => setRoute('report')}>
                  <span className="apple-list-row__title">{bundle.report.assertions.find((item) => item.state === 'fail')?.title ?? '查看诊断报告'}</span>
                  <span className="apple-list-row__chevron" aria-hidden="true">›</span>
                </button>

                <button type="button" className="apple-list-row" onClick={() => setRoute('training')}>
                  <span className="apple-list-row__title">{bundle.training.next.title}</span>
                  <span className="apple-list-row__chevron" aria-hidden="true">›</span>
                </button>

                <button type="button" className="apple-list-row" onClick={() => setRoute('reminder')}>
                  <span className="apple-list-row__title">{bundle.reminder.headline}</span>
                  <span className="apple-list-row__chevron" aria-hidden="true">›</span>
                </button>
              </div>
            </div>
          </div>
        )}

        {route === 'report' && (
          <div style={{ display: 'grid', gap: 'var(--space-5)', maxWidth: 860, marginInline: 'auto' }}>
            <div className="page-heading">
              <div className="report-title">
                <h1 style={{ fontSize: 'var(--text-h1)' }}>诊断报告</h1>
                <span>{bundle.report.score.weighted_sum} / {bundle.report.score.total_weight}</span>
              </div>
              <div className="report-actions">
                <Button variant="secondary" onClick={() => setRoute('evidence')}>调用轨迹</Button>
                <Button onClick={() => setRoute('feynman')}>费曼复盘</Button>
              </div>
            </div>

            <div style={{ display: 'grid', gap: 12 }}>
              {bundle.report.assertions.map((item) => {
                const summary = (
                  <>
                    <h3>{item.title}</h3>
                    <Tag tone={item.state === 'pass' ? 'pass' : 'fail'}>{item.state === 'pass' ? '通过' : '需改进'}</Tag>
                  </>
                );
                return <Card key={item.id} className="report-card">
                  {item.state === 'pass' ? (
                    <div className="report-card__summary">{summary}</div>
                  ) : (
                    <details>
                      <summary className="report-card__summary">{summary}<span className="report-card__chevron" aria-hidden="true">⌄</span></summary>
                      <div className="report-card__body">
                        {item.pattern_notes.map((note) => <p key={note.pattern_id}>{note.text}</p>)}
                        <DiffViewer diffs={item.evidence.extra?.diffs} />
                      </div>
                    </details>
                  )}
                </Card>
              })}
            </div>
          </div>
        )}

        {route === 'journey' && (
          <div style={{ display: 'grid', gap: 'var(--space-4)', maxWidth: 860, marginInline: 'auto' }}>
            <h1 style={{ fontSize: 'var(--text-h1)' }}>练习工具箱</h1>
            <div className="apple-list-group">
              {[
                { id: 'training', title: '下一题训练' },
                { id: 'feynman', title: '费曼复盘' },
                { id: 'evidence', title: '证据与轨迹' },
                { id: 'hints', title: '渐进提示' },
                { id: 'transfer', title: '迁移验证' },
                { id: 'quality', title: '出题质量' },
              ].map((entry) => (
                <button key={entry.id} type="button" className="apple-list-row" onClick={() => setRoute(entry.id as ScreenRoute)}>
                  <span className="apple-list-row__title">{entry.title}</span>
                  <span className="apple-list-row__chevron" aria-hidden="true">›</span>
                </button>
              ))}
            </div>
          </div>
        )}

        {route === 'evidence' && <EvidencePage bundle={bundle} onBack={() => setRoute('report')} />}
        {route === 'hints' && <HintsPage bundle={bundle} session={bundle.isLive ? session : null} onBack={() => setRoute('journey')} />}
        {route === 'quality' && <QualityPage taskId={bundle.report.submission.task_id} baseUrl={draftBaseUrl} onBack={() => setRoute('journey')} />}
        {(route === 'training' || route === 'reminder' || route === 'transfer') && (
          <SimpleFlowPage route={route} bundle={bundle} onBack={() => setRoute('home')} />
        )}

        {route === 'feynman' && (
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
            <Button variant="secondary" onClick={() => { setDraftToken(''); setSession(null); setModalOpen(false); }}>
              切回离线样例
            </Button>
            <Button onClick={applySession}>应用</Button>
          </div>
        </div>
      </Modal>
    </div>
  );
};
