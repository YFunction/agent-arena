import React, { useEffect, useRef, useState } from 'react';
import { Button, Card, Tag } from '../components/Primitives';
import { TaskTitle } from '../components/TaskTitle';
import type { ScreenRoute } from '../types/arena';
import { ApiError, loadAgentManifest, loadAgentStatus, type AgentStatus, loadCatalog, startCatalogTask, type StartedSession, loadWorkbench, callTool, submitSession, type WorkbenchData, type SessionConfig, type SubmittedSession } from '../services/arenaApi';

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

type Tool = WorkbenchData['task']['tools'][number];

function objectOf(text: string): Record<string, unknown> {
  const value = JSON.parse(text);
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('参数必须是 JSON 对象');
  return value;
}

function valuesOf(tool: Tool, fields: Record<string, string>, partial = false) {
  const result: Record<string, unknown> = Object.create(null);
  for (const p of tool.parameters) {
    const input = fields[p.name];
    if (!input) {
      if (p.required && !partial) throw new Error('请填写 ' + p.name);
      continue;
    }
    if (['integer','number','float','int'].includes(p.type)) {
      const n = Number(input);
      if (!input.trim() || !Number.isFinite(n) || (['integer','int'].includes(p.type) && !Number.isInteger(n))
        || (p.minimum != null && n < p.minimum) || (p.maximum != null && n > p.maximum))
        throw new Error(p.name + ' 的类型或取值范围有误');
      result[p.name] = n;
    } else if (['array','object','boolean'].includes(p.type)) {
      const v = JSON.parse(input);
      if ((Array.isArray(v) ? 'array' : typeof v) !== p.type || v === null) throw new Error(p.name + ' 类型有误');
      result[p.name] = v;
    } else result[p.name] = input;
  }
  return result;
}

function JsonEditor({ text, edit, disabled }: { text: string; edit: (s: string) => void; disabled: boolean }) {
  const mirror = React.useRef<HTMLPreElement>(null);
  const parts = text.split(/("(?:\\.|[^"\\])*"\s*:|"(?:\\.|[^"\\])*"|-?\d+(?:\.\d+)?(?:[Ee][+-]?\d+)?|\b(?:true|false|null)\b)/g);
  return <div className="json-source">
    <pre ref={mirror} aria-hidden="true">{parts.map((part, i) => i % 2
      ? <span key={i} className={part.endsWith(':') ? 'json-key' : part.startsWith('"') ? 'json-string' : 'json-value'}>{part}</span>
      : part)}{'\n'}</pre>
    <textarea spellCheck={false} wrap="off" aria-label="工具参数 JSON" value={text} disabled={disabled}
      onScroll={e => mirror.current?.scrollTo(e.currentTarget.scrollLeft, e.currentTarget.scrollTop)}
      onChange={e => edit(e.target.value)}/>
  </div>;
}

function CopyValue({ value }: { value: unknown }) {
  const [message, setMessage] = useState('');
  return <button title="复制字段值" onClick={async () => {
    try {
      await navigator.clipboard.writeText(typeof value === 'string' ? value : JSON.stringify(value));
      setMessage('已复制');
    } catch { setMessage('请手动复制'); }
  }}><code>{JSON.stringify(value)}</code> {message}</button>;
}

function ResultTree({ value, depth = 0 }: { value: unknown; depth?: number }) {
  if (value === null || typeof value !== 'object' || depth > 12)
    return <CopyValue value={value}/>;
  const entries = Object.entries(value);
  return <details open={depth < 2}><summary>{Array.isArray(value) ? '数组' : '对象'}（{entries.length}）</summary>
    {entries.map(([name, child]) => <div key={name}><b>{name}</b> <ResultTree value={child} depth={depth + 1}/></div>)}
  </details>;
}

// 只对扁平记录提供表格，嵌套结构和非列表字段仍能从原文、树形视图读取。
function recordsOf(body: unknown) {
  if (!body || typeof body !== 'object') return;
  for (const [key, rows] of Object.entries(body)) {
    if (!Array.isArray(rows) || !rows.length || rows.length > 500) continue;
    if (!rows.every(row => row && typeof row === 'object' && !Array.isArray(row)
      && Object.values(row).every(v => v == null || typeof v !== 'object'))) continue;
    const columns = [...new Set(rows.flatMap(row => Object.keys(row)))];
    if (columns.length && columns.length <= 30) return { key, columns, rows };
  }
}

function Divider({ vertical, change, value }: { vertical: boolean; change: (n: number) => void; value: number }) {
  const clamp = (n: number) => change(Math.max(30, Math.min(70, n)));
  return <div className="divider" role="separator" aria-label={vertical ? '调整题目宽度' : '调整编辑区高度'}
    aria-orientation={vertical ? 'vertical' : 'horizontal'} aria-valuenow={value} aria-valuemin={30} aria-valuemax={70} tabIndex={0}
    onKeyDown={e => {
      if (['ArrowUp','ArrowLeft','ArrowRight','ArrowDown'].includes(e.key)) {
        e.preventDefault();
        clamp(value + (['ArrowUp','ArrowLeft'].includes(e.key) ? -3 : 3));
      }
    }}
    onPointerDown={e => e.currentTarget.setPointerCapture(e.pointerId)}
    onPointerMove={e => {
      if (!e.currentTarget.hasPointerCapture(e.pointerId)) return;
      const box = e.currentTarget.parentElement!.getBoundingClientRect();
      clamp(Math.round(100 * (vertical ? (e.clientX - box.left) / box.width : (e.clientY - box.top) / box.height)));
    }}/>;
}

export const PracticeWorkspace: React.FC<{
  navigate: (route: ScreenRoute) => void;
  onStarted: (started: StartedSession) => void;
  session: SessionConfig;
  onSubmitted: (result: SubmittedSession) => void;
}> = ({ session, navigate, onSubmitted, onStarted }) => {
  const [data, setData] = useState<WorkbenchData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedTool, setSelectedTool] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [forms, setForms] = useState<Record<string, Record<string, string> | undefined>>({});
  const form = !!forms[selectedTool ?? ''];
  const fields = forms[selectedTool ?? ''] ?? {};
  const setFields = (values?: Record<string, string>) =>
    setForms(prev => ({ ...prev, [selectedTool!]: values }));
  const [chapter, setChapter] = useState('题目描述');
  const [pane, setPane] = useState('题目');
  const [history, setHistory] = useState(false);
  const [view, setView] = useState<'raw' | 'tree' | 'table'>('raw');
  const [resultCopied, setResultCopied] = useState('');
  const [width, setWidth] = useState(44);
  const [height, setHeight] = useState(53);
  const [largeOutput, setLargeOutput] = useState(false);
  const [order, setOrder] = useState<string[]>([]);
  const [moving, setMoving] = useState(false);
  const [sent, setSent] = useState<Record<number, string>>({});
  const toolParams = drafts[selectedTool ?? ''] ?? '{\n  \n}';
  const setToolParams = (text: string) => setDrafts(prev => ({ ...prev, [selectedTool!]: text }));
  const tool = data?.task.tools.find(t => t.name === selectedTool);
  useEffect(() => {
    loadCatalog(session).then(c => setOrder((c.chapters?.length ? c.chapters : c.sections)
      .flatMap(group => group.tasks.map(task => task.task_id)))).catch(() => setOrder([]));
  }, [session]);
  const [calling, setCalling] = useState(false);
  const [callError, setCallError] = useState<string | null>(null);
  const [callResult, setCallResult] = useState<{ used: number; name: string; status: number; body: unknown } | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const [status, setStatus] = useState<AgentStatus | null>(null);
  const [copied, setCopied] = useState<string | null>(null);
  const [revealed, setRevealed] = useState(false);
  const [diag, setDiag] = useState<{ checking: boolean; items: DiagItem[] }>({ checking: false, items: [] });
  const copyTimer = useRef<number | null>(null);

  const token = session.token.trim();
  const agentBase = agentBaseOf(session);
  const sessionUrl = `${session.baseUrl.replace(/\/$/, '')}/s/${encodeURIComponent(token)}`;

  const refresh = async (showLoadError: boolean): Promise<WorkbenchData | undefined> => {
    try {
      const [workbench, agentStatus] = await Promise.all([
        loadWorkbench(session),
        loadAgentStatus(session).catch(() => null),
      ]);
      setData(workbench);
      setStatus(agentStatus);
      setError(null);
      if (showLoadError) setForms(Object.fromEntries(workbench.task.tools.map(t => [t.name, {}])));
      setSelectedTool((current) => current ?? workbench.task.tools[0]?.name ?? null);
      return workbench;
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
            ? `${manifest.task.task_id} v${manifest.task.task_version ?? '未标注'}`
            : `契约是 ${manifest.task.task_id}，当前会话是 ${data.task.task_id}`,
        },
        {
          ok: toolsOk,
          label: '工具 schema',
          detail: `${tools.length} 个工具，最多调用 ${manifest.limits.max_calls} 次`,
        },
        {
          ok: agentStatus.used <= agentStatus.max_calls,
          label: '账本',
          detail: `已用 ${agentStatus.used} / ${agentStatus.max_calls} 次，错误 ${agentStatus.errors_recorded} 次，产物 ${agentStatus.artifacts.length} 个`,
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
    if (moving || !selectedTool || calling || submitting || data?.session.submission_id ||
        (data && data.session.used >= data.session.max_calls)) return;
    let parsed: Record<string, unknown>;
    try {
      parsed = form && tool ? valuesOf(tool, fields) : objectOf(toolParams);
      const missing = tool?.parameters.filter(p => p.required && !Object.prototype.hasOwnProperty.call(parsed, p.name));
      if (missing?.length) throw new Error('请补齐必填参数 ' + missing.map(p => p.name).join('、'));
    } catch (e) {
      setCallError((e instanceof Error ? e.message : '请检查参数格式') + '（未发送，不计入调用）');
      return;
    }
    setCalling(true);
    setCallError(null);
    setCallResult(null);
    try {
      const res = await callTool(session, selectedTool, parsed);
      setCallResult({ ...res, name: selectedTool, used: (data?.session.used ?? 0) + 1 });
      setResultCopied('');
      setHistory(false);
      setPane('结果');
      const updated = await refresh(false);
      const last = updated?.calls[updated.calls.length - 1];
      if (updated && last && last.name === selectedTool && updated.session.used === (data?.session.used ?? 0) + 1)
        setSent(prev => ({ ...prev, [last.index]: JSON.stringify(parsed, null, 2) }));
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
  if (error) return <div className="workspace-stack"><Card><h2>加载失败</h2><p>{error}</p><Button onClick={() => void refresh(true)}>重试</Button></Card></div>;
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

  const index = order.indexOf(data.task.task_id);
  const busy = calling || submitting || moving;
  const disabled = busy || isSubmitted || data.session.used >= data.session.max_calls;
  const last = data.calls[data.calls.length - 1];
  const result = last && data.session.used > (callResult?.used ?? 0) ? last : callResult ?? last;
  const output = result && JSON.stringify(result.body, null, 2);
  const body = result?.body;
  const table = recordsOf(body);
  const activeView = view === 'table' && !table ? 'raw' : view;
  const cursor = body && typeof body === 'object' && 'next_cursor' in body ? body.next_cursor : null;
  const canUseCursor = typeof cursor === 'string' && !!cursor && result?.name === selectedTool
    && tool?.parameters.some(p => p.name === 'cursor' && p.type === 'string');
  function fillCursor() {
    if (!canUseCursor) return;
    try {
      if (form) setFields({ ...fields, cursor });
      else setToolParams(JSON.stringify({ ...objectOf(toolParams), cursor }, null, 2));
      setCallError(null);
      setPane('操作');
      setLargeOutput(false);
    } catch { setCallError('请先检查 JSON 格式，原有参数已保留。'); }
  }
  const move = async (id: string) => {
    setMoving(true);
    try { onStarted(await startCatalogTask(session, id)); }
    catch { setCallError('打开题目失败，请重试'); }
    finally { setMoving(false); }
  };
  function switchMode() {
    if (!tool) return;
    try {
      if (form) {
        setToolParams(JSON.stringify(valuesOf(tool, fields, true), null, 2));
        setFields();
      }
      else {
        const obj = objectOf(toolParams);
        if (Object.keys(obj).some(key => !tool.parameters.some(p => p.name === key)))
          throw new Error('包含表单未定义的参数，请使用 JSON 模式');
        const next = Object.fromEntries(Object.entries(obj).map(([k,v]) => [k, typeof v === 'string' ? v : JSON.stringify(v)]));
        for (const p of tool.parameters) {
          if (Object.prototype.hasOwnProperty.call(obj, p.name) && JSON.stringify(valuesOf({ ...tool, parameters: [p] }, next)[p.name]) !== JSON.stringify(obj[p.name]))
            throw new Error('参数无法无损转换，请使用 JSON 模式');
        }
        setFields(next);
      }
      setCallError(null);
    } catch (e) { setCallError(String(e)); }
  }
  return <div className="studio" data-pane={pane}>
    <header>
      <button onClick={() => navigate('catalog')}>← 题库</button>
      {index >= 0 && <>
        <button aria-label="上一题" disabled={!index || busy} onClick={() => move(order[index-1])}>‹</button>
        <span>{index+1} / {order.length}</span>
        <button aria-label="下一题" disabled={index === order.length-1 || busy} onClick={() => move(order[index+1])}>›</button>
      </>}
      <small>调用 {used} / {maxCalls}</small>
      <Button variant="secondary" disabled={busy || isSubmitted} onClick={handleSubmit}>{isSubmitted ? '已交卷' : submitting ? '交卷中…' : '交卷'}</Button>
    </header>
    {callError && <div role="alert">{callError} <button onClick={() => setCallError(null)}>关闭</button></div>}
    <nav className="mobile-panes">{['题目','操作','结果'].map(p => <button key={p} aria-pressed={pane === p} onClick={() => setPane(p)}>{p}</button>)}</nav>
    <div className="studio-body" style={{ gridTemplateColumns: width + '% 12px minmax(0,1fr)' }}>
      <section className="brief">
        <nav>{['题目描述','评分标准','接入 Agent','辅助工具'].map(t => <button key={t} aria-pressed={chapter === t} onClick={() => setChapter(t)}>{t}</button>)}</nav>
        <article>
          {chapter === '题目描述' ? <>
            <h1><TaskTitle title={data.task.title}/></h1>
            {data.task.scenario.split('\n').map((line,i) => <p key={i}>{line.split(/(\b[a-z]+_[a-z_]+\b|\/workspace\/[\w./-]+|\b(?:offset|cursor|limit|null)\b)/g)
              .map((chunk,j) => j%2 ? <code key={j}>{chunk}</code> : chunk)}</p>)}
          </> : chapter === '评分标准' ? <>
            <ul>{data.task.judges.map(text => <li key={text}>{text}</li>)}</ul>
            <p>评分依据包括最终产物和工具调用过程。</p>
          </> : chapter === '接入 Agent' ? <>
            <button className="agent-copy" onClick={() => handleCopy('task', taskText)}>
              {copied === 'task' ? '已复制全部' : '复制全部信息（含会话令牌）'}
            </button>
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

      <Card>
        <div className="agent-head">
          <h2 className="ws-card-title">实时调用记录</h2>
          <span className="agent-usage">
            已用 {used} / {maxCalls} 次{status && status.errors_recorded > 0 ? `，错误 ${status.errors_recorded} 次` : ''}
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

      </Card>
          </> : <>
      <details className="lab-help"><summary>使用 AI 助手</summary>
        <div className="fork-grid">
          <article className="fork-cell">
            <p className="fork-when">助手可直接请求本机服务</p>
            <a className="fork-do" href={`${sessionUrl}/prompt.txt`} target="_blank" rel="noreferrer">下载任务提示词</a>
          </article>
          <article className="fork-cell">
            <p className="fork-when">助手无法直接请求本机服务</p>
            <a className="fork-do" href={`${sessionUrl}/manual`} target="_blank" rel="noreferrer">复制粘贴模式</a>
          </article>
        </div>
        <p className="fork-foot">完成调用后，回到这里交卷。</p>
      </details>

      <details className="lab-help"><summary>本地编辑器配置</summary>
        <p style={{ margin: 0, fontSize: 14 }}>
          在终端启动本地工具服务
        </p>
        <pre style={{ margin: '10px 0 0', padding: '10px 12px', background: 'var(--color-code-bg)', color: 'var(--color-code-text)', borderRadius: 8, fontSize: 12, lineHeight: 1.6, overflowX: 'auto' }}>
{`PYTHONPATH=src python -m arena.lab --task ${data.task.task_id} --log my-run.jsonl`}
        </pre>
        <p style={{ fontSize: 13, color: 'var(--color-text-secondary)', margin: '8px 0 0' }}>
          用 <code>--from-log my-run.jsonl --report report.html</code> 生成报告。
        </p>
      </details>


            <a href={sessionUrl} target="_blank" rel="noreferrer">旧版做题页</a>　<a href={sessionUrl + '/manual'} target="_blank" rel="noreferrer">粘贴版</a>
            <button onClick={() => navigate('journey')}>提示与更多练习 →</button>
          </>}
        </article>
      </section>
      <Divider vertical change={setWidth} value={width}/>
      <div className={largeOutput ? 'right-pane expanded-output' : 'right-pane'} style={{ gridTemplateRows: height + '% 12px minmax(0,1fr)' }}>
        <section className="editor" onKeyDown={e => {
          if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); void handleCall(); }
        }}>
          <nav>{data.task.tools.map(t => <button key={t.name} aria-pressed={t.name === selectedTool} disabled={busy}
            onClick={() => {
              if (t.name === selectedTool) return;
              setSelectedTool(t.name); setCallError(null);
            }}>{t.name}</button>)}</nav>
          {tool ? <>
            <details className="docs" key={tool.name}>
              <summary>参数说明</summary>
              <p>{tool.description}</p>
              {tool.parameters.map(p => <p key={p.name}><code>{p.name}</code> {p.type} {p.required ? '必填' : '可选'} {p.description} {p.minimum != null && '最小 ' + p.minimum} {p.maximum != null && '最大 ' + p.maximum}</p>)}
            </details>
            {form ? <div className="fields">{tool.parameters.map(p => <label key={p.name}>
              <span>{p.name} {p.required && '*'}</span>
              <input disabled={disabled} value={fields[p.name] ?? ''} placeholder={[p.type,p.minimum != null && '≥ '+p.minimum,p.maximum != null && '≤ '+p.maximum].filter(Boolean).join(' ')}
                onChange={e => setFields({ ...fields, [p.name]: e.target.value })}/>
            </label>)}{!tool.parameters.length && '此工具无需参数'}</div> :
              <JsonEditor key={'editor-' + tool.name} text={toolParams} edit={setToolParams} disabled={disabled}/>}
            <footer>
              <button disabled={disabled} onClick={switchMode}>{form ? '切换 JSON' : '切换表单'}</button>
              {form ? <button disabled={disabled} onClick={() => { setFields({}); setToolParams('{}'); setCallError(null); }}>清空</button> :
                <button disabled={disabled} onClick={() => {
                  try { setToolParams(JSON.stringify(objectOf(toolParams), null, 2)); setCallError(null); }
                  catch (e) { setCallError(String(e)); }
                }}>格式化</button>}
              <Button disabled={disabled} onClick={handleCall}>{calling ? '调用中…' : '▶ 执行调用'}</Button>
            </footer>
          </> : <p>本题没有可用工具</p>}
        </section>
        <Divider vertical={false} change={setHeight} value={height}/>
        <section className="output">
          <nav>
            <button aria-pressed={!history} onClick={() => setHistory(false)}>执行结果</button>
            <button aria-pressed={history} onClick={() => setHistory(true)}>历史 ({data.calls.length})</button>
            {!history && result && <>
              {table && <button aria-pressed={activeView === 'table'} onClick={() => setView(activeView === 'table' ? 'raw' : 'table')}>{activeView === 'table' ? '原文' : '表格'}</button>}
              <button aria-pressed={activeView === 'tree'} onClick={() => setView(activeView === 'tree' ? 'raw' : 'tree')}>{activeView === 'tree' ? '原文' : '树形'}</button>
              <button onClick={async () => {
                try { await navigator.clipboard.writeText(output); setResultCopied('已复制'); }
                catch { setResultCopied('请手动复制'); }
              }}>{resultCopied || '复制'}</button>
            </>}
            <button className="output-zoom" aria-pressed={largeOutput} onClick={() => setLargeOutput(!largeOutput)}>{largeOutput ? '还原' : '放大'}</button>
          </nav>
          <article aria-live="polite" key={String(history) + data.session.used}>
            {history ? data.calls.length ? [...data.calls].reverse().map(c => <details key={c.index}>
              <summary>#{c.index} {c.name}　HTTP {c.status}</summary>
              {sent[c.index] && <button disabled={disabled} onClick={() => {
                setSelectedTool(c.name); setForms({ ...forms, [c.name]: undefined }); setDrafts({ ...drafts, [c.name]: sent[c.index] }); setPane('操作'); setLargeOutput(false);
              }}>填入参数</button>}
              <pre>{JSON.stringify(c.body,null,2)}</pre>
            </details>) : '暂无调用记录' : calling ? '调用中…' : result ? <>
              <Tag tone={result.status < 400 ? 'pass' : 'warn'}>HTTP {result.status}</Tag> {result.name}
              {canUseCursor && <div className="result-guide">
                <button disabled={disabled} onClick={fillCursor}>填入下一页 cursor</button>　同步检查 offset。
              </div>}
              {result.status >= 500 && result.status < 600 && <p className="result-guide">只读查询可重试，写入前先确认是否已生效。</p>}
              {result.status === 400 && <p className="result-guide">请核对参数。</p>}
              {result.status >= 200 && result.status < 300 && data.calls.length >= 2 &&
                data.calls[data.calls.length - 2].name === result.name && data.calls[data.calls.length - 2].status >= 500 &&
                <p className="result-guide">重试成功。</p>}
              {activeView === 'table' && table ? <table className="response-table">
                <caption>{table.key}（{table.rows.length} 条）</caption>
                <thead><tr>{table.columns.map(k => <th key={k}>{k}</th>)}</tr></thead>
                <tbody>{table.rows.map((row, i) => <tr key={i}>{table.columns.map(k =>
                  <td key={k}>{!Object.prototype.hasOwnProperty.call(row, k) ? <em>缺失</em> :
                    typeof row[k] === 'string' ? row[k] : JSON.stringify(row[k])}</td>)}</tr>)}</tbody>
              </table> : activeView === 'tree' ? <ResultTree value={result.body}/> : <pre>{output}</pre>}
            </> : '暂无结果，失败调用也计次。'}
          </article>
        </section>
      </div>
    </div>
  </div>;
};
