import React, { useEffect, useRef, useState } from 'react';
import { Button, Card, Tag } from '../components/Primitives';
import {
  ApiError,
  loadWorkbench,
  loadAgentManifest,
  loadAgentStatus,
  callTool,
  submitSession,
  type WorkbenchData,
  type SessionConfig,
  type SubmittedSession,
  type AgentStatus,
} from '../services/arenaApi';

interface DiagItem {
  ok: boolean;
  label: string;
  detail: string;
}

async function copyText(value: string): Promise<boolean> {
  // 线上是 HTTP（非安全上下文），navigator.clipboard 不可用，必须保留选区兜底。
  if (navigator.clipboard && window.isSecureContext) {
    try {
      await navigator.clipboard.writeText(value);
      return true;
    } catch {
      // 落到下面的兜底
    }
  }
  const area = document.createElement('textarea');
  area.value = value;
  area.setAttribute('readonly', '');
  area.style.position = 'fixed';
  area.style.opacity = '0';
  document.body.appendChild(area);
  area.select();
  let ok = false;
  try {
    ok = document.execCommand('copy');
  } catch {
    ok = false;
  }
  document.body.removeChild(area);
  return ok;
}

function maskToken(token: string): string {
  if (token.length <= 10) return '••••••';
  return `${token.slice(0, 4)}…${token.slice(-4)}`;
}

function agentBaseOf(session: SessionConfig): string {
  const raw = (session.baseUrl || '').replace(/\/$/, '');
  if (/^https?:\/\//i.test(raw)) return raw;
  if (raw.startsWith('/')) return `${window.location.origin}${raw}`;
  return raw || window.location.origin;
}

function formatTaskForCopy(
  task: WorkbenchData['task'],
  ctx: { base: string; token: string; used: number; maxCalls: number },
): string {
  const lines: string[] = [
    `# ${task.title}（${task.task_id}）`,
    '',
    task.scenario.trim(),
    '',
    '## 接入信息',
    `接口地址：${ctx.base}`,
    `会话令牌：${ctx.token}`,
    `鉴权头：Authorization: Bearer ${ctx.token}`,
    '端点：',
    `- GET  ${ctx.base}/agent/manifest  （题面、工具 schema、调用上限）`,
    `- POST ${ctx.base}/agent/tools/<name>  （调工具；非 2xx 原样返回，平台不自动重试）`,
    `- GET  ${ctx.base}/agent/status  （已用次数、产物 sha256）`,
    `调用上限：${ctx.maxCalls} 次（已用 ${ctx.used} 次）`,
    '产物：通过 write_report 写入题面要求的路径；完成后由本人在做题页点「交卷」。',
    '',
    '## 工具',
  ];
  task.tools.forEach((tool, index) => {
    lines.push('', `${index + 1}. ${tool.name}${tool.description ? ` — ${tool.description}` : ''}`);
    if (tool.parameters.length > 0) {
      lines.push('   参数：');
      for (const param of tool.parameters) {
        const flags = [param.type, param.required ? '必填' : '可选'];
        if (param.minimum !== undefined) flags.push(`最小 ${param.minimum}`);
        if (param.maximum !== undefined) flags.push(`最大 ${param.maximum}`);
        lines.push(`   - ${param.name}（${flags.join('，')}）${param.description ? `：${param.description}` : ''}`);
      }
    }
  });
  lines.push(
    '',
    '## 最小 Agent 骨架（Python）',
    '```python',
    'from sdk import ArenaAgentClient',
    '',
    `client = ArenaAgentClient("${ctx.base}", token="${ctx.token}")`,
    'manifest = client.manifest()                    # 题面、工具 schema、调用上限',
    'status, body = client.call_tool("工具名", {})   # 非 2xx 原样返回',
    'status, body = client.upload_artifact("/workspace/report.json", content)',
    'print(client.status())                          # 已用次数、产物 sha256',
    '```',
  );
  if (task.judges.length > 0) {
    lines.push('', '## 判分会看', ...task.judges.map((item) => `- ${item}`));
  }
  return lines.join('\n');
}

export const PracticeWorkspace: React.FC<{
  session: SessionConfig;
  onSubmitted: (result: SubmittedSession) => void;
}> = ({ session, onSubmitted }) => {
  const [data, setData] = useState<WorkbenchData | null>(null);
  const [status, setStatus] = useState<AgentStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedTool, setSelectedTool] = useState<string | null>(null);
  const [toolParams, setToolParams] = useState('{\n  \n}');
  const [calling, setCalling] = useState(false);
  const [callError, setCallError] = useState<string | null>(null);
  const [callResult, setCallResult] = useState<{ status: number; body: unknown } | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [copied, setCopied] = useState<string | null>(null);
  const [revealed, setRevealed] = useState(false);
  const [diag, setDiag] = useState<{ checking: boolean; items: DiagItem[] }>({ checking: false, items: [] });
  const copyTimer = useRef<number | null>(null);

  const token = session.token.trim();
  const agentBase = agentBaseOf(session);
  const sessionUrl = `${session.baseUrl.replace(/\/$/, '')}/s/${encodeURIComponent(token)}`;

  const refresh = async (showLoadError: boolean): Promise<void> => {
    try {
      const [workbench, agentStatus] = await Promise.all([
        loadWorkbench(session),
        loadAgentStatus(session).catch(() => null),
      ]);
      setData(workbench);
      if (agentStatus) setStatus(agentStatus);
      setError(null);
      setSelectedTool((current) => current ?? workbench.task.tools[0]?.name ?? null);
    } catch (e) {
      const message = e instanceof Error ? e.message : '加载工作台失败';
      if (showLoadError) setError(message);
      else setCallError((current) => current ?? `记录刷新失败：${message}`);
    } finally {
      if (showLoadError) setLoading(false);
    }
  };

  // 外部 Agent 在另一个终端里调工具：页面每 4 秒静默拉一次账本，调用记录自己长出来。
  useEffect(() => {
    void refresh(true);
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void refresh(false);
    }, 4000);
    return () => window.clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [session]);

  useEffect(() => () => {
    if (copyTimer.current) window.clearTimeout(copyTimer.current);
  }, []);

  const handleCopy = async (key: string, value: string) => {
    const ok = await copyText(value);
    if (!ok) return;
    setCopied(key);
    if (copyTimer.current) window.clearTimeout(copyTimer.current);
    copyTimer.current = window.setTimeout(() => setCopied(null), 1800);
  };

  const runDiagnose = async () => {
    if (diag.checking || !data) return;
    setDiag({ checking: true, items: [] });
    try {
      const [manifest, agentStatus] = await Promise.all([
        loadAgentManifest(session),
        loadAgentStatus(session),
      ]);
      const contractOk = manifest.contract_version === 'arena-agent-1';
      const taskOk = manifest.task.task_id === data.task.task_id;
      const tools = Array.isArray(manifest.tools) ? manifest.tools : [];
      const toolsOk = tools.length > 0 && tools.length === data.task.tools.length;
      const items: DiagItem[] = [
        { ok: true, label: '鉴权', detail: 'Bearer 令牌通过' },
        {
          ok: contractOk,
          label: '契约',
          detail: contractOk ? 'arena-agent-1' : `版本不符：${manifest.contract_version}`,
        },
        {
          ok: taskOk,
          label: '题目',
          detail: taskOk
            ? `${manifest.task.task_id} · 版本 ${manifest.task.task_version ?? '未标注'}`
            : `契约是 ${manifest.task.task_id}，当前会话是 ${data.task.task_id}`,
        },
        {
          ok: toolsOk,
          label: '工具 schema',
          detail: `${tools.length} 个工具 · 调用上限 ${manifest.limits.max_calls} 次`,
        },
        {
          ok: agentStatus.used <= agentStatus.max_calls,
          label: '账本',
          detail: `已用 ${agentStatus.used} / ${agentStatus.max_calls} 次 · 错误 ${agentStatus.errors_recorded} 次 · 产物 ${agentStatus.artifacts.length} 个`,
        },
      ];
      setStatus(agentStatus);
      setDiag({ checking: false, items });
    } catch (e) {
      const message = e instanceof Error ? e.message : '连接检查失败';
      const detail = e instanceof ApiError ? `${message}（HTTP ${e.status}）` : message;
      setDiag({ checking: false, items: [{ ok: false, label: '鉴权', detail }] });
    }
  };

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
      await refresh(false);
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
  if (error) return <div className="workspace-stack"><Card><h2>加载失败</h2><p>{error}</p><Button onClick={() => { setLoading(true); void refresh(true); }}>重试</Button></Card></div>;
  if (!data) return null;

  const isSubmitted = data.session.submission_id != null;
  const used = status?.used ?? data.session.used;
  const maxCalls = status?.max_calls ?? data.session.max_calls;
  const artifacts = status?.artifacts ?? [];
  const configBlock = `ARENA_BASE_URL=${agentBase}\nARENA_TOKEN=${token}`;
  const skeletonDisplay = `from sdk import ArenaAgentClient

client = ArenaAgentClient("${agentBase}", token="<会话令牌>")
manifest = client.manifest()                    # 题面、工具 schema、调用上限
status, body = client.call_tool("工具名", {})   # 非 2xx 原样返回
status, body = client.upload_artifact("/workspace/report.json", content)
print(client.status())                          # 已用次数、产物 sha256`;
  const skeletonCopy = skeletonDisplay.replace('<会话令牌>', token);
  const taskText = formatTaskForCopy(data.task, { base: agentBase, token, used, maxCalls });

  return (
    <div className="workspace-stack">
      <header className="workspace-header">
        <h1>{data.task.title}</h1>
        <Button disabled={submitting || calling || isSubmitted} onClick={handleSubmit}>
          {isSubmitted ? '已交卷' : submitting ? '交卷中...' : '交卷'}
        </Button>
      </header>

      <Card>
        <div className="agent-head">
          <h2 className="ws-card-title">题目情景</h2>
          <button type="button" className="agent-copy" onClick={() => handleCopy('task', taskText)}>
            {copied === 'task' ? '已复制全部' : '复制全部信息'}
          </button>
        </div>
        <p style={{ whiteSpace: 'pre-wrap', margin: 0 }}>{data.task.scenario}</p>
      </Card>

      <Card>
        <div className="agent-head">
          <h2 className="ws-card-title">接入你的 Agent</h2>
          <Button variant="secondary" disabled={diag.checking} onClick={runDiagnose}>
            {diag.checking ? '检查中...' : '检查连接'}
          </Button>
        </div>
        <p className="agent-lead">用你自己的 Agent 调下面的接口；每次调用由服务端记账，完成后回到这里点「交卷」。</p>

        <div className="agent-kv">
          <div className="agent-kv__row">
            <span className="agent-kv__label">接口地址</span>
            <code className="agent-kv__value">{agentBase}</code>
            <span className="agent-kv__actions">
              <button type="button" className="agent-copy" onClick={() => handleCopy('base', agentBase)}>
                {copied === 'base' ? '已复制' : '复制'}
              </button>
            </span>
          </div>
          <div className="agent-kv__row">
            <span className="agent-kv__label">会话令牌</span>
            <code className="agent-kv__value">{revealed ? token : maskToken(token)}</code>
            <span className="agent-kv__actions">
              <button type="button" className="agent-copy" onClick={() => setRevealed((v) => !v)}>
                {revealed ? '隐藏' : '显示'}
              </button>
              <button type="button" className="agent-copy" onClick={() => handleCopy('token', token)}>
                {copied === 'token' ? '已复制' : '复制'}
              </button>
            </span>
          </div>
        </div>

        <ul className="agent-endpoints">
          <li><code>GET /agent/manifest</code><span>题面、工具 schema、上限</span></li>
          <li><code>POST /agent/tools/&lt;name&gt;</code><span>调工具，状态码原样返回</span></li>
          <li><code>GET /agent/status</code><span>已用次数、产物 sha256</span></li>
        </ul>
        <p className="agent-auth-note">鉴权头：<code>Authorization: Bearer &lt;会话令牌&gt;</code></p>

        <div className="agent-actions">
          <Button variant="secondary" onClick={() => handleCopy('config', configBlock)}>
            {copied === 'config' ? '已复制' : '复制接入配置（环境变量）'}
          </Button>
        </div>

        {diag.items.length > 0 && (
          <ul className="agent-diag" aria-live="polite">
            {diag.items.map((item) => (
              <li key={item.label} className={`agent-diag__item ${item.ok ? 'is-ok' : 'is-fail'}`}>
                <span className="agent-diag__mark" aria-hidden="true">{item.ok ? '✓' : '✕'}</span>
                <strong>{item.label}</strong>
                <span>{item.detail}</span>
              </li>
            ))}
          </ul>
        )}
      </Card>

      <Card>
        <div className="agent-head">
          <h2 className="ws-card-title">最小 Agent 骨架（Python）</h2>
          <button type="button" className="agent-copy" onClick={() => handleCopy('skeleton', skeletonCopy)}>
            {copied === 'skeleton' ? '已复制' : '复制（含令牌）'}
          </button>
        </div>
        <pre className="agent-code">{skeletonDisplay}</pre>
        <p className="agent-hint">薄客户端在 <code>sdk/arena_agent_client.py</code>，也可按 manifest 自己实现。分页、重试与参数推导由你的 Agent 决定。</p>
      </Card>

      {data.task.judges.length > 0 && (
        <Card>
          <h2 className="ws-card-title">判分会看这几条</h2>
          <ul style={{ margin: 0, paddingLeft: 20, fontSize: 14, lineHeight: 1.8 }}>
            {data.task.judges.map(text => <li key={text}>{text}</li>)}
          </ul>
        </Card>
      )}

      <Card>
        <div className="agent-head">
          <h2 className="ws-card-title">实时调用记录</h2>
          <span className="agent-usage">
            已用 {used} / {maxCalls} 次{status && status.errors_recorded > 0 ? ` · 错误 ${status.errors_recorded} 次` : ''}
          </span>
        </div>

        {artifacts.length > 0 && (
          <div className="agent-artifacts">
            {artifacts.map((artifact) => (
              <div key={artifact.path} className="agent-artifact">
                <span className="agent-artifact__path">{artifact.path}</span>
                <span>{artifact.bytes} B</span>
                <code title={artifact.sha256}>sha256 {artifact.sha256.slice(0, 16)}…</code>
                <button type="button" className="agent-copy" onClick={() => handleCopy(`sha-${artifact.path}`, artifact.sha256)}>
                  {copied === `sha-${artifact.path}` ? '已复制' : '复制哈希'}
                </button>
              </div>
            ))}
          </div>
        )}

        {data.calls.length === 0 ? (
          <p className="agent-empty">还没有调用记录。</p>
        ) : (
          <div className="live-skill-list">
            {data.calls.map(call => (
              <details key={call.index} className="tool-history-item">
                <summary>#{call.index} {call.name} <Tag tone={call.status < 400 ? 'pass' : 'warn'}>HTTP {call.status}</Tag></summary>
                <pre className="call-result">{JSON.stringify(call.body, null, 2)}</pre>
              </details>
            ))}
          </div>
        )}

        <details className="agent-fold">
          <summary>手动调工具（排查用）</summary>
          <div className="tool-list">
            {data.task.tools.map(tool => (
              <button key={tool.name} type="button" aria-pressed={selectedTool === tool.name} className={`tool-card ${selectedTool === tool.name ? 'selected' : ''}`} onClick={() => setSelectedTool(tool.name)}>
                <strong>{tool.name}</strong>
                <p>{tool.description}</p>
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
                className="json-textarea"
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
        </details>
      </Card>

      <Card>
        <details className="agent-fold">
          <summary>兼容入口：现成 AI 助手 / 粘贴版 / 旧版做题页</summary>
          <div className="agent-compat">
            <p>
              不想写 Agent，也可以让现成助手代做：本机助手用「给 AI 的说明」，
              网页聊天或不会发请求的用「粘贴版」。调用同样记账，完成后回这里交卷。
            </p>
            <div className="agent-compat__links">
              <a href={`${sessionUrl}/prompt.txt`} target="_blank" rel="noreferrer">给 AI 的说明（prompt.txt）</a>
              <a href={`${sessionUrl}/manual`} target="_blank" rel="noreferrer">粘贴版</a>
              <a href={sessionUrl} target="_blank" rel="noreferrer">旧版做题页</a>
            </div>
          </div>
        </details>
      </Card>
    </div>
  );
};
