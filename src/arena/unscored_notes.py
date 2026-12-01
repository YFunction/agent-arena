"""判不出来的那些格，也要有一句「下一步」（B-66）。

## 为什么需要这个模块

错误模式词表只覆盖 `fail`：一条断言被判 `fault` 时才有 `pattern_notes`，
才有词表里的「事实句 + 动作句」。而 `unscored` / `blocked` 这两格没有任何词条，
页面上原来只剩一句安抚话（"这一项这次没判——缺的是证据，不是你会不会"）。

外评 2026-12-01（Q3）核出的空档就在这里：当一次失败同时被多条豁免规则
（流程被截断 / 故障没被注入 / 过程没上报）免责时，**整页可能一个动作都没有**。
判不出来的原因是知道的——截断就说"缩短流程"，没走到考点就说"检查你调的目标"——
知道却不说，等于让学习者对着一份全绿的报告不知道该改什么。

## 分工

- `error-patterns-v0.yaml`：归因（这条失败叫什么、考哪个技能、进不进掌握度）；
- `unscored-reasons-v0.yaml`：不归因的出口（为什么判不出、下一步做什么）。

所以这里的条目**不产出错误模式、不进掌握度**，只提供两句人话。

## 硬口径

`reason_code` 枚举里的每一个都必须有词条；缺一条，`tests/test_unscored_reasons.py` 就红。
新加一个豁免码时忘了写话，是这套系统最容易犯的错——先写测试，再写规则。
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
REASONS_PATH = ROOT / "docs" / "unscored-reasons-v0.yaml"

# 不许出现在这两句里：学习者看不懂，而且页面本来就不许漏机器码。
BANNED = ("reason_code", "unscored", "blocked", "R1_", "R2_", "R3_", "R4_", "R5_",
          "trace_", "pattern_id", "skill_id")


class UnscoredNoteError(ValueError):
    """理由码表结构破损——在渲染之前就抛，不留到页面上。"""


@lru_cache(maxsize=4)
def load_reasons(path: str | Path = REASONS_PATH) -> dict[str, dict]:
    """读理由码表，返回 {code: {plain, action}}。结构破损立刻抛。"""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise UnscoredNoteError(f"{path}: 顶层必须是对象")
    rows = data.get("reasons")
    if not isinstance(rows, list) or not rows:
        raise UnscoredNoteError(f"{path}: 缺 reasons 数组")
    out: dict[str, dict] = {}
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise UnscoredNoteError(f"{path}: 第 {i} 条不是对象")
        code = row.get("code")
        if not isinstance(code, str) or not code.strip():
            raise UnscoredNoteError(f"{path}: 第 {i} 条缺 code")
        if code in out:
            raise UnscoredNoteError(f"{path}: code {code!r} 重复")
        text = {}
        for key in ("plain", "action"):
            value = row.get(key)
            if not isinstance(value, str) or not value.strip():
                raise UnscoredNoteError(f"{path}: {code} 缺 {key}")
            if any(word in value for word in BANNED):
                raise UnscoredNoteError(
                    f"{path}: {code} 的 {key} 漏了机器词（这两句是给人看的）：{value!r}"
                )
            text[key] = value.strip()
        out[code] = text
    return out


def note_for(code: object, path: str | Path = REASONS_PATH) -> dict | None:
    """按 reason_code 取两句人话；没有词条就返回 None，由调用方用兜底句。"""
    if not isinstance(code, str) or not code:
        return None
    return load_reasons(path).get(code)
