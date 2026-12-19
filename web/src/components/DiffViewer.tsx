import React from 'react';
import type { AssertionDiff } from '../types/arena';
import './ui.css';

export const DiffViewer: React.FC<{ diffs?: AssertionDiff[]; fieldLabels?: Record<string, string> }> = ({ diffs, fieldLabels }) => {
  if (!diffs || diffs.length === 0) return null;

  return (
    <div
      className="diff-viewer"
      style={{
        marginTop: 12,
        borderRadius: 'var(--radius-sm)',
        border: '0.5px solid var(--color-border-hairline)',
        background: 'var(--color-bg-secondary)',
        padding: 12,
        fontFamily: 'var(--font-mono)',
        fontSize: 'var(--text-small)',
        display: 'grid',
        gap: 8,
      }}
    >
      {diffs.map((d) => (
        <div key={d.field} style={{ display: 'grid', gap: 4 }}>
          <div style={{ fontWeight: 600, color: 'var(--color-text-primary)' }}>{fieldLabels ? fieldLabels[d.field] ?? '字段名称无数据' : d.field}</div>
          <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap' }}>
            <span style={{ color: 'var(--color-status-pass)' }}>
              预期: {JSON.stringify(d.expected)}
            </span>
            <span style={{ color: 'var(--color-status-fail)' }}>
              实际: {d.actual === null || d.actual === undefined ? '未填写' : JSON.stringify(d.actual)}
            </span>
            {d.tolerance !== undefined && (
              <span style={{ color: 'var(--color-text-tertiary)' }}>
                容差: ±{String(d.tolerance)}
              </span>
            )}
          </div>
        </div>
      ))}
    </div>
  );
};
