import type { AssertionState, DiagnosticReport, FeynmanPrompt, ReminderData, TrainingPlan } from '../types/arena';

export interface ArenaBundle {
  report: DiagnosticReport;
  training: TrainingPlan;
  feynman: FeynmanPrompt;
  reminder: ReminderData;
  isLive: false;
}

export interface SessionConfig {
  baseUrl: string;
  token: string;
}

export class ApiError extends Error {
  status: number;
  code?: string;

  constructor(message: string, status: number, code?: string) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
  }
}

interface ReviewItem {
  review_id: string;
  task_id: string | null;
  task_title: string | null;
  skill: string;
  kind_label: string;
  overdue_text: string;
}

export interface LiveReview {
  headline: string;
  notice: string | null;
  empty: boolean;
  today: ReviewItem[];
}

export interface LiveDashboard {
  learner: { user_id: string };
  latest_submission: { submission_id: string; task_id: string; score_ratio: number } | null;
  skill_states: Array<{ skill_id: string; name: string; p_raw: number; updated_at: string }>;
  review: LiveReview | null;
  recent_sessions: Array<{ token: string; task_id: string; submitted: boolean }>;
}

export interface LivePractice {
  source_submission_id: string | null;
  next: { task_id: string; title: string; difficulty: number } | null;
  review: LiveReview | null;
}

export interface LiveReport {
  submission: { submission_id: string; task_id: string; evaluated_at: string };
  score: {
    weighted_sum: number;
    total_weight: number;
    ratio: number;
    disqualified: boolean;
    voided?: boolean;
  };
  assertions: Array<{
    id: string;
    title: string;
    state: AssertionState;
    evidence?: { observed?: unknown; expected?: unknown; extra?: { diffs?: Array<{ field: string; expected: unknown; actual: unknown; tolerance?: unknown }> } };
    note?: string;
  }>;
}

export interface LiveEvidence {
  trace_available: boolean;
  calls: Array<{ call_index: number; name: string; status: string; http_status?: number }>;
  assertions: Array<{ id: string; title: string; state: AssertionState; call_indices: number[]; note?: string | null }>;
  unlinked_assertion_ids: string[];
}

export interface LiveHints {
  levels: Array<{ level: number; available: boolean; used: boolean }>;
}

export interface LiveTransfer {
  status: 'not_submitted' | 'available' | 'started' | 'no_candidate';
  candidate: { task_id: string; title: string; difficulty: number } | null;
  criterion: string;
}

export interface LiveSessionData {
  dashboard: LiveDashboard;
  practice: LivePractice;
  report: LiveReport | null;
  evidence: LiveEvidence | null;
  hints: LiveHints;
  transfer: LiveTransfer;
}

export interface StartedSession {
  session: { token: string; task_id: string };
  url: string;
  reused: boolean;
}

export interface TaskQuality {
  task_id: string;
  submission_count: number;
  total_submission_count: number;
  unattributed_pattern_count: number;
  appeal_count_all_versions: number;
}

const SESSION_STORAGE_KEY = 'agent-arena.session.v1';
const EMPTY_HINTS: LiveHints = {
  levels: [1, 2, 3].map((level) => ({ level, available: false, used: false })),
};
const EMPTY_TRANSFER: LiveTransfer = { status: 'not_submitted', candidate: null, criterion: '' };

function isAndroidAssetHost(): boolean {
  return window.location.hostname === 'appassets.androidplatform.net';
}

export function defaultBaseUrl(): string {
  if (typeof window === 'undefined') return '';
  if (isAndroidAssetHost()) return '';
  const path = window.location.pathname;
  const servedByBackend =
    !import.meta.env.DEV &&
    (path === '/' || path === '/index.html' || path.startsWith('/app/') || /^\/s\/[^/]+\/app\/?$/.test(path));
  if (servedByBackend) return '';
  if (path.startsWith('/app/') || /^\/s\/[^/]+\/app\/?$/.test(path)) return '';
  return import.meta.env.DEV ? '/api' : '';
}

export function tokenFromLocation(): string | null {
  if (typeof window === 'undefined') return null;
  const match = window.location.pathname.match(/^\/s\/([^/]+)\/app\/?$/);
  if (match) {
    try {
      return decodeURIComponent(match[1]);
    } catch {
      return match[1];
    }
  }
  const token = new URLSearchParams(window.location.search).get('token');
  return token?.trim() || null;
}

export function bootstrapSession(): SessionConfig | null {
  const token = tokenFromLocation();
  if (token) return { baseUrl: defaultBaseUrl(), token };
  try {
    const raw = window.localStorage.getItem(SESSION_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<SessionConfig> | null;
    if (!parsed || typeof parsed.token !== 'string' || !parsed.token.trim()) return null;
    const stored = typeof parsed.baseUrl === 'string' ? parsed.baseUrl.trim() : '';
    // 开发时存的是 `/api`，换到后端同源托管后要改回同源；反过来同理。
    const baseUrl = stored === '/api' && defaultBaseUrl() === '' ? '' : stored || defaultBaseUrl();
    return { baseUrl, token: parsed.token.trim() };
  } catch {
    return null;
  }
}

export function persistSession(session: SessionConfig | null): void {
  try {
    if (session) {
      window.localStorage.setItem(SESSION_STORAGE_KEY, JSON.stringify(session));
    } else {
      window.localStorage.removeItem(SESSION_STORAGE_KEY);
    }
  } catch {
    // 隐私模式 / WebView 禁 localStorage：不影响这一次使用。
  }
}

export function syncSessionUrl(session: SessionConfig | null): void {
  if (typeof window === 'undefined') return;
  const url = new URL(window.location.href);
  const pathMatch = url.pathname.match(/^\/s\/([^/]+)\/app\/?$/);
  // 由后端托管时用干净路径 `/s/<token>/app`；Vite 开发服务器与 Android 本地资源
  // 都不认识这个路径，改用 `?token=`（刷新仍然能恢复会话）。
  const canUsePath = !import.meta.env.DEV && !isAndroidAssetHost() && window.location.protocol.startsWith('http');
  if (session && canUsePath) {
    url.pathname = `/s/${encodeURIComponent(session.token)}/app`;
    url.search = '';
    window.history.replaceState(null, '', url);
    return;
  }
  if (!session && pathMatch) url.pathname = '/app/';
  if (session) {
    url.searchParams.set('token', session.token);
  } else {
    url.searchParams.delete('token');
  }
  window.history.replaceState(null, '', url);
}

function sessionPrefix(session: SessionConfig): string {
  return `${session.baseUrl.replace(/\/$/, '')}/s/${encodeURIComponent(session.token.trim())}`;
}

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    cache: 'no-store',
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers ?? {}),
    },
  });
  if (!res.ok) {
    const body = await res.json().catch(() => null) as { error?: { code?: string; message?: string } } | null;
    throw new ApiError(
      body?.error?.message || `请求失败（HTTP ${res.status}）`,
      res.status,
      body?.error?.code,
    );
  }
  return await res.json() as T;
}

export async function loadLiveSession(session: SessionConfig): Promise<LiveSessionData> {
  const prefix = sessionPrefix(session);
  const base = session.baseUrl.replace(/\/$/, '');
  // dashboard / practice 是这一屏的主数据，失败就明确报错。
  // hints / transfer 是加分块：旧版后端或某一题没有提示时不应该把整页打挂。
  const [dashboard, practice] = await Promise.all([
    fetchJson<LiveDashboard>(`${prefix}/dashboard`),
    fetchJson<LivePractice>(`${prefix}/practice`),
  ]);
  const [hints, transfer] = await Promise.all([
    fetchJson<LiveHints>(`${prefix}/hints`).catch(() => EMPTY_HINTS),
    fetchJson<LiveTransfer>(`${prefix}/transfer`).catch(() => EMPTY_TRANSFER),
  ]);
  if (!dashboard.learner || !Array.isArray(dashboard.recent_sessions) || !('source_submission_id' in practice)) {
    throw new ApiError('后端返回的数据结构与当前界面不兼容', 500);
  }
  const submissionId = practice.source_submission_id;
  const [report, evidence] = submissionId
    ? await Promise.all([
        fetchJson<LiveReport>(`${base}/submissions/${encodeURIComponent(submissionId)}`, {
          headers: { Authorization: `Bearer ${session.token}` },
        }),
        fetchJson<LiveEvidence>(`${prefix}/evidence`).catch(() => null),
      ])
    : [null, null];
  if (report && (!report.score || !Array.isArray(report.assertions))) {
    throw new ApiError('报告数据结构与当前界面不兼容', 500);
  }
  return { dashboard, practice, report, evidence, hints, transfer };
}

export async function startPractice(session: SessionConfig, payload: { kind: 'next' } | { kind: 'review'; review_id: string }): Promise<StartedSession> {
  return fetchJson<StartedSession>(`${sessionPrefix(session)}/practice/start`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function startTransfer(session: SessionConfig): Promise<StartedSession> {
  return fetchJson<StartedSession>(`${sessionPrefix(session)}/transfer/start`, {
    method: 'POST',
    body: '{}',
  });
}

export async function revealHintStep(session: SessionConfig, level: number): Promise<{ level: number; text: string; reused: boolean }> {
  return fetchJson(`${sessionPrefix(session)}/hints/reveal`, {
    method: 'POST',
    body: JSON.stringify({ level }),
  });
}

export async function fetchAdminTaskQuality(baseUrl: string, adminToken: string, taskId: string): Promise<TaskQuality> {
  const root = baseUrl.replace(/\/$/, '');
  return fetchJson(`${root}/admin/tasks/quality?task_id=${encodeURIComponent(taskId)}`, {
    headers: { 'X-Admin-Token': adminToken },
  });
}

export interface RecallData {
  submission_id: string;
  questions: Array<{ key: string; text: string }>;
  recall: { text: string; created_at: string; updated_at: string; chars: number } | null;
}

export interface SavedRecall {
  submission_id: string;
  recall: NonNullable<RecallData['recall']>;
}

export async function loadRecall(session: SessionConfig): Promise<RecallData> {
  return fetchJson<RecallData>(`${sessionPrefix(session)}/recall`);
}

export async function saveRecall(session: SessionConfig, text: string): Promise<SavedRecall> {
  return fetchJson<SavedRecall>(`${sessionPrefix(session)}/recall`, {
    method: 'POST',
    body: JSON.stringify({ text }),
  });
}

export interface WorkbenchData {
  session: { token: string; task_id: string; max_calls: number; used: number; submission_id: string | null };
  task: {
    task_id: string; title: string; scenario: string; difficulty: number;
    tools: Array<{ name: string; description: string; parameters: Array<{ name: string; type: string; required: boolean; description?: string; minimum?: number; maximum?: number }> }>;
    judges: string[];
  };
  calls: Array<{ index: number; name: string; status: number; body: unknown }>;
}

export interface CatalogData {
  sections: Array<{
    skill_id: string; skill: string; cat: string;
    tasks: Array<{ task_id: string; title: string; family_label: string; difficulty: number | null; state: 'new' | 'open' | 'tried' | 'passed'; ratio: number | null; open_token: string | null }>;
  }>;
  stats: { total: number; done: number; passed: number; open: number; submissions: number };
  reviews: { pending: number; earliest: string | null };
}

export async function loadWorkbench(session: SessionConfig): Promise<WorkbenchData> {
  return fetchJson<WorkbenchData>(`${sessionPrefix(session)}/workbench`);
}

export async function callTool(session: SessionConfig, toolName: string, params: any): Promise<{ status: number; body: any }> {
  const res = await fetch(`${sessionPrefix(session)}/tools/${encodeURIComponent(toolName)}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(params),
  });
  const body = await res.json().catch(() => null);
  return { status: res.status, body };
}

export interface SubmittedSession {
  submission_id: string;
  reused: boolean;
  report_url: string;
  report: LiveReport;
}

export async function submitSession(session: SessionConfig): Promise<SubmittedSession> {
  return fetchJson(`${sessionPrefix(session)}/submit`, { method: 'POST', body: '{}' });
}

export async function loadCatalog(session: SessionConfig): Promise<CatalogData> {
  return fetchJson<CatalogData>(`${sessionPrefix(session)}/catalog`);
}

export async function startCatalogTask(session: SessionConfig, taskId: string): Promise<StartedSession> {
  return fetchJson<StartedSession>(`${sessionPrefix(session)}/catalog/start`, {
    method: 'POST',
    body: JSON.stringify({ task_id: taskId }),
  });
}
