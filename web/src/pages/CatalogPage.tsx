import React, { useEffect, useState } from 'react';
import { Button, Card, Tag } from '../components/Primitives';
import { loadCatalog, startCatalogTask, type CatalogData, type SessionConfig, type StartedSession } from '../services/arenaApi';
import type { ScreenRoute } from '../types/arena';

const STATE_LABELS = { new: '新题目', open: '进行中', tried: '已尝试', passed: '已通过' };
const ACTION_LABELS = { new: '开始做', open: '接着做', tried: '再做一遍', passed: '再做一遍' };

export const CatalogPage: React.FC<{
  session: SessionConfig;
  onNavigate: (route: ScreenRoute) => void;
  onStarted: (started: StartedSession) => void;
}> = ({ session, onNavigate, onStarted }) => {
  const [data, setData] = useState<CatalogData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [starting, setStarting] = useState<string | null>(null);

  const loadData = async () => {
    try {
      const res = await loadCatalog(session);
      setData(res);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : '加载题库失败');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadData();
  }, [session]);

  const handleStart = async (taskId: string) => {
    setStarting(taskId);
    try {
      const res = await startCatalogTask(session, taskId);
      onStarted(res);
      onNavigate('workspace');
    } catch (e) {
      alert(e instanceof Error ? e.message : '开始失败');
    } finally {
      setStarting(null);
    }
  };

  if (loading) return <div className="workspace-stack"><Card><h2>加载中...</h2></Card></div>;
  if (error) return <div className="workspace-stack"><Card><h2>加载失败</h2><p>{error}</p><Button onClick={loadData}>重试</Button></Card></div>;
  if (!data) return null;

  return (
    <div className="workspace-stack">
      <header className="live-page-header">
        <h1>完整题库</h1>
      </header>

      <Card>
        <div style={{ display: 'flex', justifyContent: 'space-around', textAlign: 'center' }}>
          <div><strong style={{ fontSize: 24 }}>{data.stats.total}</strong><p style={{ margin: 0, fontSize: 12, color: 'var(--color-text-secondary)' }}>总题目</p></div>
          <div><strong style={{ fontSize: 24 }}>{data.stats.passed}</strong><p style={{ margin: 0, fontSize: 12, color: 'var(--color-text-secondary)' }}>已通过</p></div>
          <div><strong style={{ fontSize: 24 }}>{data.stats.open}</strong><p style={{ margin: 0, fontSize: 12, color: 'var(--color-text-secondary)' }}>进行中</p></div>
        </div>
      </Card>

      {data.sections.map(section => (
        <div key={section.skill_id} className="catalog-section">
          <h2 className="catalog-section__heading">{section.skill}</h2>
          {section.tasks.map(task => (
            <div key={task.task_id} className="task-card">
              <div className="task-info">
                <h3>{task.title}</h3>
                <p>{task.difficulty == null ? '难度 无数据' : `难度 ${task.difficulty}`}{task.family_label ? ` · ${task.family_label}` : ''}</p>
                <div style={{ marginTop: 6 }}>
                  <Tag tone={task.state === 'passed' ? 'pass' : task.state === 'open' ? 'warn' : 'neutral'}>{STATE_LABELS[task.state]}</Tag>
                </div>
              </div>
              <Button variant="secondary" disabled={starting === task.task_id} onClick={() => handleStart(task.task_id)}>
                {starting === task.task_id ? '加载中...' : ACTION_LABELS[task.state]}
              </Button>
            </div>
          ))}
        </div>
      ))}
    </div>
  );
};
