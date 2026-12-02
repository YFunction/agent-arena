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
    <div style={{ paddingBottom: 104 }}>
      <Nav
        current={route}
        onNavigate={setRoute}
        taskLabel={bundle.feynman.task_title}
        isLive={bundle.isLive}
        onOpenSessionModal={() => setModalOpen(true)}
      />

      <main className="container" style={{ paddingTop: 'var(--space-6)' }}>
        {syncError && (
          <div style={{ maxWidth: 860, marginInline: 'auto', marginBottom: 16 }}>
            <Tag tone="warn">在线会话同步失败（{syncError}），当前展示离线样例</Tag>
          </div>
        )}

        {route === 'home' && (
          <div style={{ display: 'grid', gap: 'var(--space-5)', maxWidth: 860, marginInline: 'auto' }}>
            <header style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-end', flexWrap: 'wrap', gap: 12 }}>
              <div>
                <p style={{ fontSize: 'var(--text-small)', color: 'var(--color-text-secondary)' }}>自适应诊断与训练闭环</p>
                <h1 style={{ fontSize: 'var(--text-h1)', marginTop: 4 }}>今日概览</h1>
              </div>
              <Button onClick={() => setRoute('training')}>继续下一题</Button>
            </header>

            <Card>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 12 }}>
                <div>
                  <span style={{ fontSize: 'var(--text-small)', color: 'var(--color-text-secondary)' }}>最近一次提交</span>
                  <div style={{ display: 'flex', alignItems: 'baseline', gap: 10, marginTop: 4 }}>
                    <strong style={{ fontSize: 32, letterSpacing: '-0.03em' }}>{bundle.report.score.weighted_sum}</strong>
                    <span style={{ color: 'var(--color-text-secondary)', fontSize: 'var(--text-small)' }}>
                      / {bundle.report.score.total_weight} 分 · 耗时 {(bundle.report.submission.invoke.duration_ms / 1000).toFixed(2)}s
                    </span>
                  </div>
                </div>
                <div style={{ display: 'flex', gap: 8 }}>
                  <Tag tone="pass">通过 {bundle.report.score.by_state.pass}</Tag>
                  <Tag tone="fail">失败 {bundle.report.score.by_state.fail}</Tag>
                </div>
              </div>
            </Card>

            <div>
              <h2 style={{ fontSize: 'var(--text-small)', color: 'var(--color-text-secondary)', marginBottom: 8, paddingInline: 6 }}>
                待处理事项
              </h2>
              <div className="apple-list-group">
                <button type="button" className="apple-list-row" onClick={() => setRoute('report')}>
                  <div>
                    <div style={{ fontWeight: 600 }}>退款订单金额需从净营收中扣除</div>
                    <div style={{ fontSize: 'var(--text-small)', color: 'var(--color-text-secondary)', marginTop: 2 }}>
                      归因：净营收偏差 1,200.00 · 权重 -16
                    </div>
                  </div>
                  <Tag tone="fail">查看 Diff ›</Tag>
                </button>

                <button type="button" className="apple-list-row" onClick={() => setRoute('training')}>
                  <div>
                    <div style={{ fontWeight: 600 }}>{bundle.training.next.title}</div>
                    <div style={{ fontSize: 'var(--text-small)', color: 'var(--color-text-secondary)', marginTop: 2 }}>
                      Level {bundle.training.level}/{bundle.training.levels_total} · {bundle.training.criterion}
                    </div>
                  </div>
                  <Tag tone="neutral">去练习 ›</Tag>
                </button>

                <button type="button" className="apple-list-row" onClick={() => setRoute('reminder')}>
                  <div>
                    <div style={{ fontWeight: 600 }}>{bundle.reminder.headline}</div>
                    <div style={{ fontSize: 'var(--text-small)', color: 'var(--color-text-secondary)', marginTop: 2 }}>
                      {bundle.reminder.today.map((t) => t.task_title).join(' · ')}
                    </div>
                  </div>
                  <Tag tone="warn">到期 {bundle.reminder.due_total} ›</Tag>
                </button>
              </div>
            </div>
          </div>
        )}

        {route === 'report' && (
          <div style={{ display: 'grid', gap: 'var(--space-5)', maxWidth: 860, marginInline: 'auto' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-end', flexWrap: 'wrap', gap: 12 }}>
              <div>
                <Tag tone="pass">加权得分 {bundle.report.score.weighted_sum} / {bundle.report.score.total_weight}</Tag>
                <h1 style={{ fontSize: 'var(--text-h1)', marginTop: 10 }}>诊断报告</h1>
              </div>
              <div style={{ display: 'flex', gap: 10 }}>
                <Button variant="secondary" onClick={() => setRoute('evidence')}>调用轨迹</Button>
                <Button onClick={() => setRoute('feynman')}>费曼复盘</Button>
              </div>
            </div>

            <div style={{ display: 'grid', gap: 12 }}>
              {bundle.report.assertions.map((item) => (
                <Card key={item.id}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
                    <h3 style={{ fontSize: 'var(--text-h3)' }}>{item.title}</h3>
                    <Tag tone={item.state === 'pass' ? 'pass' : 'fail'}>
                      {item.state.toUpperCase()} · {item.weight}
                    </Tag>
                  </div>
                  {item.pattern_notes.map((note) => (
                    <p key={note.pattern_id} style={{ fontSize: 'var(--text-small)', marginTop: 8 }}>
                      {note.text}（{note.hint}）
                    </p>
                  ))}
                  <DiffViewer diffs={item.evidence.extra?.diffs} />
                </Card>
              ))}
            </div>
          </div>
        )}

        {route === 'journey' && (
          <div style={{ display: 'grid', gap: 'var(--space-4)', maxWidth: 860, marginInline: 'auto' }}>
            <h1 style={{ fontSize: 'var(--text-h1)' }}>练习工具箱</h1>
            <div className="apple-list-group">
              {[
                { id: 'training', title: '下一题训练', desc: bundle.training.next.title },
                { id: 'feynman', title: '费曼复盘', desc: '用自述检验概念盲区' },
                { id: 'evidence', title: '证据与轨迹', desc: '断言 Diff 与工具调用链' },
                { id: 'hints', title: '三阶渐进提示', desc: '按需逐层解锁排查线索' },
                { id: 'transfer', title: '迁移变体验证', desc: '未见过变体的泛化检验' },
                { id: 'quality', title: '出题质量预览', desc: '管理员静态检查与判据覆盖' },
              ].map((entry) => (
                <button key={entry.id} type="button" className="apple-list-row" onClick={() => setRoute(entry.id as ScreenRoute)}>
                  <div>
                    <div style={{ fontWeight: 600 }}>{entry.title}</div>
                    <div style={{ fontSize: 'var(--text-small)', color: 'var(--color-text-secondary)', marginTop: 2 }}>{entry.desc}</div>
                  </div>
                  <span style={{ color: 'var(--color-text-tertiary)' }}>›</span>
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
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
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
