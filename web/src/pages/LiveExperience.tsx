import React, { useEffect, useRef, useState } from 'react';
import { PracticeCard, ReportSummary, ReviewQueue } from '../components/ExperiencePanels';
import { Button, Card, Tag } from '../components/Primitives';
import { TaskDeck, type TaskDeckCard } from '../components/TaskDeck';
import { DiffViewer } from '../components/DiffViewer';
import {
  revealHintStep,
  startPractice,
  startTransfer,
  type LiveSessionData,
  type SessionConfig,
  type StartedSession,
} from '../services/arenaApi';
import type { AssertionState, ScreenRoute } from '../types/arena';

const STATE_LABEL: Record<AssertionState, string> = {
  pass: '通过', fail: '未通过', blocked: '受阻', unscored: '未计分',
};
const STATE_TONE: Record<AssertionState, 'pass' | 'fail' | 'warn' | 'neutral'> = {
  pass: 'pass', fail: 'fail', blocked: 'warn', unscored: 'neutral',
};

function percent(ratio: number): string {
  return `${Math.round(ratio * 100)}%`;
}

function readable(value: unknown): string {
  if (value == null) return '暂无记录';
  return typeof value === 'string' ? value : JSON.stringify(value, null, 2) ?? String(value);
}

export const LiveExperience: React.FC<{
  session: SessionConfig;
  data: LiveSessionData;
  route: ScreenRoute;
  onNavigate: (route: ScreenRoute) => void;
  onStarted: (started: StartedSession) => void;
}> = ({ session, data, route, onNavigate, onStarted }) => {
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [revealedHints, setRevealedHints] = useState<Record<number, string>>({});
  const [skillsOpen, setSkillsOpen] = useState(false);
  const skillsRef = useRef<HTMLDivElement>(null);
  const skillsListRef = useRef<HTMLDivElement>(null);
  const review = data.practice.review ?? data.dashboard.review;
  const report = data.report;
  const issues = report?.assertions.filter((item) => item.state !== 'pass') ?? [];
  const passed = report?.assertions.filter((item) => item.state === 'pass') ?? [];
  const failedCount = issues.filter((item) => item.state === 'fail').length;
  const pendingCount = issues.length - failedCount;
  const resultLine = failedCount
    ? `${failedCount} 项未通过${pendingCount ? `，${pendingCount} 项未判定` : ''}`
    : pendingCount ? `${pendingCount} 项未判定` : '全部通过';
  const reviewCount = review?.today.length ?? 0;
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
  })) : [{
    id: 'today', tone: 'today', label: '今天', status: report ? '下一题' : '进行中',
    title: report ? (data.practice.next?.title ?? '这组题已完成') : '继续当前题目',
    action: report ? '前往练习' : '继续做题',
    onAction: () => report ? onNavigate('journey') : window.open(sessionUrl, '_blank', 'noopener,noreferrer'),
  }];
  const homeCards: TaskDeckCard[] = [
    reviewCards[0],
    ...(report ? [{ id: 'past', tone: 'past' as const, label: '上次', metric: percent(report.score.ratio), title: report.score.voided ? '结果已作废' : report.score.disqualified ? '结果不合格' : '练习结果', subtitle: resultLine, action: '查看报告', onAction: () => onNavigate('report') }] : []),
    ...reviewCards.slice(1),
    ...(data.practice.next && reviewCount ? [{ id: 'next', tone: 'next' as const, label: '接下来', title: data.practice.next.title, action: '查看题目', onAction: () => onNavigate('journey') }] : []),
    ...(data.transfer.candidate ? [{ id: 'transfer', tone: 'transfer' as const, label: '换题', title: data.transfer.candidate.title, action: '查看题目', onAction: () => onNavigate('transfer') }] : []),
  ];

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

  // 展开「掌握情况」时，内容会从按钮下方长出来，而 fixed 底栏盖住列表；
  // 用户得自己往下滑。等展开动画基本结束后，只滚“刚好够”的距离，把整块折进底栏上方。
  useEffect(() => {
    if (!skillsOpen) return;
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const timer = window.setTimeout(() => {
      const section = skillsRef.current;
      const list = skillsListRef.current;
      if (!section || !list || !section.classList.contains('is-open')) return;
      const summary = section.querySelector<HTMLElement>('.live-disclosure__summary');
      if (!summary) return;
      const nav = document.querySelector<HTMLElement>('.apple-bottom-nav-wrap');
      const navTop = nav ? nav.getBoundingClientRect().top : window.innerHeight - 84;
      const finalBottom = section.getBoundingClientRect().top + summary.offsetHeight + list.scrollHeight + 12;
      const overflow = finalBottom + 12 - navTop;
      if (overflow <= 0) return;
      window.scrollBy({ top: overflow, behavior: reduced ? 'auto' : 'smooth' });
    }, reduced ? 0 : 260);
    return () => window.clearTimeout(timer);
  }, [skillsOpen]);

  if (route === 'home') return <div className="live-stack live-dashboard">
    <TaskDeck cards={homeCards} />
    {data.dashboard.skill_states.length > 0 && <div ref={skillsRef} className={`live-disclosure${skillsOpen ? ' is-open' : ''}`}>
      <button type="button" className="live-disclosure__summary" aria-expanded={skillsOpen} aria-controls="home-skill-list" onClick={() => setSkillsOpen((open) => !open)}>
        <span>掌握情况</span>
        <span className="live-disclosure__meta">{data.dashboard.skill_states.length} 项 <ChevronIcon /></span>
      </button>
      <div id="home-skill-list" className="live-disclosure__clip" aria-hidden={!skillsOpen}>
        <div ref={skillsListRef} className="live-skill-list">{data.dashboard.skill_states.map((skill) => <div key={skill.skill_id}><span>{skill.name}</span><strong>{percent(skill.p_raw)}</strong></div>)}</div>
      </div>
    </div>}
  </div>;

  if (route === 'report') return <div className="live-stack">
    <header className="live-page-header"><h1>报告</h1></header>
    {!report ? <Card className="live-empty"><h2>还没有报告</h2><p>完成这道题后再来看。</p><a className="live-text-action" href={sessionUrl} target="_blank" rel="noreferrer">继续做题 <span aria-hidden="true">↗</span></a></Card> : <>
      <ReportSummary
        score={percent(report.score.ratio)}
        result={report.score.voided ? '本次结果已作废' : report.score.disqualified ? '本次结果不合格' : resultLine}
      />
      {issues.length > 0 && <section className="live-report-section"><h2>{pendingCount ? '未通过与未判定' : '未通过'}</h2>
        <div className="live-issue-list">{issues.map((item) => <details key={item.id} className="live-issue">
          <summary><span className={`live-state-dot live-state-dot--${item.state}`} aria-hidden="true" /><span className="live-issue__title">{item.title}{pendingCount > 0 && <small>{STATE_LABEL[item.state]}</small>}</span><ChevronIcon /></summary>
          <div className="live-issue__detail">
            {item.note && <p>{item.note}</p>}
            {item.evidence?.observed !== undefined && <div className="live-evidence"><span>观察到的情况</span><pre>{readable(item.evidence.observed)}</pre></div>}
            <DiffViewer diffs={item.evidence?.extra?.diffs} />
          </div>
        </details>)}</div>
      </section>}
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
    </PracticeCard> : <Card className="live-empty"><h2>这组题已完成</h2></Card>
      : <PracticeCard title="继续当前题目"><a className="apple-btn apple-btn--primary" href={sessionUrl} target="_blank" rel="noreferrer">继续做题 <span aria-hidden="true">↗</span></a></PracticeCard>}
    {reviewCount > 0 && <button className="live-quiet-row" type="button" onClick={() => onNavigate('reminder')}><span>今日复习</span><strong>{reviewCount} 项</strong><ArrowIcon /></button>}
    <a className="live-quiet-row" href={`${sessionUrl}/problems`} target="_blank" rel="noreferrer" style={{ textDecoration: 'none' }}><span>浏览全部题目</span><ArrowIcon /></a>
    {(data.transfer.candidate || report || data.hints.levels.some((item) => item.available)) && <details className="live-disclosure live-more">
      <summary><span>更多方式</span><ChevronIcon /></summary>
      <div className="live-more__items">
        {!report && data.hints.levels.some((item) => item.available) && <button type="button" onClick={() => onNavigate('hints')}>查看提示 <ArrowIcon /></button>}
        {data.transfer.candidate && <button type="button" onClick={() => onNavigate('transfer')}>换题试试 <ArrowIcon /></button>}
        {report && <button type="button" onClick={() => onNavigate('feynman')}>复盘思路 <ArrowIcon /></button>}
      </div>
    </details>}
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
    {!review || review.empty ? <Card className="live-empty"><h2>{review?.headline ?? '今日暂无复习安排'}</h2><p>去练习新题目，积累复习内容吧。</p><Button onClick={() => onNavigate('journey')}>去练习 <span aria-hidden="true">→</span></Button></Card> :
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
    {!data.evidence ? <Card><h2>尚无证据地图</h2><p>当前会话交卷后才会生成。</p></Card> : <>
      <Card><h2>工具调用 · {data.evidence.calls.length} 步</h2>
        {!data.evidence.trace_available && <p>这份报告没有完整、可信的调用轨迹。</p>}
        <div className="live-skill-list">{data.evidence.calls.map((call) => <div key={call.call_index}>
          <span>#{call.call_index} {call.name}</span><Tag tone={call.status === 'success' ? 'pass' : 'warn'}>{call.status}</Tag>
        </div>)}</div>
      </Card>
      {data.evidence.assertions.map((item) => <Card key={item.id}>
        <div className="live-row"><h2>{item.title}</h2><Tag tone={STATE_TONE[item.state]}>{STATE_LABEL[item.state]}</Tag></div>
        <p>{item.call_indices.length ? `关联调用：${item.call_indices.join('、')}` : '没有可确认的调用关联'}</p>
        {item.note && <p>{item.note}</p>}
      </Card>)}
    </>}
  </div>;

  if (route === 'hints') return <div className="live-stack">
    <header className="page-heading"><h1>渐进提示</h1><Button variant="secondary" onClick={() => onNavigate('journey')}>返回</Button></header>
    {data.hints.levels.map((item) => <Card key={item.level}>
      <div className="live-row"><h2>第 {item.level} 级提示</h2><Tag tone={item.used || revealedHints[item.level] ? 'pass' : 'neutral'}>{item.used || revealedHints[item.level] ? '已领取' : '未领取'}</Tag></div>
      {revealedHints[item.level] ? <p>{revealedHints[item.level]}</p> : <Button variant="secondary" disabled={busy || !item.available || (item.level > 1 && !data.hints.levels.some((previous) => previous.level === item.level - 1 && (previous.used || !!revealedHints[previous.level])))} onClick={() => reveal(item.level)}>
        {!item.available ? '这道题暂无提示' : item.level > 1 && !data.hints.levels.some((previous) => previous.level === item.level - 1 && (previous.used || !!revealedHints[previous.level])) ? '请先领取上一级' : item.used ? '查看已领取的提示' : '领取提示'}
      </Button>}
    </Card>)}
    {actionError && <p role="alert" className="live-feedback live-feedback--error">{actionError}</p>}
  </div>;

  if (route === 'transfer') return <div className="live-stack">
    <header className="live-page-header"><h1>换题试试</h1><Button variant="secondary" onClick={() => onNavigate('journey')}>返回</Button></header>
    <Card className="live-next-card"><span className="live-eyebrow">新题型</span><h2>{data.transfer.candidate?.title ?? '暂时没有合适的题目'}</h2>
      {data.transfer.candidate && <Button disabled={busy} onClick={() => run(() => startTransfer(session))}>开始练习 <span aria-hidden="true">→</span></Button>}
    </Card>
    {actionFeedback}
  </div>;

  if (route === 'feynman') return <div className="live-stack">
    <header className="live-page-header"><h1>复盘思路</h1><Button variant="secondary" onClick={() => onNavigate('journey')}>返回</Button></header>
    <Card className="live-empty"><h2>{report ? '回想这道题的关键步骤' : '做完题目后再复盘'}</h2>
      {report && <a className="live-text-action" href={`${sessionUrl}/report`} target="_blank" rel="noreferrer">打开复盘 <span aria-hidden="true">↗</span></a>}
    </Card>
  </div>;

  return null;
};

export const ArrowIcon = () => <svg className="live-arrow" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M5 12h14m-6-6 6 6-6 6" /></svg>;
export const ChevronIcon = () => <svg className="live-chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m8 10 4 4 4-4" /></svg>;
