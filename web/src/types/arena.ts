export type ScreenRoute =
  | 'home'
  | 'report'
  | 'journey'
  | 'training'
  | 'feynman'
  | 'reminder'
  | 'evidence'
  | 'hints'
  | 'transfer'
  | 'workspace'
  | 'catalog'
  | 'guide';

export type AssertionState = 'pass' | 'fail' | 'blocked' | 'unscored';

export interface AssertionDiff {
  field: string;
  expected: unknown;
  actual: unknown;
  tolerance?: unknown;
}

export interface AssertionItem {
  id: string;
  layer: string;
  type: string;
  weight: number;
  state: AssertionState;
  title: string;
  evidence: {
    observed?: string;
    expected?: string;
    extra?: {
      diffs?: AssertionDiff[];
    };
  };
  pattern_notes: Array<{
    pattern_id: string;
    text: string;
    hint?: string;
  }>;
}

export interface DiagnosticReport {
  report_version: string;
  submission: {
    submission_id: string;
    task_id: string;
    agent_id: string;
    evaluated_at: string;
    invoke: { duration_ms: number; timeout_seconds: number; platform_retries: number };
  };
  score: {
    weighted_sum: number;
    total_weight: number;
    ratio: number;
    disqualified: boolean;
    by_state: Record<AssertionState, number>;
  };
  assertions: AssertionItem[];
  skill_gaps: Array<{
    skill_id: string;
    failed_assertions: string[];
    patterns: string[];
    weight_lost: number;
  }>;
  trace_view: Array<{
    call_index: number;
    name: string;
    status: string;
    params?: Record<string, unknown>;
  }>;
}

export interface TrainingPlan {
  task_id: string;
  focus_assertions: Array<{ id: string; title: string }>;
  criterion: string;
  level: number;
  levels_total: number;
  status: string;
  next: {
    task_id: string;
    title: string;
    difficulty: string;
    asks: string[];
  };
}

export interface FeynmanPrompt {
  task_id: string;
  task_title: string;
  asks: string[];
  questions: Array<{ key: string; text: string }>;
  hints: Array<{ key: string; label: string; lines: string[] }>;
}

export interface ReminderData {
  generated_at: string;
  cap: number;
  due_total: number;
  deferred: number;
  empty: boolean;
  headline: string;
  notice: string | null;
  today: Array<{
    skill: string;
    kind_label: string;
    task_title: string;
    overdue_days: number;
    overdue_text: string;
  }>;
}
