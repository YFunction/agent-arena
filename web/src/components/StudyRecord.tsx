import React, { useLayoutEffect, useRef, useState } from 'react';
import type { LiveDashboard } from '../services/arenaApi';
import { TaskTitle } from './TaskTitle';

type Entry = NonNullable<LiveDashboard['history']>[number];
const pct = (ratio: number) => Math.round(ratio * 100) + '%';
const dateKey = (d: Date) => [d.getFullYear(), d.getMonth() + 1, d.getDate()].join('-');
const dateLabel = (d: Date) => (d.getMonth() + 1) + '月' + d.getDate() + '日';

function calendar(history: Entry[]) {
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  // 以本地日期递进，跨夏令时也不会跳过或重复一天。
  const days = Array.from({ length: 365 }, (_, index) => {
    const date = new Date(today);
    date.setDate(today.getDate() - 364 + index);
    return { date, key: dateKey(date), entries: [] as Entry[] };
  });
  const byKey = new Map(days.map(d => [d.key, d]));
  for (const item of history) {
    byKey.get(dateKey(new Date(item.created_at)))?.entries.push(item);
  }
  return days;
}

export function StudyRecord({ history, demo }: { history: Entry[]; demo: boolean }) {
  const [selection, setSelection] = useState('');
  const [cursor, setCursor] = useState(364);
  const scroller = useRef<HTMLDivElement>(null);
  const tooltip = useRef<HTMLDivElement>(null);
  const days = calendar(history);
  const active = days.filter(day => day.entries.length);
  const entries = active.flatMap(day => day.entries);
  const selected = days.find(day => day.key === selection);
  const byTask = new Map<string, Entry[]>();
  for (const entry of selected?.entries ?? []) {
    const group = byTask.get(entry.task_id);
    if (group) group.push(entry);
    else byTask.set(entry.task_id, [entry]);
  }
  const mean = entries.length ? entries.reduce((sum, item) => sum + item.score_ratio, 0) / entries.length : 0;
  const full = entries.filter(e => e.score_ratio >= 1).length;
  const offset = days[0].date.getDay();

  useLayoutEffect(() => {
    const el = scroller.current!;
    const showRecent = () => {
      // 按整周分配手机宽度，格子加间距至少 24px，左右各留 2px 点击区。
      const columns = Math.max(1, Math.floor(el.clientWidth / 24));
      el.style.setProperty('--heat-mobile-width', (el.clientWidth * 53 / columns) + 'px');
      el.scrollLeft = el.scrollWidth;
    };
    showRecent();
    const observer = new ResizeObserver(showRecent);
    observer.observe(el);
    return () => observer.disconnect();
  }, [days[364].key]);

  function showTip(button: HTMLButtonElement) {
    const tip = tooltip.current!;
    const box = tip.parentElement!.getBoundingClientRect();
    const cell = button.getBoundingClientRect();
    tip.textContent = button.getAttribute('aria-label');
    tip.hidden = false;
    const left = cell.left - box.left + (cell.width - tip.offsetWidth) / 2;
    tip.style.left = Math.max(0, Math.min(left, box.width - tip.offsetWidth)) + 'px';
    tip.style.top = cell.top - box.top - tip.offsetHeight - 6 + 'px';
  }
  function hideTip() { tooltip.current!.hidden = true; }

  function move(event: React.KeyboardEvent<HTMLButtonElement>, index: number) {
    const targets: Record<string, number> = {
      ArrowUp: index - 1, ArrowDown: index + 1, ArrowLeft: index - 7, ArrowRight: index + 7,
      Home: 0, End: days.length - 1,
    };
    const target = targets[event.key];
    if (target === undefined) return;
    event.preventDefault();
    scroller.current?.querySelectorAll('button')[target]?.focus();
  }

  return <section className="home-record" aria-label="近一年战绩">
    <header className="home-record__head">
      <h2>战绩{demo && <small>演示数据</small>}</h2>
      <span>近一年交卷 <b>{entries.length}</b> 次</span>
    </header>
    <div className="record-calendar">
      <div className="record-weekdays" aria-hidden="true">
        {['', '一', '', '三', '', '五', ''].map((d, i) => <span key={i}>{d}</span>)}
      </div>
      <div className="record-scroll" ref={scroller} onScroll={hideTip}>
        <div className="home-heatmap" role="group" aria-label="每日交卷次数">
          {days.map((day, index) => {
            const count = day.entries.length;
            const column = Math.floor((offset + index) / 7) + 1;
            const month = day.date.getDate() === 1 && column <= 52;
            const label = dateLabel(day.date) + '，' + (count ? count + ' 次交卷' : '未交卷');
            return <div key={day.key} style={{ gridColumn: column, gridRow: day.date.getDay() + 1 }}>
              {month && <small aria-hidden="true">{day.date.getMonth() + 1}月</small>}
              <button className="heat-cell" data-level={Math.min(count, 4)}
                aria-label={label} aria-pressed={selection === day.key} tabIndex={cursor === index ? 0 : -1}
                onPointerEnter={e => { if (e.pointerType === 'mouse') showTip(e.currentTarget); }}
                onPointerLeave={hideTip} onBlur={hideTip}
                onFocus={e => { setCursor(index); if (e.currentTarget.matches(':focus-visible')) showTip(e.currentTarget); }}
                onKeyDown={e => move(e, index)}
                onClick={() => setSelection(selection === day.key ? '' : day.key)}/>
            </div>;
          })}
        </div>
      </div>
      <div className="record-tooltip" aria-hidden="true" hidden ref={tooltip}/>
    </div>
    <div className="record-footer">
      <div className="record-stats">
        <span>练习 <b>{active.length}</b> 天</span>
        <span>均分 <b>{entries.length ? pct(mean) : '—'}</b></span>
        <span>满分 <b>{full}</b> 次</span>
      </div>
      <div className="record-legend">少{[0,1,2,3,4].map(n =>
        <i key={n} className="heat-cell" data-level={n} title={n === 4 ? '4 次及以上' : n + ' 次'}/>)}多</div>
    </div>
    {selected && <div className="record-detail" aria-live="polite" key={selected.key}>
      <div>
        <small>{dateLabel(selected.date)}　{selected.entries.length ? selected.entries.length + ' 次交卷' : '未交卷'}</small>
        <button aria-label="关闭当天战绩" onClick={() => setSelection('')}>×</button>
        {Array.from(byTask, ([task, attempts]) => <p key={task}>
          <TaskTitle title={attempts[0].title} compact/>
          <span className="record-scores">{attempts.map(e =>
            <strong key={e.submission_id}>{pct(e.score_ratio)}</strong>)}</span>
        </p>)}
      </div>
    </div>}
  </section>;
}
