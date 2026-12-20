import React, { useEffect, useState } from 'react';
import { PracticeCard, ReportSummary, ReviewQueue } from '../components/ExperiencePanels';
import { Button, Card, Tag } from '../components/Primitives';
import { ASSERTION_LABEL, ASSERTION_TONE } from '../components/assertionState';
import type { TaskDeckCard } from '../components/TaskDeck';
import { DiffViewer } from '../components/DiffViewer';
import { AssertionMark } from '../components/AssertionMark';
import { VerdictStrip } from '../components/VerdictStrip';
import { RecallPage } from './RecallPage';
import '../styles/phosphor.css';
import {
  loadCatalog, type CatalogData,
  revealHintStep,
  startPractice,
  startTransfer,
  type LiveDashboard,
  type LiveSessionData,
  type SessionConfig,
  type StartedSession,
} from '../services/arenaApi';
import type { ScreenRoute } from '../types/arena';

type LiveAssertion = NonNullable<LiveSessionData['report']>['assertions'][number];
type LiveEvidence = NonNullable<LiveSessionData['evidence']>;

function percent(ratio: number): string {
  return `${Math.round(ratio * 100)}%`;
}

// 战绩热力图：近 12 周，按天聚合；同一天多次交卷取最近一次，颜色按分数档分。
function buildHeatWeeks(history: NonNullable<LiveDashboard['history']>, weeks = 12) {
  const dayKey = (date: Date) => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
  const byDay = new Map<string, { ratio: number; title: string; count: number }>();
  for (const item of history) {
    const when = new Date(item.created_at);
    if (Number.isNaN(when.getTime())) continue;
    const key = dayKey(when);
    const previous = byDay.get(key);
    byDay.set(key, { ratio: item.score_ratio, title: item.title, count: (previous?.count ?? 0) + 1 });
  }
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const mondayOffset = (today.getDay() + 6) % 7;
  const start = new Date(today);
  start.setDate(start.getDate() - mondayOffset - (weeks - 1) * 7);
  const columns: Array<Array<{ key: string; level: number; future: boolean; label: string }>> = [];
  for (let w = 0; w < weeks; w += 1) {
    const column = [];
    for (let r = 0; r < 7; r += 1) {
      const day = new Date(start);
      day.setDate(start.getDate() + w * 7 + r);
      const key = dayKey(day);
      const hit = byDay.get(key);
      const future = day.getTime() > today.getTime();
      const level = hit
        ? (hit.ratio >= 0.999 ? 4 : hit.ratio >= 0.75 ? 3 : hit.ratio >= 0.5 ? 2 : hit.ratio > 0 ? 1 : 0)
        : -1;
      const label = hit
        ? `${day.getMonth() + 1}月${day.getDate()}日 · ${hit.title} · ${percent(hit.ratio)}${hit.count > 1 ? `（当日 ${hit.count} 次）` : ''}`
        : '';
      column.push({ key, level, future, label });
    }
    columns.push(column);
  }
  return columns;
}

const callStatusLabel: Record<string, string> = {
  success: '成功',
  error: '失败',
  timeout: '超时',
};

function assertionSourceNote(item: LiveEvidence['assertions'][number]): string {
  if (item.id === 'R1_file_exists' || item.id === 'R2_report_correct') {
    return '这条判的是产物内容，不指向某一次调用';
  }
  if (item.id === 'R5_clean_exit') {
    return '这条判的是整条轨迹的结束状态，不指向某一次调用';
  }
  return '这条判定不指向某一次工具调用';
}

function evidenceCallStatus(call: LiveEvidence['calls'][number]): string {
  const label = callStatusLabel[call.status] ?? '状态无数据';
  return call.http_status == null ? label : `${label} · HTTP ${call.http_status}`;
}

export const LiveExperience: React.FC<{
  session: SessionConfig;
  data: LiveSessionData;
  route: ScreenRoute;
  onSearch: (query: string) => void;
  onNavigate: (route: ScreenRoute) => void;
  onStarted: (started: StartedSession) => void;
}> = ({ session, data, route, onSearch, onNavigate, onStarted }) => {
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [revealedHints, setRevealedHints] = useState<Record<number, string>>({});
  const [expandedAssertionId, setExpandedAssertionId] = useState<string | null>(null);
  const [expandedCallIndex, setExpandedCallIndex] = useState<number | null>(null);
  const review = data.practice.review ?? data.dashboard.review;
  const report = data.report;
  const expandedAssertion = expandedAssertionId
    ? data.evidence?.assertions.find((item) => item.id === expandedAssertionId)
    : undefined;
  const failed = report?.assertions.filter((item) => item.state === 'fail') ?? [];
  const blocked = report?.assertions.filter((item) => item.state === 'blocked') ?? [];
  const unscored = report?.assertions.filter((item) => item.state === 'unscored') ?? [];
  const passed = report?.assertions.filter((item) => item.state === 'pass') ?? [];
  const hasJudgment = failed.length + blocked.length + unscored.length + passed.length > 0;
  // 判定可信度（与分数分层）：参考结果不给「全部通过」的结论，也不计入掌握度
  const reference = report?.verification?.level === 'reference';
  // 两种“没判”不能合并成“未判定”：blocked 是流程没跑完（可归因），
  // unscored 是平台缺证据（禁止归因）。分开数、分开写。
  const resultLine = [
    failed.length ? `${failed.length} 项未通过` : '',
    blocked.length ? `${blocked.length} 项没跑完` : '',
    unscored.length ? `${unscored.length} 项证据不足` : '',
  ].filter(Boolean).join('，') || (passed.length ? (reference ? '产物全对，仅作参考' : '全部通过') : '暂无判定结果');
  const issueGroups = ([
    { state: 'fail' as const, label: '未通过', items: failed },
    { state: 'blocked' as const, label: '没跑完', items: blocked },
    { state: 'unscored' as const, label: '证据不足', items: unscored },
  ]).filter((group) => group.items.length > 0);
  const reviewCount = review?.today.length ?? 0;
  // 首页「下一步」只在下结论可信时才说“短板”：作废/不合格/仅参考/不计掌握度的结果
  // 都可能是评测本身的问题，不能拿去推能力缺口。技能名只取报告下发的中文标签。
  const skillGap = (() => {
    if (!report || report.score.voided || report.score.disqualified) return null;
    if (report.verification?.enters_mastery === false) return null;
    if (report.report_attribution?.counts_toward_mastery === false) return null;
    const gap = report.skill_gaps?.[0];
    if (!gap) return null;
    return report.display_labels?.skills?.[gap.skill_id] ?? null;
  })();
  const nextTask = data.practice.next;
  const sessionUrl = `${session.baseUrl.replace(/\/$/, '')}/s/${encodeURIComponent(session.token)}`;
  const reviewCards: TaskDeckCard[] = reviewCount ? review!.today.map((item, index) => ({
    id: index === 0 ? 'today' : `review-${item.review_id}`,
    tone: index === 0 ? 'today' : 'review',
    label: index === 0 ? '今天' : index === 1 ? '复习' : `复习 ${index + 1}`,
    status: item.overdue_text,
    title: item.task_title ?? item.skill,
    subtitle: item.task_title ? `${item.kind_label} · ${item.skill}` : item.kind_label,
    action: '查看复习',
    onAction: () => onNavigate('reminder'),
  })) : [(() => {
    if (!report) return {
      id: 'today', tone: 'today' as const, label: '今天', status: '进行中',
      title: data.dashboard.current_task?.title ?? '继续当前题目',
      action: '继续做题',
      onAction: () => onNavigate('workspace'),
    };
    if (nextTask) return {
      id: 'today', tone: 'today' as const, label: '今天',
      status: skillGap ? '下一步 · 补短板' : '下一题',
      title: nextTask.title,
      subtitle: skillGap ? `短板：${skillGap}` : undefined,
      action: '前往练习',
      onAction: () => onNavigate('journey'),
    };
    if (skillGap) return {
      id: 'today', tone: 'today' as const, label: '今天', status: '下一步',
      title: `去题库补「${skillGap}」`,
      action: '浏览题库',
      onAction: () => onNavigate('catalog'),
    };
    return {
      id: 'today', tone: 'today' as const, label: '今天', status: '可继续练习',
      title: '当前题目暂无下一档',
      action: '浏览题库',
      onAction: () => onNavigate('catalog'),
    };
  })()];
  const homeCards: TaskDeckCard[] = [
    reviewCards[0],
    ...(report ? [{ id: 'past', tone: 'past' as const, label: '上次', metric: report.score.voided || !hasJudgment ? undefined : percent(report.score.ratio), status: report.score.voided ? '本次不计分' : !hasJudgment ? '无判定结果' : report.report_attribution?.counts_toward_mastery === false ? '不计入掌握度' : undefined, title: report.score.voided ? '结果已作废' : report.score.disqualified ? '结果不合格' : '练习结果', subtitle: report.score.voided ? '本次结果不计入成绩' : resultLine, action: '查看报告', onAction: () => onNavigate('report') }] : []),

    ...(nextTask && reviewCount ? [{ id: 'next', tone: 'next' as const, label: '接下来', title: nextTask.title, subtitle: skillGap ? `短板：${skillGap}` : undefined, action: '查看题目', onAction: () => onNavigate('journey') }] : []),
    ...(data.transfer?.candidate ? [{ id: 'transfer', tone: 'transfer' as const, label: '换题', title: data.transfer.candidate.title, action: '查看题目', onAction: () => onNavigate('transfer') }] : []),
  ];

  const [catalog, setCatalog] = useState<CatalogData>();
  useEffect(() => {
    if (route !== 'home' && route !== 'journey') return;
    let active = true;
    setCatalog(undefined);
    loadCatalog(session).then(result => {
      if (active) setCatalog(result);
    }).catch(() => { /* 题库不可用时仍可继续练习。 */ });
    return () => { active = false; };
  }, [session, route, data.dashboard]);

  const tasks = (catalog?.chapters ?? catalog?.sections ?? []).flatMap(group => group.tasks);
  const history = data.dashboard.history ?? [];
  const heatWeeks = history.length ? buildHeatWeeks(history) : [];

  // 同一道题开过几次就有几条会话。按题号去重，保留最新一条并记住次数：
  // 次数本身是信息（来回做过几轮），重复的题号不是。
  const recentByTask = (() => {
    const seen = new Map<string, { task_id: string; submitted: boolean; count: number }>();
    for (const item of data.dashboard.recent_sessions) {
      const previous = seen.get(item.task_id);
      seen.set(item.task_id, {
        task_id: item.task_id,
        submitted: item.submitted,
        count: (previous?.count ?? 0) + 1,
      });
    }
    return [...seen.values()].reverse();
  })();

  const run = async (action: () => Promise<StartedSession>) => {
    setBusy(true);
    setActionError(null);
    try {
      const result = await action();
      // 新会话和旧会话是同一个人，但报告、复习和“下一步”都挂在会话上；
      // 不切过去的话，学生做完新题回来仍看到旧会话，报告永远不出现。
      onStarted(result);
    } catch (error) {
      setActionError(error instanceof Error ? error.message : '领取失败');
    } finally {
      setBusy(false);
    }
  };

  const reveal = async (level: number) => {
    setBusy(true);
    setActionError(null);
    try {
      const result = await revealHintStep(session, level);
      setRevealedHints((previous) => ({ ...previous, [result.level]: result.text }));
    } catch (error) {
      setActionError(error instanceof Error ? error.message : '领取提示失败');
    } finally {
      setBusy(false);
    }
  };

  const actionFeedback = actionError && <p role="alert" className="live-feedback live-feedback--error">{actionError}</p>;

  useEffect(() => {
    if (route !== 'evidence' || !data.evidence?.trace_available) return;
    const firstCallIndex = expandedAssertion?.call_indices[0];
    if (firstCallIndex == null) return;
    const frame = window.requestAnimationFrame(() => {
      document.getElementById(`evidence-call-${firstCallIndex}`)?.scrollIntoView({ block: 'nearest' });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [expandedAssertion, route, data.evidence]);

  if (route === 'home') return <div className="live-stack live-dashboard">
    <section className="welcome">
      <h1><span>Agent</span> 练习场</h1>
      <form role="search" onSubmit={e => { e.preventDefault(); onSearch(String(new FormData(e.currentTarget).get('q') ?? '')); }}>
        <svg width="21" height="21" viewBox="0 0 24 24" stroke="currentColor" fill="none" strokeWidth="2"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></svg>
        <input name="q" aria-label="搜索题库" placeholder="搜索题目、技能或章节" />
        <button>搜索</button>
      </form>
    </section>
    <div className="study-focus">
      <section>
        <small>{homeCards[0].label} · {homeCards[0].status}</small>
        <h2>{homeCards[0].title}</h2>
        <Button onClick={homeCards[0].onAction}>{homeCards[0].action}　→</Button>
        {homeCards.slice(1).map(card => <button className="study-link" key={card.id} title={card.title} onClick={card.onAction}>{card.label} · {card.action}</button>)}
      </section>
      <section className="study-summary">
        <h2>学习进度</h2>
        {catalog && <><p><b>{catalog.stats.passed}</b> / {catalog.stats.total} 题满分通过</p>
          <progress aria-label="总进度" value={catalog.stats.passed} max={catalog.stats.total || 1}/></>}
        <button onClick={() => onNavigate('reminder')}>待复习 {reviewCount} 项 →</button>
        {data.dashboard.latest_submission && <button onClick={() => onNavigate('report')}>上次成绩 {percent(data.dashboard.latest_submission.score_ratio)}</button>}
      </section>
    </div>
    {catalog?.chapters?.length ? <section className="chapter-status">
        <header><h2>章节进度</h2><button onClick={() => onSearch('')}>进入题库 →</button></header>
        {catalog.chapters.map(ch => <div key={ch.id}>
          <span>{ch.title}</span><small>{ch.passed} / {ch.total}</small>
          <progress aria-label={ch.title} value={ch.passed} max={ch.total || 1} />
        </div>)}
      </section> : null}
    {recentByTask.length > 0 && <section className="home-recent">
        <h2>最近练习 · 累计练过 {data.dashboard.trained_tasks ?? recentByTask.length} 题</h2>
        {/* 同一道题开过几次就有几条会话，原样列出来是几条一样的题号。
            按题号去重、只留最新一条，并写明开过几次——次数本身是信息。 */}
        <ul>{recentByTask.slice(0, 5).map((item) => <li key={item.task_id}>
          <b title={item.task_id}>{tasks.find(task => task.task_id === item.task_id)?.title ?? item.task_id}</b>
          <span>{item.count > 1 ? `开过 ${item.count} 次 · ` : ''}{item.submitted ? '已交卷' : '未交卷'}</span>
        </li>)}</ul>
      </section>}
    {history.length > 0 && <section className="home-record" aria-label="近 12 周战绩">
      <div className="home-record__head">
        <h2>战绩</h2>
        <span>近 12 周 · {history.length} 次交卷</span>
      </div>
      <div className="home-heatmap" role="img" aria-label={`近 12 周共 ${history.length} 次有效交卷，颜色越亮分数越高`}>
        {heatWeeks.map((week, weekIndex) => <div className="home-heatmap__week" key={weekIndex}>
          {week.map((day) => <span
            key={day.key}
            className={`heat-cell${day.future ? ' is-future' : ''}${day.level >= 0 ? ` heat-cell--l${day.level}` : ''}`}
            title={day.label || undefined}
          />)}
        </div>)}
      </div>
    </section>}
    {data.dashboard.skill_states.length > 0 && <section className="home-profile" aria-label="能力画像">
      <div className="home-profile__head">
        <h2>能力画像</h2>
        <span>{data.dashboard.skill_states.length} 项掌握度</span>
      </div>
      <div className="home-profile__list">
        {data.dashboard.skill_states.map((skill) => {
          const pct = Math.max(0, Math.min(100, Math.round(skill.p_raw * 100)));
          return <div key={skill.skill_id} className="home-profile__item">
            <div className="home-profile__label"><span>{skill.name}</span><strong>{pct}%</strong></div>
            <span className="home-profile__bar" role="img" aria-label={`${skill.name}掌握度 ${pct}%`}><i style={{ width: `${pct}%` }} /></span>
          </div>;
        })}
      </div>
    </section>}
  </div>;

  if (route === 'report') return <div className="live-stack phosphor">
    <header className="live-page-header"><h1>报告</h1></header>
    {!report ? <Card className="live-empty"><h2>还没有报告</h2><p>完成这道题后再来看。</p><Button onClick={() => onNavigate('workspace')}>继续做题</Button></Card> : <>
      <ReportSummary
        score={report.score.voided || !hasJudgment ? '—' : percent(report.score.ratio)}
        scoreLabel={report.score.voided ? '本次不计分' : reference ? '产物得分（参考）' : hasJudgment ? '本次得分' : '暂无判定结果'}
        result={report.score.voided ? '本次结果已作废' : report.score.disqualified ? '本次结果不合格' : resultLine}
      />
      <p className="live-feedback">这一页判的是本次的调用序列与写出的产物。</p>
      <p className="live-feedback">
        来源：{report.submission.provenance === 'session_ledger'
          ? '平台账本（每次工具调用由服务端记录）。'
          : '自报（未对账）——调用记录由提交方提供，平台没有逐条核对过。'}
      </p>
      {report.verification &&
        <p className="live-feedback" role="status"><strong>{report.verification.label}</strong>：{report.verification.note}</p>}
      {report.report_attribution?.counts_toward_mastery === false &&
        <p className="live-feedback" role="status">本次结果不计入掌握度，不能仅凭这次分数判断能力。</p>}
      <VerdictStrip assertions={report.assertions} />
      {report.annotations?.map((item) => <p key={item.code} className="live-feedback">{item.text}</p>)}
      {issueGroups.map((group) => <section key={group.state} className="live-report-section">
        <h2>{group.label}</h2>
        <div className="live-issue-list">{group.items.map((item) => <details key={item.id} className="live-issue">
          <summary><AssertionMark state={item.state} size={20} /><span className="live-issue__title">{item.title}</span><ChevronIcon /></summary>
          <div className="live-issue__detail">
            {group.state === 'unscored'
              ? <p>这一项这次没判——缺的是证据，不是你会不会。</p>
              : <>
                {group.state === 'blocked' && <p>这一项没跑完，请结合本次记录查看原因。</p>}
                {item.pattern_notes?.map((note, index) => <React.Fragment key={index}>
                  <p>{note.text}</p>
                  {note.hint && <p className="live-issue__hint">下一步：{note.hint}</p>}
                </React.Fragment>)}
                <DiffViewer diffs={item.evidence?.extra?.diffs} fieldLabels={report.display_labels?.fields ?? {}} />
              </>}
          </div>
        </details>)}</div>
      </section>)}
      {passed.length > 0 && <details className="live-disclosure live-passed"><summary><span>已通过 {passed.length} 项</span><ChevronIcon /></summary>
        <ul>{passed.map((item) => <li key={item.id}>{item.title}</li>)}</ul>
      </details>}
      <div className="live-footer-links"><button type="button" onClick={() => onNavigate('evidence')}>查看练习过程 <span aria-hidden="true">→</span></button>
        <a href={`${sessionUrl}/report`} target="_blank" rel="noreferrer">完整报告 <span aria-hidden="true">↗</span></a></div>
    </>}
  </div>;

  if (route === 'journey') return <div className="live-stack">
    <header className="live-page-header"><h1>练习</h1></header>
    {report ? data.practice.next ? <PracticeCard label="下一题" title={data.practice.next.title}>
      <Button disabled={busy} onClick={() => run(() => startPractice(session, { kind: 'next' }))}>开始练习 <span aria-hidden="true">→</span></Button>
    </PracticeCard> : <Card className="live-empty"><h2>当前题目暂无下一档</h2><Button onClick={() => onNavigate('catalog')}>浏览题库 <span aria-hidden="true">→</span></Button></Card>
      : <PracticeCard title="继续当前题目"><Button onClick={() => onNavigate('workspace')}>继续做题 <span aria-hidden="true">→</span></Button></PracticeCard>}
    {reviewCount > 0 && <button className="live-quiet-row" type="button" onClick={() => onNavigate('reminder')}><span>今日复习</span><strong>{reviewCount} 项</strong><ArrowIcon /></button>}
    <button className="live-quiet-row" type="button" onClick={() => onNavigate('catalog')}><span>浏览全部题目</span><ArrowIcon /></button>
    {(data.transfer?.candidate || report || data.hints?.levels.some((item) => item.available)) && <details className="live-disclosure live-more">
      <summary><span>更多方式</span><ChevronIcon /></summary>
      <div className="live-more__items">
        {!report && data.hints?.levels.some((item) => item.available) && <button type="button" onClick={() => onNavigate('hints')}>查看提示 <ArrowIcon /></button>}
        {data.transfer?.candidate && <button type="button" onClick={() => onNavigate('transfer')}>换题试试 <ArrowIcon /></button>}
        {report && <button type="button" onClick={() => onNavigate('feynman')}>复盘思路 <ArrowIcon /></button>}
      </div>
    </details>}
    {(!data.hints || !data.transfer) && <p className="live-feedback" role="status">部分练习方式暂不可用，请稍后重新打开页面。</p>}
    {actionFeedback}
  </div>;

  if (route === 'training') return <div className="live-stack">
    <header className="live-page-header"><h1>下一题</h1><Button variant="secondary" onClick={() => onNavigate('journey')}>返回</Button></header>
    {data.practice.next ? <Card className="live-next-card"><span className="live-eyebrow">接下来</span><h2>{data.practice.next.title}</h2>
      <Button disabled={busy} onClick={() => run(() => startPractice(session, { kind: 'next' }))}>开始练习 <span aria-hidden="true">→</span></Button>
    </Card> : <Card className="live-empty"><h2>还没有下一题</h2><p>{report ? '试试其他练习方式。' : '先完成手上的题目。'}</p></Card>}
    {actionFeedback}
  </div>;

  if (route === 'reminder') return <div className="live-stack">
    <header className="live-page-header"><h1>复习</h1></header>
    {!review ? <Card className="live-empty"><h2>复习数据暂不可用</h2><p>稍后重新打开页面查看。</p></Card> : review.empty ? <Card className="live-empty"><h2>{review.headline}</h2><p>去练习新题目，积累复习内容吧。</p><Button onClick={() => onNavigate('journey')}>去练习 <span aria-hidden="true">→</span></Button></Card> :
      <ReviewQueue
        tasks={review.today.map((item) => ({
          id: item.review_id,
          title: item.task_title ?? item.skill,
          due: item.overdue_text,
          available: !!item.task_id,
        }))}
        busy={busy}
        onStart={(id) => run(() => startPractice(session, { kind: 'review', review_id: id }))}
      />}
    {actionFeedback}
  </div>;

  if (route === 'evidence') return <div className="live-stack">
    <header className="page-heading"><h1>证据与轨迹</h1><Button variant="secondary" onClick={() => onNavigate('report')}>返回报告</Button></header>
    {!report ? <Card className="live-empty">
      <h2>这条会话还没有交卷</h2>
      <p>练习过程要在交卷之后才有——这里会列出每一步工具调用，以及每条判定检视了哪几步。</p>
      <div className="report-actions">
        <Button onClick={() => onNavigate('catalog')}>去题库选题 <span aria-hidden="true">→</span></Button>
        <Button variant="secondary" onClick={() => onNavigate('workspace')}>继续这道题</Button>
      </div>
    </Card> : !data.evidence ? <Card className="live-empty">
      <h2>证据地图暂不可用</h2>
      <p>报告已生成，但当前无法读取证据地图，请稍后重试。</p>
    </Card> : <>
      <Card><h2>工具调用 · {data.evidence.calls.length} 步</h2>
        {!data.evidence.trace_available && <p>这份报告没有完整、可信的调用轨迹。</p>}
        <div className="live-skill-list evidence-call-list">{data.evidence.calls.map((call) => {
          const reviewedBy = data.evidence!.assertions.filter((item) => item.call_indices.includes(call.call_index));
          const isExpanded = expandedCallIndex === call.call_index;
          const isLinked = !!data.evidence!.trace_available && !!expandedAssertion?.call_indices.includes(call.call_index);
          return <div
            id={`evidence-call-${call.call_index}`}
            key={call.call_index}
            className={`evidence-call${isLinked ? ' is-linked' : ''}${isExpanded ? ' is-expanded' : ''}`}
          >
            <button
              type="button"
              className="evidence-call__button"
              aria-expanded={isExpanded}
              aria-controls={`evidence-call-assertions-${call.call_index}`}
              onClick={() => setExpandedCallIndex((current) => current === call.call_index ? null : call.call_index)}
            >
              <span className="evidence-call__name">
                <span>第 {call.call_index} 步 · {call.name}</span>
                <small>{reviewedBy.length ? `${reviewedBy.length} 条判定检视了这一步` : '查看判定关联'}</small>
              </span>
              <span className="evidence-call__status">
                <Tag tone={call.status === 'success' ? 'pass' : 'warn'}>{evidenceCallStatus(call)}</Tag>
                <ChevronIcon />
              </span>
            </button>
            {isExpanded && <div id={`evidence-call-assertions-${call.call_index}`} className="evidence-call__assertions">
              <p>{reviewedBy.length ? '被这些断言用于判定：' : '没有带调用编号的断言引用这一步。'}</p>
              {reviewedBy.length > 0 && <ul>{reviewedBy.map((item) => <li key={item.id}>
                <div><code>{item.id}</code><span>{item.title}</span></div>
                <Tag tone={ASSERTION_TONE[item.state]}>{ASSERTION_LABEL[item.state]}</Tag>
              </li>)}</ul>}
            </div>}
          </div>;
        })}</div>
      </Card>
      {data.evidence.assertions.map((item) => {
        const isExpanded = expandedAssertionId === item.id;
        const linkedCalls = item.call_indices.map((callIndex) => ({
          callIndex,
          call: data.evidence!.calls.find((candidate) => candidate.call_index === callIndex),
        }));
        return <Card key={item.id} className="evidence-assertion">
          <div className="live-row"><h2>{item.title}</h2><Tag tone={ASSERTION_TONE[item.state]}>{ASSERTION_LABEL[item.state]}</Tag></div>
          {item.state === 'unscored'
            ? <p>这项缺少可判定的证据，不作错误归因。</p>
            : data.evidence!.trace_available && (item.call_indices.length > 0 ? <>
              <button
                type="button"
                className="evidence-assertion__toggle"
                aria-expanded={isExpanded}
                aria-controls={`evidence-assertion-calls-${item.id}`}
                onClick={() => setExpandedAssertionId((current) => current === item.id ? null : item.id)}
              >
                <span>关联调用：第 {item.call_indices.join('、')} 步</span>
                <span>{isExpanded ? '收起' : '查看调用'} <ChevronIcon /></span>
              </button>
              {isExpanded && <div id={`evidence-assertion-calls-${item.id}`} className="evidence-assertion__calls">
                <p>这条判定实际检视了：</p>
                <ul>{linkedCalls.map(({ callIndex, call }) => <li key={callIndex}>
                  <span><strong>第 {callIndex} 步</strong><code>{call?.name ?? '调用详情未包含在报告中'}</code></span>
                  {call && <span>{evidenceCallStatus(call)}</span>}
                </li>)}</ul>
              </div>}
            </> : <p className="evidence-assertion__source">{assertionSourceNote(item)}</p>)}
        </Card>;
      })}
    </>}
  </div>;

  if (route === 'hints') return <div className="live-stack">
    <header className="page-heading"><h1>渐进提示</h1><Button variant="secondary" onClick={() => onNavigate('journey')}>返回</Button></header>
    {!data.hints && <Card><h2>提示数据暂不可用</h2><p>稍后重新打开页面查看。</p></Card>}
    {data.hints?.levels.map((item) => <Card key={item.level}>
      <div className="live-row"><h2>第 {item.level} 级提示</h2><Tag tone={item.used || revealedHints[item.level] ? 'pass' : 'neutral'}>{item.used || revealedHints[item.level] ? '已领取' : '未领取'}</Tag></div>
      {revealedHints[item.level] ? <p>{revealedHints[item.level]}</p> : <Button variant="secondary" disabled={busy || !item.available || (item.level > 1 && !data.hints?.levels.some((previous) => previous.level === item.level - 1 && (previous.used || !!revealedHints[previous.level])))} onClick={() => reveal(item.level)}>
        {!item.available ? '这道题暂无提示' : item.level > 1 && !data.hints?.levels.some((previous) => previous.level === item.level - 1 && (previous.used || !!revealedHints[previous.level])) ? '请先领取上一级' : item.used ? '查看已领取的提示' : '领取提示'}
      </Button>}
    </Card>)}
    {actionError && <p role="alert" className="live-feedback live-feedback--error">{actionError}</p>}
  </div>;

  if (route === 'transfer') return <div className="live-stack">
    <header className="live-page-header"><h1>换题试试</h1><Button variant="secondary" onClick={() => onNavigate('journey')}>返回</Button></header>
    <Card className="live-next-card"><span className="live-eyebrow">新题型</span><h2>{!data.transfer ? '换题数据暂不可用' : data.transfer.candidate?.title ?? '暂时没有合适的题目'}</h2>
      {data.transfer?.candidate && <Button disabled={busy} onClick={() => run(() => startTransfer(session))}>开始练习 <span aria-hidden="true">→</span></Button>}
    </Card>
    {actionFeedback}
  </div>;

  if (route === 'feynman') return <RecallPage session={session} onBack={() => onNavigate('journey')} />;

  return null;
};

export const ArrowIcon = () => <svg className="live-arrow" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M5 12h14m-6-6 6 6-6 6" /></svg>;
export const ChevronIcon = () => <svg className="live-chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m8 10 4 4 4-4" /></svg>;
