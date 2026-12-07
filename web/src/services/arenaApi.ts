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
    const body = await res.json().catch(() => null) as { error?: { message?: string } } | null;
    throw new Error(body?.error?.message || `请求失败（HTTP ${res.status}）`);
  }
  return await res.json() as T;
}

export async function loadLiveSession(session: SessionConfig): Promise<LiveSessionData> {
  const prefix = sessionPrefix(session);
  const [dashboard, practice, hints, transfer] = await Promise.all([
    fetchJson<LiveDashboard>(`${prefix}/dashboard`),
    fetchJson<LivePractice>(`${prefix}/practice`),
    fetchJson<LiveHints>(`${prefix}/hints`),
    fetchJson<LiveTransfer>(`${prefix}/transfer`),
  ]);
  if (!dashboard.learner || !Array.isArray(dashboard.recent_sessions) || !('source_submission_id' in practice)) {
    throw new Error('后端返回的数据结构与当前界面不兼容');
  }
  const submissionId = practice.source_submission_id;
  const [report, evidence] = submissionId
    ? await Promise.all([
        fetchJson<LiveReport>(`${session.baseUrl.replace(/\/$/, '')}/submissions/${encodeURIComponent(submissionId)}`, {
          headers: { Authorization: `Bearer ${session.token}` },
        }),
        fetchJson<LiveEvidence>(`${prefix}/evidence`),
      ])
    : [null, null];
  if (report && (!report.score || !Array.isArray(report.assertions))) {
    throw new Error('报告数据结构与当前界面不兼容');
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
