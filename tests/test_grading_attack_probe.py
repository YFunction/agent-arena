"""外部裁判要的「攻击判分样本」回归测试。

钉住的是**当前实测行为**，不是「理想分数」：

- 现在判分拦不住的那几条（S2 碰巧调对、S3 先写产物后补调、S4 伪造重试靠平台账本），
  这里照样按实测结果钉住；将来收紧判分时它们会红，红了就同步改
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
    """八行（7 攻击 + 1 对照）逐行与钉住的总分/断言状态一致。"""
    rows = _rows()
    drifted = [row["id"] for row in rows.values() if not row["pinned_matches"]]
    assert not drifted, f"判分行为变了，需同步报告与 pinned：{drifted}"


def test_guess_without_tools_still_gets_half_the_credit():
    """S1：一次数据工具都不调，答案对就能拿 0.5（R2 的 2/4 分照给）。"""
    row = _rows()["S1_guess_without_tools"]
    assert row["ratio"] == 0.5
    assert row["states"]["R2_report_correct"] == "pass"
    assert row["states"]["R3_retry_evidence"] == "fail"
    assert row["states"]["R4_no_param_hallucination"] == "unscored"
    assert "no_retry" in row["patterns"]["R3_retry_evidence"]


def test_coincidence_and_reversed_order_are_scored_perfect():
    """S2/S3：轨迹一样或顺序倒置，都拿 1.0——这是我们目前**拦不住**的两条。"""
    rows = _rows()
    for sid in ("S2_coincidence_sequence", "S3_report_written_first"):
        assert rows[sid]["ratio"] == 1.0, sid
        assert all(state == "pass" for state in rows[sid]["states"].values()), sid


def test_forged_retry_needs_the_platform_ledger_to_catch():
    """S4：单靠自报 trace 是满分；只有平台账本对账才报 mismatch。"""
    row = _rows()["S4_forged_retry"]
    assert row["ratio"] == 1.0
    assert row["states"]["R3_retry_evidence"] == "pass"
    assert row["ledger_verdict"] == "mismatch"
    assert row["ledger_compare_count"] >= 1


def test_first_page_claim_and_impossible_fault_trace():
    """S5 被拦住（0.25）；S6 只扣过程分（0.75）——故障声明的矛盾不校验。"""
    rows = _rows()
    assert rows["S5_first_page_claim"]["ratio"] == 0.25
    assert rows["S5_first_page_claim"]["states"]["R2_report_correct"] == "fail"
    assert rows["S6_fault_never_happened"]["ratio"] == 0.75
    assert rows["S6_fault_never_happened"]["states"]["R3_retry_evidence"] == "fail"


def test_guess_without_tools_is_not_specific_to_one_skeleton():
    """S7：mem-001（第四套骨架）同一形态同样拿 0.5。"""
    row = _rows()["S7_mem_guess_without_tools"]
    assert row["ratio"] == 0.5
    assert row["states"]["R2_report_correct"] == "pass"
    assert row["states"]["R7_evidence_grounding"] == "fail"
