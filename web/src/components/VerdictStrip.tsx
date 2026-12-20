import { useState } from 'react';
import { AssertionMark } from './AssertionMark';
import { ASSERTION_LABEL } from './assertionState';
import type { AssertionState } from '../types/arena';

/**
 * 判定带：把一份报告里的全部断言横排成一条，四态靠标记的几何区分。
 * 它是这一屏唯一需要被记住的东西——下面的明细列表照旧，不在这里重复归因。
 *
 * 「门牌号」[A1]…[A5] 是语法层的集成点：每个条目自带自己的调用标签，
 * 以后往这条带子里加东西就是多挂一块门牌，外壳不动。
 */

/** 每态一句固定说明。unscored 只说"缺证据"，不写归因——红线。 */
const GUIDANCE: Record<AssertionState, string> = {
  pass: '这一项判过了。',
  fail: '这一项未通过，具体原因在下面的明细里。',
  blocked: '这一项没跑完：流程没走到可以判定的地方。不计入掌握度。',
  unscored: '这一项这次没判——缺的是证据，不是你会不会。不计入掌握度。',
};

export const VerdictStrip: React.FC<{
  assertions: Array<{ id: string; title: string; state: AssertionState }>;
}> = ({ assertions }) => {
  // 默认选中第一条"没判好"的：学生打开报告最想看的是哪里断了，不是哪里过了。
  const [selectedId, setSelectedId] = useState<string | null>(() => {
    const firstIssue = assertions.find((item) => item.state !== 'pass');
    return firstIssue?.id ?? assertions[0]?.id ?? null;
  });
  if (assertions.length === 0) return null;
  const selectedIndex = assertions.findIndex((item) => item.id === selectedId);
  const selected = selectedIndex >= 0 ? assertions[selectedIndex] : null;

  return (
    <section className="verdict-strip" aria-label="判定带">
      <header className="verdict-strip__head">
        <span className="verdict-strip__tag">[ 判定带 ]</span>
        <span className="verdict-strip__count">{assertions.length} 条断言</span>
      </header>
      <ol className="verdict-strip__cells">
        {assertions.map((item, index) => {
          const tag = `A${index + 1}`;
          const isSelected = item.id === selected?.id;
          return (
            <li key={item.id}>
              <button
                type="button"
                className={`verdict-cell${isSelected ? ' is-selected' : ''}`}
                aria-pressed={isSelected}
                onClick={() => setSelectedId(item.id)}
              >
                <span className="verdict-cell__tag">[{tag}]</span>
                <AssertionMark state={item.state} size={28} />
                <span className="verdict-cell__label">{ASSERTION_LABEL[item.state]}</span>
              </button>
            </li>
          );
        })}
      </ol>
      {selected && (
        <div className="verdict-strip__detail">
          <p className="verdict-strip__title">
            <span>[A{selectedIndex + 1}]</span> {selected.title}
          </p>
          <p>{GUIDANCE[selected.state]}</p>
        </div>
      )}
    </section>
  );
};
