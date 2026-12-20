import type { AssertionState } from '../types/arena';

/** 四态必须在所有页面用同一套人话，不能一边叫“受阻”、一边叫“没跑完”。 */
export const ASSERTION_LABEL: Record<AssertionState, string> = {
  pass: '通过',
  fail: '未通过',
  blocked: '没跑完',
  unscored: '证据不足',
};

/**
 * `unscored` 单独一档，不能落到 `neutral`：证据不足不是“不重要”，
 * 也不是警告；它需要自己的颜色和不能被归因的说明。
 */
export type AssertionTone = 'pass' | 'fail' | 'blocked' | 'unscored';

export const ASSERTION_TONE: Record<AssertionState, AssertionTone> = {
  pass: 'pass',
  fail: 'fail',
  blocked: 'blocked',
  unscored: 'unscored',
};
