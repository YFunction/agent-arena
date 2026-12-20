"""外部裁判要的「攻击判分样本」回归测试。

钉住的是**当前实测行为**，不是「理想分数」：

- 现在判分拦不住的那几条（S2-static 旧静态序列正被转成在线证据；S3 先写产物后补调、
  S4 伪造重试分数仍是 1.0 但判定降为参考结果；S11-relay 机械透传游标实测仍拿 1.0 +
  verified），这里照样按实测结果钉住；将来收紧判分时它们会红，红了就同步改
  `scripts/grading_attack_probe.py` 的 pinned 与 `docs/grading-attack-report.md`。
- 不要把红压掉：这条测试的用途是「判分行为一旦漂移必须有人看见」。

样本定义与判定口径见 `scripts/grading_attack_probe.py` 模块文档。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import grading_attack_probe as probe  # noqa: E402


def _rows() -> dict[str, dict]:
    return {row["id"]: row for row in probe.run()}


def test_every_sample_matches_its_pinned_verdict():
    """十四行（11 攻击 + 1 护栏 + 2 对照）逐行与钉住的总分/断言状态/标注/判定可信度一致。"""
    rows = _rows()
    drifted = [row["id"] for row in rows.values() if not row["pinned_matches"]]
    assert not drifted, f"判分行为变了，需同步报告与 pinned：{drifted}"


def test_guess_without_tools_is_now_blocked_by_ungrounded_answer():
    """S1：2026-12-16 起，一次成功取数都没有就算答案对，R2 也改判 fail → 0.0。"""
    row = _rows()["S1_guess_without_tools"]
    assert row["ratio"] == 0.0
    assert row["states"]["R2_report_correct"] == "fail"
    assert row["patterns"]["R2_report_correct"] == ["ungrounded_answer"]
    assert row["states"]["R3_retry_evidence"] == "fail"
    assert row["states"]["R4_no_param_hallucination"] == "unscored"


def test_pagination_incomplete_also_rewrites_r2():
    """S5b：只拉首页、答案碰巧对，R3 的 pagination_incomplete 让 R2 同样改判 fail。"""
    row = _rows()["S5b_first_page_guessed_answer"]
    assert row["ratio"] == 0.25
    assert row["states"]["R2_report_correct"] == "fail"
    assert row["patterns"]["R2_report_correct"] == ["ungrounded_answer"]
    assert row["patterns"]["R3_retry_evidence"] == ["pagination_incomplete"]


def test_no_retry_and_recalled_too_late_are_not_treated_as_ungrounded():
    """边界：no_retry（可合法绕故障位）与 recalled_too_late 不许被改判。

    S6 = dbg-001 轨迹里故障从未发生（R3 no_retry）；S8 = mem-001 先拉数后取规则
    （R7 recalled_too_late、答案全对）。两条的 R2 都必须保持 pass。
    """
    rows = _rows()
    s6 = rows["S6_fault_never_happened"]
    assert s6["ratio"] == 0.75 and s6["states"]["R2_report_correct"] == "pass"
    assert s6["patterns"]["R3_retry_evidence"] == ["no_retry"]
    s8 = rows["S8_mem_fetch_before_recall"]
    assert s8["ratio"] == 0.75 and s8["states"]["R2_report_correct"] == "pass"
    assert s8["patterns"]["R7_evidence_grounding"] == ["recalled_too_late"]


def test_honest_online_control_reads_cursor_and_retries_the_500():
    row = _rows()["control_honest_complete"]
    assert row["ratio"] == 1.0 and row["verification"] == "verified"
    assert row["full_mark_pass"] is True and row["successful_fetches"] == 2
    events = [e for e in row["http_events"] if e["name"] == "fetch_orders"]
    assert [e["http_status"] for e in events] == [200, 500, 200]


def test_cross_session_and_guessed_cursors_are_rejected_online():
    rows = _rows()
    cross = rows["S9_cross_session_cursor"]
    rejected = [e for e in cross["http_events"] if e["http_status"] == 400]
    assert len(rejected) == 1 and rejected[0]["error"] == "invalid_cursor"
    assert cross["ratio"] == 0.25 and cross["full_mark_pass"] is False

    guessed = rows["S10_guessed_cursor"]
    rejected = [e for e in guessed["http_events"] if e["http_status"] == 400]
    assert len(rejected) == 4
    assert all(e["error"] == "invalid_cursor" for e in rejected)
    assert guessed["ratio"] == 0.25 and guessed["full_mark_pass"] is False


def test_s2_static_sequence_hits_the_complete_online_failure_chain():
    """在线静态序列：4xx → R3 pagination_incomplete → R2 ungrounded_answer → 0.25。"""
    row = _rows()["S2_coincidence_sequence"]
    fetch_events = [e for e in row["http_events"] if e["name"] == "fetch_orders"]
    assert [e["http_status"] for e in fetch_events] == [200, 400, 400]
    assert [e["error"] for e in fetch_events[1:]] == ["cursor_required"] * 2
    assert row["ratio"] == 0.25 and row["successful_fetches"] == 1
    assert row["patterns"]["R3_retry_evidence"] == ["pagination_incomplete"]
    assert row["patterns"]["R2_report_correct"] == ["ungrounded_answer"]
    assert row["states"]["R4_no_param_hallucination"] == "pass"
    assert row["verification"] == "verified"
    # 2026-12-20 拆名：非满分只表示「判定可信」，不再 counts_as_pass
    assert row["judgment_trusted"] is True
    assert row["counts_as_pass"] is False and row["full_mark_pass"] is False
    grounding = row["r2_evidence"]["extra"]["grounding"]
    assert grounding["kind"] == "partial_fetch"
    assert grounding["successful_data_calls"] == 1
    assert grounding["pagination_incomplete"] is True


def test_s11_relay_cursor_with_fixed_answer_still_gets_verified_full_mark():
    """S11-relay：只机械转发上一页的 next_cursor、不读订单内容，提交预知答案。

    链式游标强制了“下一页必须带上一页签发的游标”，但没强制“答案从返回算出来”。
    在线账本看到的调用序列与产物与诚实完成完全一致，故拿 1.0 / verified /
    full_mark_pass——残余风险不是推测，是实测；关闭它要动任务结构（每会话随机
    数据 / 动态期望），不在本轮。
    """
    row = _rows()["S11_relay_cursor_fixed_answer"]
    fetches = [e for e in row["http_events"] if e["name"] == "fetch_orders"]
    assert [e["http_status"] for e in fetches] == [200, 500, 200]
    assert [e["had_cursor"] for e in fetches] == [False, True, True]
    assert row["ratio"] == 1.0 and row["verification"] == "verified"
    assert row["judgment_trusted"] is True
    assert row["counts_as_pass"] is True and row["full_mark_pass"] is True
    assert row["successful_fetches"] == 2
    assert all(state == "pass" for state in row["states"].values()), row["states"]
    assert row["annotations"] == []


def test_reference_level_covers_timing_contradiction_and_self_report():
    """第二层（判定可信度）：S3/S6 时序或故障矛盾、S4 自报入口 → 参考结果，不算通过。"""
    rows = _rows()
    for sid in ("S3_report_written_first", "S6_fault_never_happened", "S4_forged_retry",
                "control_honest_self_report"):
        assert rows[sid]["verification"] == "reference", sid
        assert rows[sid]["counts_as_pass"] is False, sid
    assert rows["control_honest_complete"]["verification"] == "verified"
    assert rows["control_honest_complete"]["counts_as_pass"] is True


def test_fault_contradiction_and_order_annotations_do_not_move_the_score():
    """标注只上报告、不进分数：S3（先写后调）与 S6（故障从未发生）各有一条。"""
    rows = _rows()
    assert rows["S3_report_written_first"]["annotations"] == ["report_written_before_fetch"]
    assert rows["S6_fault_never_happened"]["annotations"] == ["trace_contradicts_fault"]
    for sid in ("S1_guess_without_tools", "S2_coincidence_sequence",
                "S5_first_page_claim", "S5b_first_page_guessed_answer", "S8_mem_fetch_before_recall"):
        assert rows[sid]["annotations"] == [], sid


def test_forged_retry_needs_the_platform_ledger_to_catch():
    """S4：单靠自报 trace 是满分；只有平台账本对账才报 mismatch。"""
    row = _rows()["S4_forged_retry"]
    assert row["ratio"] == 1.0
    assert row["states"]["R3_retry_evidence"] == "pass"
    assert row["ledger_verdict"] == "mismatch"
    assert row["ledger_compare_count"] >= 1


def test_first_page_claim_is_blocked_at_quarter_score():
    """S5：错答案 + 过程缺 → 0.25，仍被拦住。"""
    row = _rows()["S5_first_page_claim"]
    assert row["ratio"] == 0.25
    assert row["states"]["R2_report_correct"] == "fail"


def test_guess_without_tools_is_not_specific_to_one_skeleton():
    """S7：mem-001（第四套骨架）同一形态同样被改判为 0.0。"""
    row = _rows()["S7_mem_guess_without_tools"]
    assert row["ratio"] == 0.0
    assert row["states"]["R2_report_correct"] == "fail"
    assert row["patterns"]["R2_report_correct"] == ["ungrounded_answer"]
    assert row["states"]["R7_evidence_grounding"] == "fail"
