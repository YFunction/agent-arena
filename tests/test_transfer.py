"""迁移通过必须来自新题有效满分报告。"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import transfer  # noqa: E402


def test_transfer_result_rejects_voided_or_missing_process_even_with_full_ratio():
    report = {
        "submission": {"submission_id": "new-task-submission"},
        "score": {"ratio": 1.0, "disqualified": False, "voided": False},
        "process_fact": {"missing": False},
    }
    assert transfer.result(report)["passed"] is True
    report["score"]["voided"] = True
    assert transfer.result(report)["passed"] is False
    report["score"]["voided"] = False
    report["process_fact"]["missing"] = True
    assert transfer.result(report)["passed"] is False
