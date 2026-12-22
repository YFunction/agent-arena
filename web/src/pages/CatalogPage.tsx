import React, { useEffect, useState } from 'react';
import { Button, Card } from '../components/Primitives';
import { TaskTitle, taskParts } from '../components/TaskTitle';
import {
  loadCatalog, startCatalogTask,
  type CatalogChapter, type CatalogData, type CatalogTask as Task,
  type SessionConfig, type StartedSession,
} from '../services/arenaApi';
import type { ScreenRoute } from '../types/arena';

type CatalogState = Task['state'];
type StateFilter = 'all' | 'done' | CatalogState;

/** 章节视图。接的是还没有 `chapters` 的老后端时，退回"一个技能板块算一章"——
 *  页面会少掉顺序与说明，但题一道都不会少。这种降级只该发生在新旧版本混跑的窗口里。 */
function chaptersOf(data: CatalogData): CatalogChapter[] {
  if (data.chapters?.length) return data.chapters;
  return data.sections.map((section, index) => ({
    id: section.skill_id,
    order: index + 1,
    kicker: '技能板块',
    title: section.skill,
    goal: '',
    about: '',
    families: [],
    family_labels: {},
    family_notes: section.family_notes,
    skills: [section.skill],
    tasks: section.tasks,
    total: section.tasks.length,
    passed: section.tasks.filter((task) => task.passed).length,
  }));
}

const STATE_LABELS: Record<CatalogState, string> = {
  new: '新题目',
  open: '进行中',
  tried: '待巩固',
  passed: '满分通过',
};
const ACTION_LABELS: Record<CatalogState, string> = {
  new: '开始做',
  open: '接着做',
  tried: '查看记录',
  passed: '查看记录',
};
const FILTERS: Array<{ id: StateFilter; label: string }> = [
  { id: 'all', label: '全部状态' },
  { id: 'done', label: '已交卷' },
  { id: 'open', label: '进行中' },
  { id: 'tried', label: '待巩固' },
  { id: 'new', label: '新题目' },
  { id: 'passed', label: '满分通过' },
];
const DIFFICULTY_LABELS: Record<number, string> = { 1: '入门', 2: '进阶', 3: '挑战' };

function difficultyLabel(difficulty: number | null): string {
  if (difficulty == null) return '难度待标定';
  return DIFFICULTY_LABELS[difficulty] ?? `难度 ${difficulty}`;
}

export interface CatalogFilters {
  query: string;
  chapter: string;
  level: string;
  state: StateFilter;
  scroll: number;
}
export const defaultFilters: CatalogFilters = { query: '', chapter: '', level: '', state: 'all', scroll: 0 };

export const CatalogPage: React.FC<{
  filters: CatalogFilters;
  update: (filters: CatalogFilters) => void;
  session: SessionConfig;
  onNavigate: (route: ScreenRoute) => void;
  onStarted: (started: StartedSession) => void;
}> = ({ session, onNavigate, onStarted, filters, update }) => {
  const [data, setData] = useState<CatalogData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [starting, setStarting] = useState<string | null>(null);
  const { query, chapter: chapterId, level, state: stateFilter } = filters;
  const change = (patch: Partial<CatalogFilters>) => update({ ...filters, scroll: 0, ...patch });
  React.useLayoutEffect(() => {
    if (!loading && filters.scroll) window.scrollTo({ top: filters.scroll, behavior: 'instant' });
  }, [loading]);

  const loadData = async () => {
    setLoading(true);
    try {
      const res = await loadCatalog(session);
      setData(res);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : '加载题库失败');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadData();
  }, [session]);

  const handleStart = async (taskId: string, redo = false) => {
    setStarting(redo ? `${taskId}:redo` : taskId);
    setActionError(null);
    try {
      const res = await startCatalogTask(session, taskId, redo);
      change({ scroll: window.scrollY });
      onStarted(res);
      onNavigate(res.state === 'submitted' ? 'report' : 'workspace');
    } catch (e) {
      setActionError(e instanceof Error ? e.message : '暂时无法打开练习，请稍后重试');
    } finally {
      setStarting(null);
    }
  };

  const clearFilters = () => update(defaultFilters);

  if (loading) return <div className="workspace-stack workspace-stack--catalog"><Card className="catalog-state" ><p role="status">正在整理你的练习进度…</p></Card></div>;
  if (error) return <div className="workspace-stack workspace-stack--catalog"><Card className="catalog-state"><h1>题库暂时没打开</h1><p role="alert">{error}</p><Button onClick={() => void loadData()}>重新加载</Button></Card></div>;
  if (!data) return null;

  const normalizedQuery = query.trim().toLocaleLowerCase();
  const allChapters = chaptersOf(data);
  // 章节会覆盖多项技能。按题目所属的技能板块匹配，避免整章误命中。
  const skillsByTask = new Map<string, string[]>();
  for (const section of data.sections) {
    for (const task of section.tasks) {
      const id = task.task_id;
      skillsByTask.set(id, [...(skillsByTask.get(id) ?? []), section.skill]);
    }
  }
  // 章节的 total/passed 用接口原值：进度条不该因为"筛出了 2 道"就显示成 2/2 满格。
  const visibleChapters = allChapters.filter(ch => !chapterId || ch.id === chapterId).map((chapter) => ({
    ...chapter,
    tasks: chapter.tasks.filter((task) => {
      if (level && String(task.difficulty) !== level) return false;
      if (stateFilter === 'done' ? !task.done : stateFilter !== 'all' && task.state !== stateFilter) return false;
      if (!normalizedQuery) return true;
      const haystack = [task.title, ...taskParts(task.title).tags, task.family_label, chapter.title, ...(skillsByTask.get(task.task_id) ?? [])].join(' ');
      return haystack.toLocaleLowerCase().includes(normalizedQuery);
    }),
  })).filter((chapter) => chapter.tasks.length > 0);
  const visibleCount = visibleChapters.reduce((count, chapter) => count + chapter.tasks.length, 0);
  const hasFilters = stateFilter !== 'all' || !!normalizedQuery || !!level || !!chapterId;

  return (
    <div className="workspace-stack workspace-stack--catalog">
      {actionError && <div className="catalog-action-error" role="alert">
        <span>{actionError}</span>
        <button type="button" onClick={() => setActionError(null)} aria-label="关闭错误提示">×</button>
      </div>}

      <header className="library-title"><h1>题库</h1><span>已交 {data.stats.done}/{data.stats.total}　满分 {data.stats.passed}</span></header>
      <div className="library-tools">
        <input aria-label="搜索题目" type="search" value={query} placeholder="搜索题目、技能或章节"
          onChange={e => change({ query: e.target.value })}/>
        <select aria-label="章节" value={chapterId} onChange={e => change({ chapter: e.target.value })}>
          <option value="">全部章节</option>
          {allChapters.map(c => <option key={c.id} value={c.id}>{c.title}</option>)}
        </select>
        <select aria-label="难度" value={level} onChange={e => change({ level: e.target.value })}>
          <option value="">全部难度</option>
          {Object.entries(DIFFICULTY_LABELS).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
        </select>
        <select aria-label="按练习状态筛选" value={stateFilter} onChange={e => change({ state: e.target.value as StateFilter })}>
          {FILTERS.map(f => <option key={f.id} value={f.id}>{f.label}</option>)}
        </select>
      </div>
      {hasFilters && <div className="library-title"><span role="status">找到 {visibleCount} 题</span><button onClick={clearFilters}>清除筛选</button></div>}
      {chapterId && visibleChapters.map(ch => <details key={ch.id}><summary>章节说明</summary>
        <p>{ch.goal} {ch.about}</p>{Object.entries(ch.family_notes ?? {}).map(([id, note]) => <p key={id}>{ch.family_labels[id]} {note}</p>)}
      </details>)}
      <div className="library-list">
        <div className="problem-line"><span>状态</span><span>题目</span><span>难度</span><span>章节</span></div>
        {visibleChapters.flatMap(ch => ch.tasks.map(task => {
          const done = task.state === 'tried' || task.state === 'passed';
          const busy = starting !== null;
          return <div className="problem-row" key={task.task_id}>
            <button className="problem-line" disabled={busy}
              title={task.title} aria-label={ACTION_LABELS[task.state] + '，' + task.title + '，' + STATE_LABELS[task.state]}
              onClick={() => void handleStart(task.task_id)}>
              <small data-state={task.state}>{starting === task.task_id ? '打开中' : STATE_LABELS[task.state]}</small>
              <TaskTitle title={task.title}/>
              <small data-level={task.difficulty}>{difficultyLabel(task.difficulty)}</small>
              <small>{ch.title}</small>
            </button>
            {done && <button type="button" className="problem-redo" disabled={busy}
              aria-busy={starting === `${task.task_id}:redo`}
              title={`重新挑战，${task.title}`}
              onClick={() => void handleStart(task.task_id, true)}>
              {starting === `${task.task_id}:redo` ? '正在新建…' : '重新挑战'}
            </button>}
          </div>;
        }))}
      </div>
      {visibleCount === 0 && <Card className="catalog-empty">
        <h2>没有符合条件的题目</h2>
        <p>试试更短的关键词，或换一个练习状态。</p>
        <Button variant="secondary" onClick={clearFilters}>查看全部题目</Button>
      </Card>}
    </div>
  );
};
