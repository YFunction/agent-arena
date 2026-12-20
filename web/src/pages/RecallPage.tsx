import React, { useEffect, useState } from 'react';
import { Button, Card } from '../components/Primitives';
import { loadRecall, saveRecall, type RecallData, type SessionConfig, ApiError } from '../services/arenaApi';

export const RecallPage: React.FC<{
  session: SessionConfig;
  onBack: () => void;
}> = ({ session, onBack }) => {
  const [state, setState] = useState<
    | { status: 'loading' }
    | { status: 'error'; error: string }
    | { status: 'ready'; data: RecallData }
  >({ status: 'loading' });
  const [text, setText] = useState('');
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saveSuccess, setSaveSuccess] = useState(false);

  useEffect(() => {
    let cancelled = false;
    loadRecall(session)
      .then((data) => {
        if (cancelled) return;
        setState({ status: 'ready', data });
        if (data.recall) setText(data.recall.text);
      })
      .catch((err) => {
        if (cancelled) return;
        if (err instanceof ApiError && err.status === 409) {
          setState({ status: 'error', error: '请先完成并提交当前题目，再来复盘。' });
        } else {
          setState({ status: 'error', error: err instanceof Error ? err.message : '加载失败' });
        }
      });
    return () => { cancelled = true; };
  }, [session]);

  const handleSave = async () => {
    if (state.status !== 'ready') return;
    setSaving(true);
    setSaveError(null);
    setSaveSuccess(false);
    try {
      const res = await saveRecall(session, text);
      setState({ status: 'ready', data: { ...state.data, recall: res.recall } });
      setSaveSuccess(true);
      setTimeout(() => setSaveSuccess(false), 3000);
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : '保存失败');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="live-stack">
      <header className="live-page-header">
        <h1>复盘思路</h1>
        <Button variant="secondary" onClick={onBack}>返回</Button>
      </header>
      
      {state.status === 'loading' && <Card className="live-empty"><h2>正在读取...</h2></Card>}
      
      {state.status === 'error' && (
        <Card className="live-empty">
          <h2>无法复盘</h2>
          <p>{state.error}</p>
        </Card>
      )}
      
      {state.status === 'ready' && (
        <>
          <Card>
            <p style={{ color: 'var(--color-text-secondary)', marginBottom: '16px', fontSize: '14px' }}>
              请回想刚才的解题过程。这一步仅用于记录你的思考，<strong>不打分、不影响掌握度</strong>。
            </p>
            <div style={{ display: 'grid', gap: '12px' }}>
              {state.data.questions.map((q, i) => (
                <div key={q.key}>
                  <h3 style={{ fontSize: '15px', margin: 0 }}>{i + 1}. {q.text}</h3>
                </div>
              ))}
            </div>
          </Card>
          
          <Card>
            <textarea
              className="apple-input"
              style={{ width: '100%', minHeight: '160px', padding: '12px', resize: 'vertical', boxSizing: 'border-box', fontFamily: 'inherit' }}
              placeholder="在这里写下你的复盘..."
              value={text}
              onChange={(e) => setText(e.target.value)}
              disabled={saving}
            />
            {saveError && <p role="alert" className="live-feedback live-feedback--error" style={{ marginTop: '12px', marginBottom: 0 }}>{saveError}</p>}
            {saveSuccess && <p role="status" style={{ color: 'var(--color-success)', marginTop: '12px', marginBottom: 0, fontSize: '14px' }}>保存成功！</p>}
            <div style={{ marginTop: '16px', display: 'flex', justifyContent: 'flex-end' }}>
              <Button onClick={handleSave} disabled={saving || !text.trim()}>
                {saving ? '保存中...' : '保存复盘'}
              </Button>
            </div>
          </Card>
        </>
      )}
    </div>
  );
};
