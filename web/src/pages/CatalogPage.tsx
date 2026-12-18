import React, { useEffect, useState } from 'react';
import { Button, Card } from '../components/Primitives';
import {
  loadCatalog, startCatalogTask,
  type CatalogChapter, type CatalogData, type CatalogTask as Task,
  type SessionConfig, type StartedSession,
} from '../services/arenaApi';
import type { ScreenRoute } from '../types/arena';

type CatalogState = Task['state'];
type StateFilter = 'all' | CatalogState;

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
const FILTERS: Array<{ id: StateFilter; label: string }> = [
  { id: 'all', label: '全部状态' },
  { id: 'open', label: '进行中' },
  { id: 'tried', label: '待巩固' },
  { id: 'new', label: '新题目' },
  { id: 'passed', label: '已通过' },
];
const DIFFICULTY_LABELS: Record<number, string> = { 1: '入门', 2: '进阶', 3: '挑战' };

function difficultyLabel(difficulty: number | null): string {
  if (difficulty == null) return '难度待标定';
  return DIFFICULTY_LABELS[difficulty] ?? `难度 ${difficulty}`;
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

  return (
    <div className="workspace-stack workspace-stack--catalog">
      {actionError && <div className="catalog-action-error" role="alert">
        <span>{actionError}</span>
        <button type="button" onClick={() => setActionError(null)} aria-label="关闭错误提示">×</button>
      </div>}

      <div className="library-tools">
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
        <select aria-label="按练习状态筛选" value={stateFilter}
          onChange={event => setStateFilter(event.target.value as StateFilter)}>
          {FILTERS.map(filter => <option key={filter.id} value={filter.id}>{filter.label}</option>)}
        </select>
        <span aria-live="polite">{hasFilters ? `找到 ${visibleCount} 题` : `已通过 ${data.stats.passed} / ${data.stats.total}`}</span>
        {hasFilters && <button type="button" onClick={clearFilters}>清除筛选</button>}
      </div>

      <div className="library-list">
        {visibleChapters.map((chapter, index) => {
          const key = (hasFilters ? 'filtered:' : 'all:') + chapter.id;
          const expanded = openChapters[key] ?? (hasFilters || index === 0);
          return <section key={chapter.id}>
            <h2>
              <button type="button" className="library-heading" aria-expanded={expanded}
                onClick={() => setOpenChapters(prev => ({ ...prev, [key]: !expanded }))}>
                <small>{chapterNumber(chapter.order)}</small>
                <span>{chapter.title}</span>
                <small>{hasFilters ? `${chapter.tasks.length} 题` : `${chapter.passed} / ${chapter.total}`}</small>
                <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
                  <path d="M6 3l5 5-5 5" stroke="currentColor" strokeWidth="1.6" fill="none"/>
                </svg>
              </button>
            </h2>
            {expanded && <>
              {(chapter.goal || chapter.about) && <details className="library-note">
                <summary>章节说明</summary>
                <p>{chapter.goal} {chapter.about}</p>
                {chapter.skills.length > 0 && <p>{chapter.skills.join(' · ')}</p>}
                {Object.entries(chapter.family_notes ?? {}).map(([id, note]) =>
                  <p key={id}>{chapter.family_labels[id]}　{note}</p>)}
              </details>}
              {chapter.tasks.map(task => <button key={task.task_id} type="button"
                className={`library-row is-${task.state}`} disabled={!!starting}
                aria-label={`${ACTION_LABELS[task.state]} · ${task.title} · ${difficultyLabel(task.difficulty)} · ${STATE_LABELS[task.state]}`}
                onClick={() => void handleStart(task.task_id)}>
                <span className="library-title">{task.title}</span>
                <small>{difficultyLabel(task.difficulty)}</small>
                <span className="library-action">{starting === task.task_id ? '打开中…' :
                  task.state === 'new' ? '开始' : task.state === 'open' ? '继续' :
                  STATE_LABELS[task.state] + (task.ratio == null ? '' : ` ${Math.round(task.ratio * 100)}%`)}</span>
                <span aria-hidden="true">→</span>
              </button>)}
            </>}
          </section>;
        })}
      </div>
      {visibleCount === 0 && <Card className="catalog-empty">
        <h2>没有符合条件的题目</h2>
        <p>试试更短的关键词，或换一个练习状态。</p>
        <Button variant="secondary" onClick={clearFilters}>查看全部题目</Button>
      </Card>}
    </div>
  );
};
