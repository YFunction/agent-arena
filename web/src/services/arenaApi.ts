import {
  SAMPLE_FEYNMAN,
  SAMPLE_REMINDER,
  SAMPLE_REPORT,
  SAMPLE_TRAINING,
} from '../data/mockAssets';
import type {
  DiagnosticReport,
  FeynmanPrompt,
  ReminderData,
  TrainingPlan,
} from '../types/arena';

export interface SessionConfig {
  baseUrl: string;
  token: string;
}

export interface ArenaBundle {
  report: DiagnosticReport;
  training: TrainingPlan;
  feynman: FeynmanPrompt;
  reminder: ReminderData;
  isLive: boolean;
}

export interface TaskQuality {
  task_id: string;
  submission_count: number;
  total_submission_count: number;
  unattributed_pattern_count: number;
  appeal_count_all_versions: number;
}

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers ?? {}),
    },
  });
  if (!res.ok) {
    throw new Error(`HTTP ${res.status}`);
  }
  return (await res.json()) as T;
}

/** The visual prototype expects a JSON bundle that the upstream service does not yet expose. */
export async function loadArenaBundle(session: SessionConfig | null): Promise<ArenaBundle> {
  if (!session || !session.token.trim()) {
    return {
      report: SAMPLE_REPORT,
      training: SAMPLE_TRAINING,
      feynman: SAMPLE_FEYNMAN,
      reminder: SAMPLE_REMINDER,
      isLive: false,
    };
  }

  const root = session.baseUrl.replace(/\/$/, '');
  const prefix = `${root}/s/${encodeURIComponent(session.token.trim())}`;

  const dashboard = await fetchJson<{
    report?: DiagnosticReport;
    training?: TrainingPlan;
    feynman?: FeynmanPrompt;
    reminder?: ReminderData;
  }>(`${prefix}/dashboard`);

  if (!dashboard.report || !dashboard.training || !dashboard.feynman || !dashboard.reminder) {
    throw new Error('当前后端的 dashboard 数据结构尚未适配此 Web 原型；请切回离线样例');
  }

  return {
    report: dashboard.report,
    training: dashboard.training,
    feynman: dashboard.feynman,
    reminder: dashboard.reminder,
    isLive: true,
  };
}

export async function revealHintStep(session: SessionConfig, level: number): Promise<void> {
  const root = session.baseUrl.replace(/\/$/, '');
  await fetchJson(`${root}/s/${encodeURIComponent(session.token.trim())}/hints/reveal`, {
    method: 'POST',
    body: JSON.stringify({ level }),
  });
}

export async function fetchAdminTaskQuality(
  baseUrl: string,
  adminToken: string,
  taskId: string
): Promise<TaskQuality> {
  const root = baseUrl.replace(/\/$/, '');
  return fetchJson(`${root}/admin/tasks/quality?task_id=${encodeURIComponent(taskId)}`, {
    headers: { 'X-Admin-Token': adminToken },
  });
}
