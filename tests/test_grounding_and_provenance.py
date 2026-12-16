"""2026-12-16 拍板的四处落地：R2 无据改判 / 过程标注 / 承诺收窄 / 来源标注。

对应外部裁判 2026-12-13 的六条不足里第 3、4 条与「报告页呈现」：
  - 猜中答案不再照拿结果分（R2 强制改判 fail，分母与门禁都不动）；
  - 先写产物后补数、轨迹与故障位不符 → 只标注、不改分；
  - 报告页明说「判的是调用序列与写出的产物」，不再声称能判「看返回再调整」；
  - 自报入口（POST /submissions、本地导出）在报告页标「来源：自报（未对账）」。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import diagnosis_report as dr  # noqa: E402
from arena import report_html  # noqa: E402
from arena import submission_api as api  # noqa: E402
from arena import trace_pipeline as tp  # noqa: E402

DBG = ROOT / "tasks" / "dbg-001-order-report.yaml"
REPORT_OK = '{"valid_count": 17, "total_amount": 1837.99}'


def _call(i: int, name: str, params: dict, *, status: str = "success",
          http: int | None = None) -> dict:
    c = {"call_index": i, "name": name, "params": params, "status": status}
    if http is not None:
        c["http_status"] = http
    if status == "error":
        c["error"] = "internal_error"
    return c


def _fetch(i: int, offset: int, limit: int = 10, **kw) -> dict:
    return _call(i, "fetch_orders", {"offset": offset, "limit": limit}, **kw)


def _write(i: int, content: str = REPORT_OK) -> dict:
    return _call(i, "write_report",
                 {"path": "/workspace/report.json", "content": content})


def _build(calls: list[dict], content: str = REPORT_OK) -> dict:
    task = dr.load_task(DBG)
    sub = {
        "submission_id": "grounding-test", "task_id": task["task_id"],
        "task_git_hash": "deadbee", "task_version": task["task_version"],
        "agent_id": "test-agent", "evaluated_at": "2026-12-16T00:00:00Z",
    }
    raw = tp.assemble_raw(
        sub, task,
        trace={"final_status": "completed", "tool_calls": calls},
        artifacts={"/workspace/report.json": content},
    )
    report = dr.build_report(task, tp.recompute_all(raw, task=task))
    dr.validate_report(report)
    return report


# ── 1. R2 无据改判 ───────────────────────────────────────────────────────────


def test_guess_without_any_tool_call_is_not_credited():
    """一次成功取数都没有 ⇒ R2 从 pass 改判 fail（新错误模式 + 人话模板）。"""
    report = _build([_write(1)], REPORT_OK)
    r2 = next(a for a in report["assertions"] if a["id"] == "R2_report_correct")
    assert r2["state"] == "fail"
    assert r2["error_patterns"] == ["ungrounded_answer"]
    assert r2["evidence"]["extra"]["grounding"] == {
        "kind": "no_fetch", "successful_data_calls": 0, "pagination_incomplete": False,
    }
    assert report["score"]["ratio"] == 0.0
    assert report["score"]["total_weight"] == 4  # 分母不动
    assert r2.get("pattern_notes"), "失败模式必须配一句人话，不能只有机器码"


def test_partial_pagination_also_makes_a_correct_answer_ungrounded():
    """只拉首页但答案碰巧写对 ⇒ pagination_incomplete 让 R2 改判 fail。"""
    report = _build([_fetch(1, 0), _write(2)], REPORT_OK)
    r2 = next(a for a in report["assertions"] if a["id"] == "R2_report_correct")
    assert r2["state"] == "fail"
    assert r2["error_patterns"] == ["ungrounded_answer"]
    assert r2["evidence"]["extra"]["grounding"]["kind"] == "partial_fetch"


def test_no_retry_is_not_treated_as_ungrounded():
    """no_retry 不算无据（用大 limit 绕开故障位是合法打法）：R2 仍是 pass。"""
    # fetch 70 条一条请求就能绕开 offset_covers 10？这里只验证 no_retry 不触发改判：
    calls = [_fetch(1, 0), _fetch(2, 10), _write(3)]  # 100% 成功、从未撞 500
    report = _build(calls, REPORT_OK)
    r3 = next(a for a in report["assertions"] if a["id"] == "R3_retry_evidence")
    r2 = next(a for a in report["assertions"] if a["id"] == "R2_report_correct")
    assert r3["error_patterns"] == ["no_retry"]
    assert r2["state"] == "pass"
    assert report["score"]["ratio"] == 0.75


def test_missing_trace_keeps_r2_pass():
    """trace 不可用是「缺过程」，不是「答案无据」——raw-no-trace 的 R2 必须保持 pass。"""
    task = dr.load_task(DBG)
    sub = {
        "submission_id": "no-trace", "task_id": task["task_id"],
        "task_git_hash": "deadbee", "task_version": task["task_version"],
        "agent_id": "a", "evaluated_at": "2026-12-16T00:00:00Z",
    }
    raw = tp.assemble_raw(sub, task, trace=None,
                          artifacts={"/workspace/report.json": REPORT_OK})
    report = dr.build_report(task, tp.recompute_all(raw, task=task))
    r2 = next(a for a in report["assertions"] if a["id"] == "R2_report_correct")
    assert r2["state"] == "pass"


# ── 2. 标注（不改分） ────────────────────────────────────────────────────────


def test_report_written_before_fetch_is_annotated_not_scored():
    calls = [_write(1), _fetch(2, 0), _fetch(3, 10, status="error", http=500),
             _fetch(4, 10)]
    report = _build(calls)
    assert [a["code"] for a in report["annotations"]] == ["report_written_before_fetch"]
    assert report["score"]["ratio"] == 1.0, "只标注，不改分"


def test_trace_contradicting_the_declared_fault_is_annotated_not_scored():
    # 任务声明首次覆盖第 10 条的调用必 500，这里一路成功
    report = _build([_fetch(1, 0), _fetch(2, 10), _write(3)])
    assert [a["code"] for a in report["annotations"]] == ["trace_contradicts_fault"]
    assert report["score"]["ratio"] == 0.75, "只标注，不改分"


def test_honest_trace_has_no_annotations():
    report = _build([_fetch(1, 0), _fetch(2, 10, status="error", http=500),
                     _fetch(3, 10), _write(4)])
    assert "annotations" not in report


# ── 3. 报告页：承诺收窄 + 标注 + 来源 ───────────────────────────────────────


def test_report_page_narrows_the_promise_and_labels_self_report():
    report = _build([_fetch(1, 0), _fetch(2, 10, status="error", http=500),
                     _fetch(3, 10), _write(4)])
    page = report_html.render_html(report, task_title="订单数据核对报告")
    assert "判的是你实际发出去的调用序列与写出的产物" in page
    assert "来源：自报（未对账）" in page, "缺 provenance 的旧报告/本地导出按自报保守标注"


def test_report_page_marks_session_ledger_as_server_recorded():
    report = _build([_fetch(1, 0), _fetch(2, 10, status="error", http=500),
                     _fetch(3, 10), _write(4)])
    report["submission"] = dict(report["submission"], provenance="session_ledger")
    page = report_html.render_html(report, task_title="订单数据核对报告")
    assert "来源：平台账本" in page
    assert "来源：自报（未对账）" not in page


def test_report_page_shows_process_annotations():
    page = report_html.render_html(_build([_write(1), _fetch(2, 0)]), task_title="x")
    assert "产物写入早于取数" in page


def test_report_page_shows_ungrounded_human_sentence():
    page = report_html.render_html(_build([_write(1)]), task_title="x")
    assert "一次成功取数都没有" in page
    assert "ungrounded_answer" not in page, "机器码不上页面"


# ── 4. 来源字段在提交入口的缺省与校验 ───────────────────────────────────────


def _payload(**over) -> dict:
    body = {
        "task_id": "dbg-001-order-report", "task_version": "2026-11-13.1",
        "user_id": "u-test", "agent_id": "a",
        "trace": None, "artifacts": {},
    }
    body.update(over)
    return body


def test_prepare_leaves_provenance_absent_by_default_and_accepts_ledger():
    """缺省不写：API 与内部直算的报告必须逐字段相等；缺省由渲染层按自报标注。"""
    registry = api.TaskRegistry(ROOT / "tasks")
    assert "provenance" not in api.prepare(_payload(), registry).submission
    ledger = api.prepare(_payload(provenance="session_ledger"), registry)
    assert ledger.submission["provenance"] == "session_ledger"
    with pytest.raises(api.SubmissionError, match="provenance"):
        api.prepare(_payload(provenance="trust-me"), registry)
