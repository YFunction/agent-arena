import React, { useEffect, useState } from 'react';
import { Button, Card, Tag } from '../components/Primitives';
import {
  loadCatalog, startCatalogTask,
  type CatalogChapter, type CatalogData, type CatalogTask as Task,
  type SessionConfig, type StartedSession,
} from '../services/arenaApi';
import type { ScreenRoute } from '../types/arena';

type CatalogState = Task['state'];
type StateFilter = 'all' | CatalogState;

/** 按家族把题切成连续段。接口已按 (家族, 难度, 题号) 排好，顺序扫一遍即可——
 *  在这里重新排序会把「同一条线从浅到深」打散，那是后端注释里明确要避免的。 */
function groupByFamily(tasks: Task[], labels: Record<string, string>) {
  const groups: Array<{ key: string; label: string; tasks: Task[] }> = [];
  for (const task of tasks) {
    const key = task.family || '';
    const last = groups[groups.length - 1];
    if (last && last.key === key) last.tasks.push(task);
    else groups.push({ key, label: labels[key] || task.family_label, tasks: [task] });
  }
  return groups;
}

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
  passed: '已通过',
};
const ACTION_LABELS: Record<CatalogState, string> = {
  new: '开始做',
  open: '接着做',
  tried: '再练一次',
  passed: '再做一遍',
};
const STATE_TONES: Record<CatalogState, 'pass' | 'warn' | 'neutral'> = {
  new: 'neutral',
  open: 'warn',
  tried: 'neutral',
  passed: 'pass',
};
const FILTERS: Array<{ id: StateFilter; label: string }> = [
  { id: 'all', label: '全部' },
  { id: 'open', label: '进行中' },
  { id: 'tried', label: '待巩固' },
  { id: 'new', label: '新题目' },
  { id: 'passed', label: '已通过' },
];
const DIFFICULTY_LABELS: Record<number, string> = { 1: '入门', 2: '进阶', 3: '挑战' };

function difficultyLabel(difficulty: number | null): string {
  if (difficulty == null) return '难度待标定';
  return `${DIFFICULTY_LABELS[difficulty] ?? '练习'} · 难度 ${difficulty}`;
}

function chapterNumber(order: number): string {
  return order < 100 ? String(order).padStart(2, '0') : '··';
}

export const CatalogPage: React.FC<{
  session: SessionConfig;
  onNavigate: (route: ScreenRoute) => void;
  onStarted: (started: StartedSession) => void;
}> = ({ session, onNavigate, onStarted }) => {
  const [data, setData] = useState<CatalogData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [starting, setStarting] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [stateFilter, setStateFilter] = useState<StateFilter>('all');
  // 章节题目默认只展开地基章（2026-12-18）：其他章先看到名头和进度，
  // 想练哪章再展开；用户手动开合记在这张表里，筛选变化不重置。
  const [openChapters, setOpenChapters] = useState<Record<string, boolean>>({});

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

  const handleStart = async (taskId: string) => {
    setStarting(taskId);
    setActionError(null);
    try {
      const res = await startCatalogTask(session, taskId);
      onStarted(res);
      onNavigate('workspace');
    } catch (e) {
      setActionError(e instanceof Error ? e.message : '暂时无法打开练习，请稍后重试');
    } finally {
      setStarting(null);
    }
  };

  const clearFilters = () => {
    setQuery('');
    setStateFilter('all');
  };

  if (loading) return <div className="workspace-stack workspace-stack--catalog"><Card className="catalog-state" ><p role="status">正在整理你的练习进度…</p></Card></div>;
  if (error) return <div className="workspace-stack workspace-stack--catalog"><Card className="catalog-state"><h1>题库暂时没打开</h1><p role="alert">{error}</p><Button onClick={() => void loadData()}>重新加载</Button></Card></div>;
  if (!data) return null;

  const normalizedQuery = query.trim().toLocaleLowerCase();
  const allChapters = chaptersOf(data);
  // 章节的 total/passed 用接口原值：进度条不该因为"筛出了 2 道"就显示成 2/2 满格。
  const visibleChapters = allChapters.map((chapter) => ({
    ...chapter,
    tasks: chapter.tasks.filter((task) => {
      if (stateFilter !== 'all' && task.state !== stateFilter) return false;
      if (!normalizedQuery) return true;
      const haystack = [task.title, task.family_label, chapter.title, chapter.skills.join(' ')].join(' ');
      return haystack.toLocaleLowerCase().includes(normalizedQuery);
    }),
  })).filter((chapter) => chapter.tasks.length > 0);
  const visibleCount = visibleChapters.reduce((count, chapter) => count + chapter.tasks.length, 0);
  const hasFilters = stateFilter !== 'all' || !!normalizedQuery;

  function renderTask(task: Task) {
    return (
      <article key={task.task_id} className={`task-card task-card--${task.state}`}>
        <div className="task-info">
          <div className="task-card__meta">
            <Tag tone={STATE_TONES[task.state]}>{STATE_LABELS[task.state]}</Tag>
            <span>{difficultyLabel(task.difficulty)}</span>
            {task.ratio != null && <span>上次 {Math.round(task.ratio * 100)}%</span>}
          </div>
          <h4>{task.title}</h4>
        </div>
        <Button
          className="task-card__action"
          variant={task.state === 'open' ? 'primary' : 'secondary'}
          disabled={starting === task.task_id}
          aria-busy={starting === task.task_id}
          onClick={() => void handleStart(task.task_id)}
        >
          {starting === task.task_id ? '正在打开…' : ACTION_LABELS[task.state]}
          {starting !== task.task_id && <span aria-hidden="true"> →</span>}
        </Button>
      </article>
    );
  }

  return (
    <div className="workspace-stack workspace-stack--catalog">
      <header className="catalog-header">
        <span className="catalog-header__eyebrow">练习题库</span>
        <h1>按章节练</h1>
        <p>从把一件事跑通，到出错还能干完，再到动手前先把口径问清。章节顺序就是建议顺序。</p>
      </header>

      {actionError && <div className="catalog-action-error" role="alert">
        <span>{actionError}</span>
        <button type="button" onClick={() => setActionError(null)} aria-label="关闭错误提示">×</button>
      </div>}

      <div className="catalog-overview" aria-label="练习进度概览">
        <button type="button" className={`catalog-stat${stateFilter === 'all' ? ' is-active' : ''}`} aria-pressed={stateFilter === 'all'} onClick={() => setStateFilter('all')}>
          <span className="catalog-stat__value">{data.stats.total}</span>
          <span className="catalog-stat__label">全部题目</span>
        </button>
        <button type="button" className={`catalog-stat${stateFilter === 'open' ? ' is-active' : ''}`} aria-pressed={stateFilter === 'open'} onClick={() => setStateFilter('open')}>
          <span className="catalog-stat__value">{data.stats.open}</span>
          <span className="catalog-stat__label">进行中</span>
        </button>
        <button type="button" className={`catalog-stat${stateFilter === 'passed' ? ' is-active' : ''}`} aria-pressed={stateFilter === 'passed'} onClick={() => setStateFilter('passed')}>
          <span className="catalog-stat__value">{data.stats.passed}</span>
          <span className="catalog-stat__label">已通过</span>
        </button>
      </div>

      <div className="catalog-controls">
        <label className="catalog-search">
          <span className="catalog-search__label">搜索题目</span>
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true"><circle cx="11" cy="11" r="6.5" /><path d="m16 16 4 4" /></svg>
          <input
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="搜索题目、场景或章节"
            autoComplete="off"
          />
          {query && <button type="button" className="catalog-search__clear" onClick={() => setQuery('')} aria-label="清空搜索">×</button>}
        </label>
        <div className="catalog-filters" role="group" aria-label="按练习状态筛选">
          {FILTERS.map((filter) => <button
            key={filter.id}
            type="button"
            className={stateFilter === filter.id ? 'is-active' : ''}
            aria-pressed={stateFilter === filter.id}
            onClick={() => setStateFilter(filter.id)}
          >{filter.label}</button>)}
        </div>
        <div className="catalog-results" aria-live="polite">
          <span>{hasFilters
            ? `找到 ${visibleCount} 道题`
            : `共 ${data.stats.total} 道题，分 ${allChapters.length} 章`}</span>
          {hasFilters && <button type="button" onClick={clearFilters}>清除筛选</button>}
        </div>
      </div>

      {visibleChapters.map((chapter) => {
        const percent = chapter.total ? Math.round((chapter.passed / chapter.total) * 100) : 0;
        const multiFamily = chapter.families.length > 1;
        const chapterOpen = openChapters[chapter.id] ?? chapter.id === 'foundation';
        return (
          <section key={chapter.id} className="catalog-chapter" aria-labelledby={`catalog-ch-${chapter.id}`}>
            <header className="catalog-chapter__head">
              <span className="catalog-chapter__no" aria-hidden="true">{chapterNumber(chapter.order)}</span>
              <div className="catalog-chapter__titles">
                {chapter.kicker && <span className="catalog-chapter__kicker">{chapter.kicker}</span>}
                <h2 id={`catalog-ch-${chapter.id}`}>{chapter.title}</h2>
              </div>
              <div className="catalog-chapter__progress">
                <span>{chapter.passed}/{chapter.total} 已通过</span>
                <span
                  className="catalog-chapter__bar"
                  role="img"
                  aria-label={`本章进度 ${percent}%`}
                ><i style={{ width: `${percent}%` }} /></span>
              </div>
            </header>

            {chapter.goal && <p className="catalog-chapter__goal">{chapter.goal}</p>}

            {chapter.about && (
              <details className="catalog-chapter__more">
                <summary>这一章在练什么</summary>
                <p>{chapter.about}</p>
                {chapter.skills.length > 0 && (
                  <p className="catalog-chapter__skills">对应能力：{chapter.skills.join(' · ')}</p>
                )}
              </details>
            )}

            <details
              className="catalog-chapter__tasks"
              open={chapterOpen}
              onToggle={(event) => {
                const next = event.currentTarget.open;
                setOpenChapters((prev) => (
                  (prev[chapter.id] ?? (chapter.id === 'foundation')) === next
                    ? prev
                    : { ...prev, [chapter.id]: next }
                ));
              }}
            >
              <summary>{chapterOpen
                ? '收起本章题目'
                : `展开本章题目（${chapter.tasks.length} 道）`}</summary>
              {multiFamily ? groupByFamily(chapter.tasks, chapter.family_labels).map((group) => (
                <div key={group.key || 'ungrouped'} className="catalog-family">
                  {group.label && (
                    <h3 className="catalog-family__name">
                      {group.label}
                      <span>{group.tasks.length} 道</span>
                    </h3>
                  )}
                  {chapter.family_notes?.[group.key] && (
                    <p className="catalog-family__note">{chapter.family_notes[group.key]}</p>
                  )}
                  <div className="catalog-section__tasks">
                    {group.tasks.map((task) => renderTask(task))}
                  </div>
                </div>
              )) : (
                <div className="catalog-section__tasks">
                  {chapter.tasks.map((task) => renderTask(task))}
                </div>
              )}
            </details>
          </section>
        );
      })}

      {visibleCount === 0 && <Card className="catalog-empty">
        <h2>没有符合条件的题目</h2>
        <p>试试更短的关键词，或换一个练习状态。</p>
        <Button variant="secondary" onClick={clearFilters}>查看全部题目</Button>
      </Card>}
    </div>
  );
};
