import React, { useEffect, useState } from 'react';
import { PracticeCard, ReportSummary, ReviewQueue } from '../components/ExperiencePanels';
import { Button, Card, Tag } from '../components/Primitives';
import { ASSERTION_LABEL, ASSERTION_TONE } from '../components/assertionState';
import { FirstMission, ParameterDrill, WeatherIcon } from '../components/FirstMission';
import { DiffViewer } from '../components/DiffViewer';
import { AssertionMark } from '../components/AssertionMark';
import { VerdictStrip } from '../components/VerdictStrip';
import { RecallPage } from './RecallPage';
import '../styles/phosphor.css';
import {
  startCatalogTask,
  revealHintStep,
  startPractice,
  startTransfer,
  type LiveSessionData,
  type SessionConfig,
  type StartedSession,
} from '../services/arenaApi';
import { StudyRecord } from '../components/StudyRecord';
import { TaskTitle } from '../components/TaskTitle';
import type { ScreenRoute } from '../types/arena';

type LiveEvidence = NonNullable<LiveSessionData['evidence']>;

function percent(ratio: number): string {
  return `${Math.round(ratio * 100)}%`;
}

const callStatusLabel: Record<string, string> = {
  success: '成功',
  error: '失败',
  timeout: '超时',
};

const passedLabels: Record<string, string> = {
  R1_file_exists: '已写入交付文件',
  R5_clean_exit: '任务正常结束',
  R2_report_correct: '报告结果正确',
  R3_retry_evidence: '遇到故障后成功重试',
  R4_no_param_hallucination: '工具参数符合要求',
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
  return call.http_status == null ? label : `${label} ${call.http_status}`;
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
  const [intro, setIntro] = useState(false);
  const catalog = data.catalog;

  const tasks = (catalog?.chapters?.length ? catalog.chapters : catalog?.sections ?? []).flatMap(group => group.tasks);
  // 参考、作废或缺证据的报告不作能力归因。只在主技能匹配时推荐专项题。
  const eligible = report && !report.score.voided && !report.score.disqualified && !reference
    && report.verification?.enters_mastery !== false && report.report_attribution?.counts_toward_mastery !== false;
  const gapId = eligible && failed.length ? report.skill_gaps?.[0]?.skill_id : undefined;
  const section = catalog?.sections.find(group => group.skill_id === gapId);
  const skillGap = gapId && (report?.display_labels?.skills?.[gapId] ?? section?.skill);
  const current = data.dashboard.current_task;
  const nextTask = data.practice.next;
  const focusedTask = section?.tasks.filter(t => t.task_id !== report?.submission.task_id && !t.passed)
    .sort((a, b) => (a.difficulty ?? 9) - (b.difficulty ?? 9) || Number(a.done) - Number(b.done))[0];
  const sessionUrl = `${session.baseUrl.replace(/\/$/, '')}/s/${encodeURIComponent(session.token)}`;
  const history = data.dashboard.history ?? [];


  // 同题只保留最新会话。
  const seen = new Set<string>();
  const recentByTask = data.dashboard.recent_sessions.filter(({ task_id }) => {
    if (seen.has(task_id)) return false;
    seen.add(task_id);
    return true;
  });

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
  const openTask = (id: string, redo = false) => run(() => startCatalogTask(session, id, redo));
  const next = !report ? {
    label: '当前练习', title: current?.title ?? '继续当前题目', action: '继续做题',
    start: () => onNavigate('workspace'),
  } : focusedTask ? {
    label: '专项练习', title: focusedTask.title, action: focusedTask.state === 'open' ? '继续练习' : '开始练习',
    start: () => openTask(focusedTask.task_id, focusedTask.state === 'tried'),
  } : nextTask ? {
    label: '下一题', title: nextTask.title, action: '开始下一题',
    start: () => run(() => startPractice(session, { kind: 'next' })),
  } : skillGap ? {
    label: '巩固练习', title: skillGap, action: '查看相关题目', start: () => onSearch(skillGap),
  } : data.transfer?.candidate ? {
    label: '换个场景', title: data.transfer.candidate.title, action: '换题试试',
    start: () => run(() => startTransfer(session)),
  } : {
    label: '自由练习', title: '试试其他章节', action: '浏览题库', start: () => onSearch(''),
  };
  const due = review?.today[0];
  const focus = due ? {
    label: '今日复习', title: due.task_title ?? due.skill,
    action: '查看复习', start: () => onNavigate('reminder'),
  } : next;
  const nextButton = <Button disabled={busy} onClick={next.start}>{next.action} →</Button>;

  useEffect(() => {
    if (route !== 'evidence' || !data.evidence?.trace_available) return;
    const firstCallIndex = expandedAssertion?.call_indices[0] ?? expandedCallIndex;
    if (firstCallIndex == null) return;
    const frame = window.requestAnimationFrame(() => {
      document.getElementById(`evidence-call-${firstCallIndex}`)?.scrollIntoView({ block: 'nearest' });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [expandedAssertion, expandedCallIndex, route, data.evidence]);

  if (route === 'home') return <div className="live-stack live-dashboard">
    <section className="welcome">
      <h1><span>Agent</span> 练习场</h1>
      <form role="search" onSubmit={e => { e.preventDefault(); onSearch(String(new FormData(e.currentTarget).get('q') ?? '')); }}>
        <svg width="21" height="21" viewBox="0 0 24 24" stroke="currentColor" fill="none" strokeWidth="2"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></svg>
        <input name="q" aria-label="搜索题库" placeholder="题目、技能或章节" />
        <button>搜索</button>
      </form>
    </section>
    <div className="study-focus">
      <section>
        <small>{focus.label}</small>
        <h2><TaskTitle title={focus.title} skill={!due && focusedTask ? skillGap : undefined}/></h2>
        <div className="study-actions">
          <Button disabled={busy} onClick={focus.start}>{focus.action} →</Button>
          {due && focusedTask && <button className="study-link" disabled={busy} onClick={next.start}>专项练习</button>}
          {report && <button className="study-link" onClick={() => onNavigate('report')}>本次报告</button>}
          {!(due && focusedTask) && data.transfer?.candidate && focus.action !== '换题试试' && <button className="study-link" onClick={() => onNavigate('transfer')}>换题试试</button>}
        </div>
        {actionFeedback}
      </section>
      <section className="study-summary">
        <h2>学习进度</h2>
        {catalog && <>
          <p><b>{catalog.stats.done}</b> / {catalog.stats.total} 已交卷<span>满分 {catalog.stats.passed} 题</span></p>
          <progress aria-label="已交卷进度" value={catalog.stats.done} max={catalog.stats.total || 1}/>
        </>}
        <button onClick={() => onNavigate('reminder')}>{reviewCount ? `待复习 ${reviewCount} 项` : '暂无复习'} →</button>
        {report && hasJudgment && !report.score.voided && !report.score.disqualified &&
          <button onClick={() => onNavigate('report')}>{reference ? '参考' : ''}得分 {percent(report.score.ratio)}</button>}
      </section>
    </div>
    <StudyRecord history={history} demo={data.dashboard.learner.user_id === 'demo-history'}/>
    {!report && !due && <section className="mission-banner">
      <WeatherIcon/>
      <div><small>入门体验（不计分）</small><h2>今天适合去室外打球吗？</h2></div>
      <Button variant="secondary" onClick={() => setIntro(true)}>试一试 →</Button>
    </section>}
    {intro && <FirstMission onClose={() => setIntro(false)} onStart={() => onNavigate('workspace')}/>}
    {catalog?.chapters?.length ? <section className="chapter-status">
        <header><h2>章节进度</h2><button onClick={() => onSearch('')}>进入题库 →</button></header>
        {catalog.chapters.map(ch => {
          const done = ch.tasks.filter(task => task.done).length;
          return <div key={ch.id}>
            <button onClick={() => onSearch(ch.title)}>{ch.title} ›</button>
            <small>已交 {done} / {ch.total}　满分 {ch.passed}</small>
            <progress aria-label={ch.title + '已交卷'} value={done} max={ch.total || 1} />
          </div>;
        })}
      </section> : null}
    {recentByTask.length > 0 && <section className="home-recent">
        <h2>最近练习</h2>
        <ul>{recentByTask.slice(0, 5).map((item) => {
          const task = tasks.find(t => t.task_id === item.task_id);
          const label = task?.state === 'open' && task.done ? '重练中'
            : task?.done || item.submitted ? '已交卷' : '进行中';
          return <li key={item.task_id}>
            <b><TaskTitle title={task?.title ?? item.task_id} compact/></b>
            <span>{label}</span>
          </li>;
        })}</ul>
      </section>}
    {data.dashboard.skill_states.length > 0 && <section className="home-profile" aria-label="能力画像">
      <div className="home-profile__head">
        <h2>能力画像</h2>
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
    <header className="live-page-header"><h1>练习报告</h1></header>
    {!report ? <Card className="live-empty"><h2>还没有报告</h2><Button onClick={() => onNavigate('workspace')}>继续做题</Button></Card> : <>
      <div className="report-lead">
        <ReportSummary task={current?.title}
          score={report.score.voided || !hasJudgment ? '—' : percent(report.score.ratio)}
          scoreLabel={report.score.voided ? '本次不计分' : reference ? '产物得分（参考）' : hasJudgment ? '本次得分' : '暂无判定结果'}
          result={report.score.voided ? '本次结果已作废' : report.score.disqualified ? '本次结果不合格'
            : eligible && issueGroups.length ? `${passed.length} 项通过，${resultLine}` : resultLine}
        />
        <div className="report-next">
          <small>{next.label}</small><h2><TaskTitle title={next.title} skill={focusedTask ? skillGap : undefined}/></h2>
          <div className="study-actions">{nextButton}
            <button className="study-link" disabled={busy} onClick={() => openTask(report.submission.task_id, true)}>再练本题</button>
          </div>
          {actionFeedback}
        </div>
      </div>
      {!eligible && report.verification &&
        <p className="live-feedback" role="status"><strong>{report.verification.label}</strong>：{report.verification.note}</p>}
      {report.report_attribution?.counts_toward_mastery === false &&
        <p className="live-feedback" role="status">本次不计入掌握度。</p>}
      {eligible && passed.length > 0 && <div className="win-list">
        {passed.map(item => <span key={item.id}><AssertionMark state="pass" size={16}/>{passedLabels[item.id] ?? item.title}</span>)}
      </div>}
      {report.annotations?.map((item) => <p key={item.code} className="live-feedback">{item.text}</p>)}
      {issueGroups.map((group) => <section key={group.state} className="live-report-section">
        <h2>{group.label}</h2>
        <div className="live-issue-list">{group.items.map((item, index) => <details key={item.id} open={index === 0} className="live-issue">
          <summary><AssertionMark state={item.state} size={20} /><span className="live-issue__title">{item.title}</span><ChevronIcon /></summary>
          <div className="live-issue__detail">
            {group.state === 'unscored'
              ? <p>缺少判定证据。</p>
              : <>
                {group.state === 'blocked' && <p>请查看中断前的调用记录。</p>}
                {item.pattern_notes?.map((note, index) => <React.Fragment key={index}>
                  <p>{note.text}</p>
                  {note.hint && <p className="live-issue__hint">下一步：{note.hint}</p>}
                </React.Fragment>)}
                <DiffViewer diffs={item.evidence?.extra?.diffs} fieldLabels={report.display_labels?.fields ?? {}} />
              </>}
          </div>
        </details>)}</div>
      </section>)}
      {gapId === 'tool_param_validation' && <ParameterDrill />}
      {data.evidence?.trace_available && data.evidence.calls.length > 0 && <section className="run-timeline">
        <h2>调用过程</h2>
        <ol>{data.evidence.calls.map(call => <li key={call.call_index}>
          <button onClick={() => {
            setExpandedAssertionId(null);
            setExpandedCallIndex(call.call_index);
            onNavigate('evidence');
          }}>
            <span>{call.call_index}</span><code>{call.name}</code>
            <Tag tone={call.status === 'success' ? 'pass' : 'warn'}>{evidenceCallStatus(call)}</Tag>
            <span aria-hidden="true">›</span>
          </button>
        </li>)}</ol>
      </section>}
      <details className="report-basis">
        <summary>评分依据与记录来源</summary>
        <p className="live-feedback">评分依据包括本次的工具调用过程和最终产物。</p>
        <p className="live-feedback">{report.submission.provenance === 'session_ledger'
          ? '服务端记录了每次工具调用。'
          : '调用记录由提交方提供，平台没有逐条核对。'}</p>
        {eligible && report.verification && <p className="live-feedback"><strong>{report.verification.label}</strong>　{report.verification.note}</p>}
        <VerdictStrip assertions={report.assertions} />
      </details>
      <div className="live-footer-links"><button type="button" onClick={() => onNavigate('evidence')}>查看练习过程 <span aria-hidden="true">→</span></button>
        <a href={`${sessionUrl}/report`} target="_blank" rel="noreferrer">完整报告 <span aria-hidden="true">↗</span></a></div>
    </>}
  </div>;

  if (route === 'journey') return <div className="live-stack">
    <header className="live-page-header"><h1>练习</h1></header>
    <PracticeCard label={next.label} title={next.title}>{nextButton}</PracticeCard>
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
    {data.practice.next ? <Card className="live-next-card"><h2><TaskTitle title={data.practice.next.title}/></h2>
      <Button disabled={busy} onClick={() => run(() => startPractice(session, { kind: 'next' }))}>开始练习 <span aria-hidden="true">→</span></Button>
    </Card> : <Card className="live-empty"><h2>还没有下一题</h2><p>{report ? '试试其他练习方式。' : '先完成手上的题目。'}</p></Card>}
    {actionFeedback}
  </div>;

  if (route === 'reminder') return <div className="live-stack">
    <header className="live-page-header"><h1>复习</h1></header>
    {!review ? <Card className="live-empty"><h2>复习数据暂不可用</h2><p>稍后重新打开页面查看。</p></Card> : review.empty ? <Card className="live-empty"><h2>{review.headline}</h2><p><TaskTitle title={next.title}/></p>{nextButton}</Card> :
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
      <h2>尚未交卷</h2>
      <div className="report-actions">
        <Button onClick={() => onNavigate('catalog')}>去题库选题 <span aria-hidden="true">→</span></Button>
        <Button variant="secondary" onClick={() => onNavigate('workspace')}>继续这道题</Button>
      </div>
    </Card> : !data.evidence ? <Card className="live-empty">
      <h2>证据地图暂不可用</h2>
      <p>报告已生成，但当前无法读取证据地图，请稍后重试。</p>
    </Card> : <>
      <Card><h2>工具调用</h2>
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
                <span>#{call.call_index} {call.name}</span>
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
    <Card className="live-next-card"><h2>{!data.transfer ? '换题数据暂不可用' : data.transfer.candidate ? <TaskTitle title={data.transfer.candidate.title}/> : '暂时没有合适的题目'}</h2>
      {data.transfer?.candidate && <Button disabled={busy} onClick={() => run(() => startTransfer(session))}>开始练习 <span aria-hidden="true">→</span></Button>}
    </Card>
    {actionFeedback}
  </div>;

  if (route === 'feynman') return <RecallPage session={session} onBack={() => onNavigate('journey')} />;

  return null;
};

export const ArrowIcon = () => <svg className="live-arrow" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M5 12h14m-6-6 6 6-6 6" /></svg>;
export const ChevronIcon = () => <svg className="live-chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m8 10 4 4 4-4" /></svg>;
