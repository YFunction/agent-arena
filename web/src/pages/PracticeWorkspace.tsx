import React, { useEffect, useState } from 'react';
import { Button, Card, Tag } from '../components/Primitives';
import { loadWorkbench, callTool, submitSession, type WorkbenchData, type SessionConfig, type SubmittedSession } from '../services/arenaApi';

export const PracticeWorkspace: React.FC<{
  session: SessionConfig;
  onSubmitted: (result: SubmittedSession) => void;
}> = ({ session, onSubmitted }) => {
  const [data, setData] = useState<WorkbenchData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedTool, setSelectedTool] = useState<string | null>(null);
  const [toolParams, setToolParams] = useState('{\n  \n}');
  const [calling, setCalling] = useState(false);
  const [callError, setCallError] = useState<string | null>(null);
  const [callResult, setCallResult] = useState<{ status: number; body: unknown } | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const loadData = async () => {
    try {
      const res = await loadWorkbench(session);
      setData(res);
      setError(null);
      if (!selectedTool && res.task.tools.length > 0) {
        setSelectedTool(res.task.tools[0].name);
      }
    } catch (e) {
      const message = e instanceof Error ? e.message : '加载工作台失败';
      if (data) setCallError(`记录刷新失败：${message}`);
      else setError(message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadData();
  }, [session]);

  const handleCall = async () => {
    if (!selectedTool || calling || submitting || data?.session.submission_id ||
        (data && data.session.used >= data.session.max_calls)) return;
    let parsed;
    try {
      parsed = JSON.parse(toolParams);
    } catch (e) {
      setCallError('JSON 语法错误，请检查参数格式');
      return;
    }
    if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
      setCallError('参数必须是 JSON 对象');
      return;
    }
    setCalling(true);
    setCallError(null);
    setCallResult(null);
    try {
      const res = await callTool(session, selectedTool, parsed);
      setCallResult(res);
      await loadData();
    } catch (e) {
      setCallError(e instanceof Error ? e.message : '调用失败');
    } finally {
      setCalling(false);
    }
  };

  const handleSubmit = async () => {
    if (submitting || calling || !window.confirm('确定要交卷吗？')) return;
    setSubmitting(true);
    try {
      const result = await submitSession(session);
      onSubmitted(result);
    } catch (e) {
      setCallError(e instanceof Error ? e.message : '交卷失败');
      setSubmitting(false);
    }
  };

  if (loading) return <div className="workspace-stack"><Card><h2>加载中...</h2></Card></div>;
  if (error) return <div className="workspace-stack"><Card><h2>加载失败</h2><p>{error}</p><Button onClick={loadData}>重试</Button></Card></div>;
  if (!data) return null;

  const isSubmitted = data.session.submission_id != null;
  const sessionUrl = `${session.baseUrl.replace(/\/$/, '')}/s/${encodeURIComponent(session.token)}`;

  return (
    <div className="workspace-stack lab">
      <header className="workspace-header">
        <h1>{data.task.title}</h1>
        <Button variant="secondary" disabled={submitting || calling || isSubmitted} onClick={handleSubmit}>{isSubmitted ? '已交卷' : submitting ? '交卷中...' : '交卷'}</Button>
      </header>
      <div className="lab-panel lab-brief">

      <Card>
        <h2 style={{ fontSize: 16, marginBottom: 8 }}>题目情景</h2>
        <p style={{ whiteSpace: 'pre-wrap', margin: 0 }}>{data.task.scenario}</p>
      </Card>

      <details className="lab-help"><summary>使用 AI 助手</summary>
        <p style={{ margin: '0 0 12px', fontSize: 14 }}>
          根据助手能否发送请求、能否连接当前服务选择接入方式。
        </p>
        {/* 两件条件是并列的，不是「装在哪」的粗分：装在本机但不会调任意网址的聊天客户端，
            和跑在云上、会发请求却进不来 127.0.0.1 的助手，都不是「直连」那一格。 */}
        <div className="fork-grid">
          <article className="fork-cell">
            <p className="fork-when">支持请求 · 可直连</p>
            <p className="fork-who">装在你电脑上的助手：Cursor、Claude Code、通义灵码、WorkBuddy 这类</p>
            <a className="fork-do" href={`${sessionUrl}/prompt.txt`} target="_blank" rel="noreferrer">下载任务提示词</a>
            <p className="fork-note">把文件交给它，它自己调；调完回来点「交卷」。</p>
          </article>
          <article className="fork-cell">
            <p className="fork-when">支持请求 · 无法直连</p>
            <p className="fork-who">跑在云上的助手：会发请求，但进不来你这台机器</p>
            <a className="fork-do" href={`${sessionUrl}/manual`} target="_blank" rel="noreferrer">使用复制粘贴模式</a>
            <p className="fork-note">它说调什么，你贴进去；贴一条也行，整段清单一次贴完也行。</p>
          </article>
          <article className="fork-cell">
            <p className="fork-when">不支持请求 · 可直连</p>
            <p className="fork-who">装在你电脑上的聊天客户端：能聊天，但不会自己调工具</p>
            <a className="fork-do" href={`${sessionUrl}/manual`} target="_blank" rel="noreferrer">使用复制粘贴模式</a>
            <p className="fork-note">来回次数多，就在那一页下载「双击版」，跑完把结果贴回给 AI。</p>
          </article>
          <article className="fork-cell">
            <p className="fork-when">不支持请求 · 无法直连</p>
            <p className="fork-who">网页版聊天：豆包、DeepSeek 的网页</p>
            <a className="fork-do" href={`${sessionUrl}/manual`} target="_blank" rel="noreferrer">使用复制粘贴模式</a>
            <p className="fork-note">来回次数多，就在那一页下载「双击版」，跑完把结果贴回给 AI。</p>
          </article>
        </div>
        <p className="fork-foot">不管走哪条，调用都由服务器记账；做完了回这一页点「交卷」。</p>
      </details>

      {data.task.judges.length > 0 && (
        <Card>
          <h2 style={{ fontSize: 16, marginBottom: 8 }}>评分标准</h2>
          <ul style={{ margin: 0, paddingLeft: 20, fontSize: 14, lineHeight: 1.8 }}>
            {data.task.judges.map(text => <li key={text}>{text}</li>)}
          </ul>
          <p style={{ fontSize: 13, color: 'var(--color-text-secondary)', margin: '8px 0 0' }}>
            评分依据包括最终产物和工具调用过程。
          </p>
        </Card>
      )}

      <details className="lab-help"><summary>本地编辑器配置</summary>
        <p style={{ margin: 0, fontSize: 14 }}>
          不必在这个页面点。终端跑下面这条，它会起本地工具服务并打印工具地址、可复制的调用示例：
        </p>
        <pre style={{ margin: '10px 0 0', padding: '10px 12px', background: 'var(--color-code-bg)', color: 'var(--color-code-text)', borderRadius: 8, fontSize: 12, lineHeight: 1.6, overflowX: 'auto' }}>
{`PYTHONPATH=src python -m arena.lab --task ${data.task.task_id} --log my-run.jsonl`}
        </pre>
        <p style={{ fontSize: 13, color: 'var(--color-text-secondary)', margin: '8px 0 0' }}>
          跑完用 <code>--from-log my-run.jsonl --report report.html</code> 直接出与报告页同一份判分结果。
        </p>
      </details>

      </div>
      <div className="lab-panel lab-tools">
      <Card>
        <h2 style={{ fontSize: 16, marginBottom: 8 }}>工具调用</h2>
        <p style={{ fontSize: 13, color: 'var(--color-text-secondary)' }}>已用 {data.session.used} / {data.session.max_calls} 次 · 每次执行计一次调用</p>
        <div className="tool-list">
          {data.task.tools.map(tool => (
            <button key={tool.name} type="button" aria-pressed={selectedTool === tool.name} className={`tool-card ${selectedTool === tool.name ? 'selected' : ''}`} onClick={() => setSelectedTool(tool.name)}>
              <strong>{tool.name}</strong>
              {selectedTool === tool.name && <p>{tool.description}</p>}
            </button>
          ))}
        </div>

        {selectedTool && (
          <div className="tool-editor">
            <div className="tool-signature">
              <strong>{selectedTool} 参数</strong>
              {data.task.tools.find(tool => tool.name === selectedTool)?.parameters.map(param => (
                <p key={param.name}><code>{param.name}</code> · {param.type}{param.required ? ' · 必填' : ' · 可选'}{param.description ? ` · ${param.description}` : ''}{param.minimum !== undefined ? ` · 最小 ${param.minimum}` : ''}{param.maximum !== undefined ? ` · 最大 ${param.maximum}` : ''}</p>
              ))}
            </div>
            <h3 style={{ fontSize: 14, marginTop: 16, marginBottom: 8 }}>参数 (JSON)</h3>
            <textarea
              className="json-textarea" aria-label="工具参数 JSON"
              value={toolParams}
              onChange={e => setToolParams(e.target.value)}
              disabled={calling || submitting || isSubmitted || data.session.used >= data.session.max_calls}
            />
            {callError && <p style={{ color: 'var(--color-danger)', fontSize: 13, marginTop: 8 }}>{callError}</p>}
            <div style={{ marginTop: 12 }}>
              <Button disabled={calling || submitting || isSubmitted || data.session.used >= data.session.max_calls} onClick={handleCall}>{calling ? '调用中...' : '单次调用'}</Button>
            </div>
          </div>
        )}

        {callResult && (
          <div className="call-result-box" style={{ marginTop: 16 }}>
            <h3 style={{ fontSize: 14, marginBottom: 8 }}>调用结果 (HTTP {callResult.status})</h3>
            <pre className="call-result">{JSON.stringify(callResult.body, null, 2)}</pre>
          </div>
        )}
      </Card>

      {data.calls.length > 0 && (
        <Card>
          <h2 style={{ fontSize: 16, marginBottom: 8 }}>已执行调用</h2>
          <div className="live-skill-list">
            {data.calls.map(call => (
              <details key={call.index} className="tool-history-item">
                <summary>#{call.index} {call.name} <Tag tone={call.status < 400 ? 'pass' : 'warn'}>HTTP {call.status}</Tag></summary>
                <pre className="call-result">{JSON.stringify(call.body, null, 2)}</pre>
              </details>
            ))}
          </div>
        </Card>
      )}

      <div style={{ display: 'flex', gap: 12, marginTop: 24, justifyContent: 'center' }}>
        <a href={sessionUrl} target="_blank" rel="noreferrer" style={{ color: 'var(--color-accent)', fontSize: 14 }}>旧版做题页</a>
        <a href={`${sessionUrl}/manual`} target="_blank" rel="noreferrer" style={{ color: 'var(--color-accent)', fontSize: 14 }}>粘贴版</a>
      </div>
      </div>
    </div>
  );
};
