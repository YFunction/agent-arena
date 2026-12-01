"""判不出来的格子也要有「下一步」（B-66 / 外评 2026-12-01 Q3）。

## 这条规则在修什么

`unscored` 与 `blocked` 两格原来在页面上只有一句安抚话（"缺的是证据，不是你会不会"）。
当一次失败同时被多条豁免规则免责（流程被截断 / 故障没被注入 / 过程没上报），
整页可能**一个动作都没有**——报告的作用就是告诉他下一步做什么，这一格却停在了结论上。

修法：给 `reason_code` 建一张**理由码表**（`docs/unscored-reasons-v0.yaml`），
每条给「事实句 + 动作句」。它不进掌握度、不产出错误模式，只把已知的原因说成一句人话。

## 四条判据

1. **枚举与词表对齐**：schema 里 `reason_code` 的每一个值都必须有词条。
   新加一个豁免码却忘了写话，是这套系统最容易犯的错——所以这条先红。
2. **页面上真的有动作**：拿一份「故障没被注入」的报告渲染，页面上要看得到
   「检查你调用的目标对不对」这类句子，而不只是「没算分」。
3. **不许漏机器码**：理由码表自身的文案里不许出现 `reason_code` / 断言 id / 字段名
   （加载期就拦），页面那一侧也有既有硬口径。
4. **没词条时退回兜底句**，不是崩、也不是空白。
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import diagnosis_report as dr  # noqa: E402
from arena import reference_agent as ra  # noqa: E402
from arena import report_html  # noqa: E402
from arena import trace_pipeline as tp  # noqa: E402
from arena import unscored_notes  # noqa: E402

SCHEMA = ROOT / "docs" / "diagnosis-report.schema.json"
TASK_PATH = ROOT / "tasks" / "dbg-001-order-report.yaml"


def _reason_codes() -> list[str]:
    """从 schema 里读 `reason_code` 的枚举——真相源是 schema，不是这张表。"""
    data = json.loads(SCHEMA.read_text(encoding="utf-8"))
    found: list[str] = []

    def walk(node):
        if isinstance(node, dict):
            if "enum" in node and isinstance(node["enum"], list):
                if any(isinstance(v, str) and re.fullmatch(r"[a-z][a-z0-9_]*", v)
                       for v in node["enum"]):
                    parent = set(node["enum"])
                    if parent & {"trace_not_reported", "trace_truncated"}:
                        found.extend(node["enum"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(data)
    assert found, "没在 schema 里找到 reason_code 枚举，检查断言是否过期"
    return sorted(set(found))


def test_every_reason_code_has_a_line():
    """枚举里的每一个理由都必须有话——这是本模块存在的理由。"""
    reasons = unscored_notes.load_reasons()
    missing = [code for code in _reason_codes() if code not in reasons]
    assert not missing, f"这些 reason_code 没有词条，学生只会看到一句安抚话：{missing}"


def test_the_table_does_not_carry_a_stale_code():
    """反过来也要查：表里有、枚举里没有 ⇒ 要么枚举漏了，要么这条话永远渲染不到。"""
    reasons = set(unscored_notes.load_reasons())
    stale = reasons - set(_reason_codes())
    assert not stale, f"理由码表里有枚举外的码，永远渲染不到：{sorted(stale)}"


def test_note_lookup_returns_both_lines():
    note = unscored_notes.note_for("fault_not_triggered")
    assert note and note["plain"] and note["action"]
    assert unscored_notes.note_for("no_such_code") is None
    assert unscored_notes.note_for(None) is None


def test_a_broken_table_fails_loudly(tmp_path):
    """结构破损要在加载时报错，不许渲染出一格空白。"""
    bad = tmp_path / "bad.yaml"
    bad.write_text("version: v0\nreasons:\n  - code: x\n    plain: 只有一句\n", encoding="utf-8")
    with pytest.raises(unscored_notes.UnscoredNoteError, match="缺 action"):
        unscored_notes.load_reasons(bad)


def test_machine_words_are_rejected_in_the_table(tmp_path):
    """这两句是给人看的：写进 `trace_truncated` 这种词就报错。"""
    bad = tmp_path / "bad.yaml"
    bad.write_text(
        "version: v0\nreasons:\n  - code: x\n    plain: 落到 trace_truncated 了\n"
        "    action: 重跑\n",
        encoding="utf-8",
    )
    with pytest.raises(unscored_notes.UnscoredNoteError, match="机器词"):
        unscored_notes.load_reasons(bad)


# ── 页面上真的有动作 ──────────────────────────────────────────────────────


def _report_for_param_missing() -> dict:
    """一份 R3 被判「故障没被注入」的真实报告（`param_missing` 形态，参数一错服务端就 400）。"""
    import threading

    from arena import mock_tools as mt

    task = dr.load_task(TASK_PATH)
    srv, svc = mt.make_server(task, port=0)
    host, port = srv.server_address[:2]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        svc.reset()
        run = ra.ReferenceAgent(task, ra.ToolClient(f"http://{host}:{port}"),
                                flaw="param_missing").run()
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=5)
    submission = {
        "submission_id": "sub-unscored-note",
        "task_id": task["task_id"],
        "task_git_hash": "deadbee",
        "task_version": task["task_version"],
        "agent_id": ra.AGENT_ID,
        "evaluated_at": "2026-12-01T00:00:00Z",
        "invoke": {"duration_ms": 100, "timeout_seconds": 60, "platform_retries": 0},
    }
    built = tp.recompute_all(
        tp.assemble_raw(submission, task, trace=run.trace, artifacts=run.artifacts), task=task
    )
    return dr.build_report(task, built)


def test_the_page_says_what_to_do_when_a_line_cannot_be_judged():
    report = _report_for_param_missing()
    r3 = next(a for a in report["assertions"] if a["id"].startswith("R3"))
    assert r3["state"] == "unscored" and r3["reason_code"] == "fault_not_triggered"

    body = report_html.render_html(report, task_title="核对报告").split("</style>", 1)[-1]
    assert "故障点你没走到" in body, "原因要写在页面上，不能只留在 JSON 里"
    assert "检查你调用的目标对不对" in body, "缺这一句就还是「只有一个结论、没有下一步」"
    assert "fault_not_triggered" not in body, "理由码本身不许漏回页面"
    assert not re.search(r"\bR\d+_[a-z_]+\b", body)


def test_a_delivery_failure_page_still_keeps_its_own_action():
    """既有那条（超时/崩溃/没交/交空）的自带动作句不能被这张表挤掉。"""
    report = _report_for_param_missing()
    body = report_html.render_html(report).split("</style>", 1)[-1]
    if "这几项不算能力问题" in body:
        assert "把这一步重做一遍" in body
