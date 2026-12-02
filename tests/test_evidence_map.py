"""证据链接只靠报告中明示的编号，不能按顺序猜。"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import evidence_map  # noqa: E402


def test_evidence_map_keeps_explicit_links_and_exposes_missing_references():
    report = {
        "submission": {"submission_id": "sub-1"}, "scoring_version": "2026-01-01.1",
        "trace_view": [{"call_index": 1, "name": "read", "status": "success", "params": {"secret": "x"}}],
        "assertions": [
            {"id": "R1", "title": "检查", "state": "fail", "error_patterns": ["a"],
             "evidence": {"observed": {"violations": [{"call_index": 1}, {"call_index": 9}]}}},
            {"id": "R2", "state": "pass", "evidence": {"observed": {"value": 1},
                                                    "expected": {"call_index": 1}}},
        ],
    }
    result = evidence_map.from_report(report)
    assert result["assertions"][0]["call_indices"] == [1]
    assert result["assertions"][1]["call_indices"] == []
    assert result["unlinked_assertion_ids"] == ["R2"]
    assert result["unresolved_call_indices"] == [9]
    assert "params" not in result["calls"][0]


def test_missing_trace_is_explicit_and_never_invents_a_call():
    report = {
        "submission": {"submission_id": "sub-2"}, "scoring_version": "2026-01-01.1",
        "assertions": [{"id": "R1", "state": "unscored", "evidence": {"observed": None}}],
    }
    result = evidence_map.from_report(report)
    assert result["trace_available"] is False
    assert result["calls"] == []
    assert result["assertions"][0]["call_indices"] == []
