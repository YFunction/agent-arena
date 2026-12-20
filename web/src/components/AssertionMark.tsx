import { useId } from 'react';
import rawSpec from './assertion-marks.json';
import type { AssertionState } from '../types/arena';

/**
 * 四态标记。几何全部来自 assertion-marks.json —— 这里不允许出现任何坐标字面量，
 * 否则 scripts/verify_verdict_marks.py 验的就是另一套数字，验证会变成假绿。
 *
 * 标记不带色相：inkVar 只有一个，语义靠形状 / 填充 / 边框 / 记号四道通道。
 * 换肤、灰度打印、浏览器丢背景色都不会改变四态之间的相对关系。
 */
type MarkSpec = {
  label: string;
  shape: 'circle' | 'square';
  fill: 'full' | 'half' | 'none';
  border: 'none' | 'solid' | 'dashed' | 'corners';
  glyphMode: 'cutout' | 'ink';
  strokeWidth: number;
  dash?: number[];
  borderPolylines?: number[][][];
  polylines: number[][][];
};

const spec = rawSpec as unknown as {
  viewBox: number;
  inkVar: string;
  shape: { circle: { cx: number; cy: number; r: number }; square: { x: number; y: number; size: number } };
  states: Record<AssertionState, MarkSpec>;
};

const polylinePath = (points: number[][]): string =>
  points.map(([x, y], index) => `${index === 0 ? 'M' : 'L'}${x} ${y}`).join(' ');

export const AssertionMark: React.FC<{ state: AssertionState; size?: number }> = ({ state, size = 20 }) => {
  const mark = spec.states[state];
  // useId 会带冒号，冒号在 url(#…) 里不稳，去掉。
  const uid = useId().replace(/:/g, '');
  const box = spec.viewBox;
  const ink = `var(${spec.inkVar})`;
  const circle = spec.shape.circle;
  const square = spec.shape.square;
  const outline = mark.shape === 'circle'
    ? <circle cx={circle.cx} cy={circle.cy} r={circle.r} />
    : <rect x={square.x} y={square.y} width={square.size} height={square.size} />;
  const glyphPaths = mark.polylines.map(polylinePath);
  const halfId = `mark-half-${uid}`;
  const cutId = `mark-cut-${uid}`;
  const cutout = mark.glyphMode === 'cutout';

  return (
    <svg
      className="assertion-mark"
      width={size}
      height={size}
      viewBox={`0 0 ${box} ${box}`}
      aria-hidden="true"
    >
      {mark.fill === 'half' && (
        <defs>
          <clipPath id={halfId}>
            <rect x={0} y={0} width={box / 2} height={box} />
          </clipPath>
        </defs>
      )}
      {cutout && (
        <defs>
          {/* 遮罩里的白与黑是亮度通道，不是界面颜色：白=保留，黑=挖穿。 */}
          <mask id={cutId} maskUnits="userSpaceOnUse" x={0} y={0} width={box} height={box}>
            <rect x={0} y={0} width={box} height={box} fill="#fff" />
            <g fill="none" stroke="#000" strokeWidth={mark.strokeWidth} strokeLinecap="round" strokeLinejoin="round">
              {glyphPaths.map((d, index) => <path key={index} d={d} />)}
            </g>
          </mask>
        </defs>
      )}
      {mark.fill === 'full' && <g fill={ink} mask={cutout ? `url(#${cutId})` : undefined}>{outline}</g>}
      {mark.fill === 'half' && <g fill={ink} clipPath={`url(#${halfId})`}>{outline}</g>}
      {mark.border === 'corners' && (
        <g fill="none" stroke={ink} strokeWidth={mark.strokeWidth} strokeLinecap="round" strokeLinejoin="round">
          {(mark.borderPolylines ?? []).map((points, index) => <path key={index} d={polylinePath(points)} />)}
        </g>
      )}
      {(mark.border === 'solid' || mark.border === 'dashed') && (
        <g fill="none" stroke={ink} strokeWidth={mark.strokeWidth} strokeDasharray={mark.dash?.join(' ')}>
          {outline}
        </g>
      )}
      {!cutout && (
        <g fill="none" stroke={ink} strokeWidth={mark.strokeWidth} strokeLinecap="round" strokeLinejoin="round">
          {glyphPaths.map((d, index) => <path key={index} d={d} />)}
        </g>
      )}
    </svg>
  );
};
