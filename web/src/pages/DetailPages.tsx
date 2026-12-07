import React, { useState } from 'react';
import { DiffViewer } from '../components/DiffViewer';
import { PracticeCard } from '../components/ExperiencePanels';
import { Button, Card, Tag } from '../components/Primitives';
import type { ArenaBundle } from '../services/arenaApi';
import { fetchAdminTaskQuality, revealHintStep, type SessionConfig, type TaskQuality } from '../services/arenaApi';
import type { ScreenRoute } from '../types/arena';

export const EvidencePage: React.FC<{ bundle: ArenaBundle; onBack: () => void }> = ({ bundle, onBack }) => (
  <div style={{ display: 'grid', gap: 'var(--space-5)', maxWidth: 860, marginInline: 'auto' }}>
    <div className="page-heading">
      <h1 style={{ fontSize: 'var(--text-h1)' }}>证据与调用轨迹</h1>
      <Button variant="secondary" onClick={onBack}>返回报告</Button>
    </div>

    <Card>
      <h2 style={{ fontSize: 'var(--text-h3)', marginBottom: 12 }}>工具调用链（{bundle.report.trace_view.length} 步）</h2>
      <div className="apple-list-group" style={{ boxShadow: 'none' }}>
        {bundle.report.trace_view.map((step) => (
          <div key={step.call_index} className="apple-list-row" style={{ cursor: 'default' }}>
            <div>
              <div style={{ fontWeight: 600, fontFamily: 'var(--font-mono)', fontSize: 'var(--text-small)' }}>
                #{step.call_index} {step.name}
              </div>
              {step.params && <details className="trace-params"><summary>查看参数</summary><pre>{JSON.stringify(step.params, null, 2)}</pre></details>}
            </div>
            <Tag tone={step.status === 'ok' ? 'pass' : 'warn'}>{step.status}</Tag>
          </div>
        ))}
      </div>
    </Card>

    <div style={{ display: 'grid', gap: 12 }}>
      {bundle.report.assertions.map((a) => (
        <Card key={a.id}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
            <h3 style={{ fontSize: 'var(--text-h3)' }}>{a.title}</h3>
            <Tag tone={a.state === 'pass' ? 'pass' : a.state === 'fail' ? 'fail' : a.state === 'blocked' ? 'warn' : 'neutral'}>
              {a.state === 'pass' ? '通过' : a.state === 'fail' ? '未通过' : a.state === 'blocked' ? '受阻' : '未计分'}
            </Tag>
          </div>
          <DiffViewer diffs={a.evidence.extra?.diffs} />
        </Card>
      ))}
    </div>
  </div>
);

export const HintsPage: React.FC<{
  bundle: ArenaBundle;
  session: SessionConfig | null;
  onBack: () => void;
}> = ({ bundle, session, onBack }) => {
  const [revealed, setRevealed] = useState(1);
  const [error, setError] = useState<string | null>(null);

  const handleReveal = async () => {
    setError(null);
    if (session?.token) {
      try {
        await revealHintStep(session, revealed + 1);
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : '领取提示失败');
        return;
      }
    }
    setRevealed((n) => Math.min(bundle.feynman.hints.length, n + 1));
  };

  return (
    <div style={{ display: 'grid', gap: 'var(--space-4)', maxWidth: 760, marginInline: 'auto' }}>
      <div className="page-heading">
        <h1 style={{ fontSize: 'var(--text-h1)' }}>三阶渐进提示</h1>
        <Button variant="secondary" onClick={onBack}>返回工具箱</Button>
      </div>
      {bundle.feynman.hints.slice(0, revealed).map((h) => (
        <Card key={h.key}>
          <Tag tone="neutral">{h.label}</Tag>
          <p style={{ marginTop: 10 }}>{h.lines.join(' ')}</p>
        </Card>
      ))}
      {revealed < bundle.feynman.hints.length && (
        <Button onClick={handleReveal} style={{ width: 'fit-content' }}>解锁下一级提示</Button>
      )}
      {error && <p role="alert" style={{ color: 'var(--color-status-fail)' }}>{error}</p>}
    </div>
  );
};

export const QualityPage: React.FC<{
  taskId: string;
  baseUrl: string;
  onBack: () => void;
}> = ({ taskId, baseUrl, onBack }) => {
  const [adminToken, setAdminToken] = useState('');
  const [metrics, setMetrics] = useState<TaskQuality | null>(null);
  const [error, setError] = useState<string | null>(null);

  const handleQuery = async () => {
    setError(null);
    try {
      const data = await fetchAdminTaskQuality(baseUrl, adminToken, taskId);
      setMetrics(data);
    } catch (e) {
      setError(e instanceof Error ? e.message : '请求失败');
    }
  };

  return (
    <div style={{ display: 'grid', gap: 'var(--space-4)', maxWidth: 760, marginInline: 'auto' }}>
      <div className="page-heading">
        <h1 style={{ fontSize: 'var(--text-h1)' }}>出题质量预览（管理员）</h1>
        <Button variant="secondary" onClick={onBack}>返回</Button>
      </div>
      <Card>
        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
          <input
            className="apple-input"
            style={{ flex: 1, minWidth: 220 }}
            type="password"
            placeholder="输入 X-Admin-Token"
            value={adminToken}
            onChange={(e) => setAdminToken(e.target.value)}
          />
          <Button onClick={handleQuery} disabled={!adminToken.trim()}>查询质量指标</Button>
        </div>
        {error && <p style={{ color: 'var(--color-status-fail)', marginTop: 10, fontSize: 'var(--text-small)' }}>{error}</p>}
      </Card>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(160px, 1fr))', gap: 12 }}>
        {([
          ['当前版本提交', metrics?.submission_count],
          ['全部版本提交', metrics?.total_submission_count],
          ['无法归因项', metrics?.unattributed_pattern_count],
          ['历史申诉', metrics?.appeal_count_all_versions],
        ] as const).map(([label, value]) => (
          <Card key={label}>
            <div style={{ fontSize: 'var(--text-small)', color: 'var(--color-text-secondary)' }}>{label}</div>
            <div style={{ fontSize: 24, fontWeight: 700, marginTop: 8 }}>
              {value ?? '-'}
            </div>
          </Card>
        ))}
      </div>
    </div>
  );
};

export const SimpleFlowPage: React.FC<{
  route: Extract<ScreenRoute, 'training' | 'transfer'>;
  bundle: ArenaBundle;
  onBack: () => void;
}> = ({ route, bundle, onBack }) => (
  <div className="live-stack">
    {route === 'training' ? (
      <PracticeCard title={bundle.training.next.title}>
        <p>{bundle.training.criterion}</p>
        <ul className="arena-practice-asks">
          {bundle.training.next.asks.map((ask) => <li key={ask}>{ask}</li>)}
        </ul>
      </PracticeCard>
    ) : (
      <PracticeCard title="迁移练习">
        <p>用相同的解题思路处理一组新的边界情况。</p>
      </PracticeCard>
    )}
    <div className="live-footer-links"><button type="button" onClick={onBack}>返回首页</button></div>
  </div>
);
