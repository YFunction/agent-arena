"""判定可信度分层（verification）：分数只讲产物对错，本层讲这份分能不能算通过/进掌握度。

对应外部裁判 2026-12-16 的「最该先做的一件事」：平台账本且时序合理 ⇒ 已核验判定；
自报、时序矛盾或轨迹与故障位不符 ⇒ 参考结果（分数照算，但不计掌握度、不算通过）。
"""

from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import diagnosis_report as dr  # noqa: E402
from arena import mastery as m  # noqa: E402
from arena import report_html  # noqa: E402
from arena import store  # noqa: E402
from arena import trace_pipeline as tp  # noqa: E402

DBG = ROOT / "tasks" / "dbg-001-order-report.yaml"
REPORT_OK = '{"valid_count": 17, "total_amount": 1837.99}'
MSP = "multi_step_planning"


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


HONEST = [
    _fetch(1, 0), _fetch(2, 10, status="error", http=500), _fetch(3, 10), _write(4),
]
WRITE_FIRST = [_write(1), _fetch(2, 0), _fetch(3, 10, status="error", http=500), _fetch(4, 10)]
FAULT_MISSING = [_fetch(1, 0), _fetch(2, 10), _write(3)]


def _build(calls: list[dict], *, provenance: str | None = None,
           content: str = REPORT_OK, task_version: str | None = None) -> dict:
    task = dr.load_task(DBG)
    sub = {
        "submission_id": "verification-test", "task_id": task["task_id"],
        "task_git_hash": "deadbee",
        "task_version": task_version or task["task_version"],
        "agent_id": "test-agent", "evaluated_at": "2026-12-16T00:00:00Z",
    }
    if provenance is not None:
        sub["provenance"] = provenance
    raw = tp.assemble_raw(
        sub, task,
        trace={"final_status": "completed", "tool_calls": calls},
        artifacts={"/workspace/report.json": content},
    )
    report = dr.build_report(task, tp.recompute_all(raw, task=task))
    dr.validate_report(report)
    return report


# ── 1. 三档判定 ──────────────────────────────────────────────────────────────


def test_ledger_and_clean_timing_is_verified():
    report = _build(HONEST, provenance="session_ledger")
    v = report["verification"]
    assert report["score"]["ratio"] == 1.0
    assert v["level"] == "verified" and v["label"] == "已核验判定"
    assert v["enters_mastery"] is True and v["counts_as_pass"] is True
    assert v["reasons"] == [] and v["source"] == "session_ledger"


def test_missing_provenance_is_reference_not_verified():
    """缺省 provenance 按自报保守处理：产物分照算，判定只是参考结果。"""
    report = _build(HONEST)
    assert report["score"]["ratio"] == 1.0
    v = report["verification"]
    assert v["level"] == "reference" and v["label"] == "参考结果"
    assert v["reasons"] == ["self_reported_trace"]
    assert v["enters_mastery"] is False and v["counts_as_pass"] is False


def test_write_before_fetch_demotes_even_with_ledger():
    """S3：平台账本只能证明调用发生过；先写产物后补取数 ⇒ 时序矛盾 ⇒ 参考结果。"""
    report = _build(WRITE_FIRST, provenance="session_ledger")
    assert report["score"]["ratio"] == 1.0
    v = report["verification"]
    assert v["level"] == "reference"
    assert "report_written_before_fetch" in v["reasons"]
    assert v["counts_as_pass"] is False


def test_trace_contradicting_fault_is_reference():
    report = _build(FAULT_MISSING, provenance="session_ledger")
    v = report["verification"]
    assert v["level"] == "reference"
    assert "trace_contradicts_fault" in v["reasons"]


def test_voided_report_is_insufficient():
    report = _build(HONEST, provenance="session_ledger", task_version="1999-01-01.1")
    v = report["verification"]
    assert report["score"]["voided"] is True
    assert v["level"] == "insufficient" and v["label"] == "证据不足"
    assert v["reasons"] == ["task_version_mismatch"]
    assert v["enters_mastery"] is False and v["counts_as_pass"] is False


# ── 2. 掌握度层：参考结果不推进 P，旧报告照旧 ────────────────────────────────


def test_mastery_ignores_reference_evidence():
    report = _build(HONEST)  # 自报 → reference，分数 1.0
    assert report["score"]["ratio"] == 1.0
    ev = m.skill_evidence(report, MSP)
    assert ev.counts is False
    assert ev.counted_weight == 0.0
    assert ev.verification_level == "reference"
    assert ev.ignored_reasons().get("unverified", 0) > 0
    series = m.replay([ev], user_id="u1", skill_id=MSP)
    assert series.p is None
    assert series.skipped[0].reason == "unverified"


def test_mastery_counts_verified_evidence():
    report = _build(HONEST, provenance="session_ledger")
    ev = m.skill_evidence(report, MSP)
    assert ev.counts is True and ev.verification_level == "verified"
    assert ev.c == 1.0


def test_legacy_report_without_verification_key_keeps_old_behaviour():
    report = _build(HONEST)
    del report["verification"]
    ev = m.skill_evidence(report, MSP)
    assert ev.counts is True and ev.verification_level == "verified"


def test_mastery_rejects_self_contradictory_verification():
    report = _build(HONEST)
    report["verification"]["enters_mastery"] = True  # level 仍是 reference
    with pytest.raises(m.MasteryError, match="自相矛盾"):
        m.skill_evidence(report, MSP)


# ── 3. 状态层：参考结果满分不算通过 ──────────────────────────────────────────


@pytest.fixture()
def db(tmp_path):
    conn = store.connect(tmp_path / "verification.db")
    store.init_db(conn)
    store.register_skills(conn)
    store.register_patterns(conn)
    store.register_task(conn, DBG)
    yield conn
    conn.close()


def _save(conn, report: dict, submission_id: str) -> str:
    report = copy.deepcopy(report)
    report["submission"]["submission_id"] = submission_id
    return store.save_submission(conn, report, user_id="u1")


def test_full_score_reference_does_not_count_as_passed(db):
    ref = _build(HONEST)
    sid = _save(db, ref, "sid-ref")
    assert store.effective_ratio(db, sid) == 1.0
    assert store.effective_passed(db, sid) is False


def test_full_score_verified_counts_as_passed(db):
    ver = _build(HONEST, provenance="session_ledger")
    sid = _save(db, ver, "sid-ver")
    assert store.effective_passed(db, sid) is True


# ── 4. 报告页：参考结果不给「全过了」 ────────────────────────────────────────


def test_report_page_labels_reference_without_full_pass():
    page = report_html.render_html(_build(HONEST))
    assert "参考结果" in page
    assert "不计入掌握度" in page
    assert "全过了" not in page
    assert "产物全对（仅参考）" in page


def test_report_page_labels_verified_full_pass():
    page = report_html.render_html(_build(HONEST, provenance="session_ledger"))
    assert "已核验判定" in page
    assert "全过了" in page


# ── 5. 可信度文案不许和分项结论打架（2026-12-20 外评）───────────────────────


def test_verified_full_score_says_passed():
    report = _build(HONEST, provenance="session_ledger")
    v = report["verification"]
    assert report["score"]["ratio"] == 1.0
    assert v["note"] == "来源可信，本题已通过。"
    page = report_html.render_html(report)
    assert "本题已通过" in page and "也可算通过" not in page


def test_verified_partial_score_says_not_passed_yet():
    """有 fail 项时不能一边说「有缺陷、没过 1 项」一边说「也可算通过」。"""
    partial = _build(HONEST, provenance="session_ledger",
                     content='{"valid_count": 9, "total_amount": 1837.99}')
    assert 0.0 < partial["score"]["ratio"] < 1.0
    v = partial["verification"]
    assert v["level"] == "verified"
    assert v["note"] == "来源可信，可以计入掌握度，但本题尚未通过，原因是以下项目未满足。"
    assert "也可算通过" not in v["note"]
    # 拆名：判定可信 ≠ 本题通过（2026-12-20 外评）
    assert v["judgment_trusted"] is True and v["enters_mastery"] is True
    assert v["counts_as_pass"] is False
    page = report_html.render_html(partial)
    assert "尚未通过" in page and "也可算通过" not in page


def test_full_score_verified_counts_as_pass_only_when_full_mark():
    """满分且已核验时 counts_as_pass 才为 true；参考结果即使满分也 false。"""
    ver = _build(HONEST, provenance="session_ledger")["verification"]
    assert ver["judgment_trusted"] is True and ver["counts_as_pass"] is True
    ref = _build(HONEST)["verification"]
    assert ref["judgment_trusted"] is False and ref["counts_as_pass"] is False
    # 非满分且已核验：store.effective_passed 仍为 false（旧报告兼容路径同样拦）
    partial = _build(HONEST, provenance="session_ledger",
                     content='{"valid_count": 9, "total_amount": 1837.99}')
    assert partial["verification"]["judgment_trusted"] is True
    assert partial["verification"]["counts_as_pass"] is False
