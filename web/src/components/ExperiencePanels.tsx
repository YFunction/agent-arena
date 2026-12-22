import type { ReactNode } from 'react';
import { Card } from './Primitives';
import { TaskTitle } from './TaskTitle';

export function ReportSummary({ score, task, result, scoreLabel = '本次得分' }: {
  score: string;
  task?: string;
  result: string;
  scoreLabel?: string;
}) {
  return (
    <Card className="live-report-score">
      <span className="live-eyebrow">{scoreLabel}</span>
      <div className="arena-scoreline">
        <strong>{score}</strong>
        {task && <h2 className="arena-scoreline__task"><TaskTitle title={task}/></h2>}
      </div>
      <p>{result}</p>
    </Card>
  );
}

export function PracticeCard({ label, title, children }: {
  label?: string;
  title: string;
  children?: ReactNode;
}) {
  return (
    <Card className="live-next-card">
      {label && <span className="live-eyebrow">{label}</span>}
      <h2><TaskTitle title={title}/></h2>
      {children}
    </Card>
  );
}

interface ReviewTask {
  id: string;
  title: string;
  due: string;
  available?: boolean;
}

export function ReviewQueue({ tasks, busy, onStart }: {
  tasks: ReviewTask[];
  busy?: boolean;
  onStart?: (id: string) => void;
}) {
  return (
    <ul className="live-review-list" aria-label="今日复习">
      {tasks.map((task) => {
        const details = (
          <>
            <svg className="arena-review-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M12 7v5l3 2" />
              <circle cx="12" cy="12" r="8" />
            </svg>
            <span className="live-review-item__body">
              <strong><TaskTitle title={task.title}/></strong>
              <small>{task.due}</small>
            </span>
          </>
        );
        return (
          <li key={task.id}>
            {onStart ? (
              <button className="live-review-item" type="button" disabled={busy || !task.available} onClick={() => onStart(task.id)}>
                {details}
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <path d="M5 12h14m-6-6 6 6-6 6" />
                </svg>
              </button>
            ) : <div className="live-review-item">{details}</div>}
          </li>
        );
      })}
    </ul>
  );
}
