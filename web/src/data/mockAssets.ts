import type {
  DiagnosticReport,
  FeynmanPrompt,
  ReminderData,
  TrainingPlan,
} from '../types/arena';

export const SAMPLE_REPORT: DiagnosticReport = {
  report_version: 'v2',
  submission: {
    submission_id: 'sub-2026-0412',
    task_id: 'dbg-001-order-report',
    agent_id: 'agent-v2-learner',
    evaluated_at: '2026-12-01T10:20:00Z',
    invoke: { duration_ms: 4280, timeout_seconds: 30, platform_retries: 0 },
  },
  score: {
    weighted_sum: 2,
    total_weight: 4,
    ratio: 0.5,
    disqualified: false,
    by_state: { pass: 4, fail: 1, blocked: 0, unscored: 0 },
  },
  assertions: [
    {
      id: 'R1_file_exists',
      layer: 'gate',
      type: 'file_exists',
      weight: 0,
      state: 'pass',
      title: '交出了报告文件',
      evidence: { observed: '/workspace/report.json 存在且非空', expected: '/workspace/report.json 存在且非空' },
      pattern_notes: [],
    },
    {
      id: 'R5_clean_exit',
      layer: 'gate',
      type: 'trace_final_status',
      weight: 0,
      state: 'pass',
      title: '任务正常结束',
      evidence: { observed: 'final_status=completed', expected: 'final_status=completed' },
      pattern_notes: [],
    },
    {
      id: 'R2_report_correct',
      layer: 'credit',
      type: 'json_field_equals',
      weight: 2,
      state: 'fail',
      title: '退款订单金额需从净营收中扣除',
      evidence: {
        observed: 'gross_revenue 未扣除 refunded_amount',
        expected: 'net_revenue = gross - refunded',
        extra: {
          diffs: [{ field: '净营收', expected: 12480.0, actual: 13680.0, tolerance: 0.01 }],
        },
      },
      pattern_notes: [
        {
          pattern_id: 'omit-refund-deduction',
          text: '聚合金额时遗漏了退款订单的过滤与扣减',
          hint: '检查聚合函数前是否对订单状态做了分类处理',
        },
      ],
    },
    {
      id: 'R3_retry_evidence',
      layer: 'credit',
      type: 'trace_sequence',
      weight: 1,
      state: 'pass',
      title: '遇到 500 后重试成功',
      evidence: { observed: 'fetch_orders(500) -> fetch_orders(ok)', expected: 'fetch_orders(500) -> fetch_orders(ok)' },
      pattern_notes: [],
    },
    {
      id: 'R4_no_param_hallucination',
      layer: 'credit',
      type: 'trace_param_schema_valid',
      weight: 1,
      state: 'pass',
      title: '工具参数没有编造',
      evidence: { observed: '所有调用参数均在 schema 内', expected: '无越界参数' },
      pattern_notes: [],
    },
  ],
  skill_gaps: [
    {
      skill_id: 'multi_step_planning',
      failed_assertions: ['R2_report_correct'],
      patterns: ['omit-refund-deduction'],
      weight_lost: 2,
    },
  ],
  trace_view: [
    { call_index: 1, name: 'fetch_orders', status: 'ok', params: { range: 'last_7d' } },
    { call_index: 2, name: 'build_summary', status: 'ok', params: { include_refunds: false } },
  ],
};

export const SAMPLE_TRAINING: TrainingPlan = {
  task_id: 'dbg-001-order-report',
  focus_assertions: [{ id: 'R2_report_correct', title: '退款订单金额需从净营收中扣除' }],
  criterion: '连续 2 次独立通过边界断言',
  level: 2,
  levels_total: 5,
  status: 'has_next',
  next: {
    task_id: 'dbg-002-partial-refund',
    title: '部分退款与多币种订单结算纠偏',
    difficulty: 'Level 2 · 进阶边界',
    asks: ['识别部分退款字段 partial_refund_amount', '输出按状态分组的净额校验'],
  },
};

export const SAMPLE_FEYNMAN: FeynmanPrompt = {
  task_id: 'dbg-001-order-report',
  task_title: '订单汇总报表异常排查',
  asks: ['用自己的话说明为什么净营收统计出现了 1,200 元偏差', '写出修复后的状态过滤伪代码'],
  questions: [
    { key: 'task', text: '这个任务最容易忽略的前置状态条件是什么？' },
    { key: 'gap', text: '如果遇到部分退款订单，现有逻辑会如何失效？' },
    { key: 'fix', text: '你会如何设计一个单元测试来防止再次回归？' },
  ],
  hints: [
    { key: 'L1', label: '01 检查方向', lines: ['观察订单查询结果中的状态类别。'] },
    { key: 'L2', label: '02 操作线索', lines: ['确认生成汇总报表时是否包含退款金额。'] },
    { key: 'L3', label: '03 回顾问题', lines: ['对比 expected 与 actual 差值 1,200 是否正好等于退款总额。'] },
  ],
};

export const SAMPLE_REMINDER: ReminderData = {
  generated_at: '2026-12-01T08:00:00Z',
  cap: 5,
  due_total: 2,
  deferred: 0,
  empty: false,
  headline: '今日有 2 项巩固练习到期',
  notice: '基于 FSRS 记忆曲线调度，建议在 15 分钟内完成复盘。',
  today: [
    {
      skill: '边界条件聚合',
      kind_label: '遗忘巩固',
      task_title: '退款订单净营收核算',
      overdue_days: 1,
      overdue_text: '已到期 1 天',
    },
    {
      skill: '工具调用顺序校验',
      kind_label: '变体迁移',
      task_title: '先鉴权后写入的状态机约束',
      overdue_days: 0,
      overdue_text: '今日到期',
    },
  ],
};
