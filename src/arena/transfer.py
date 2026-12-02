"""陌生变体的确定性选题与结果判读。"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

try:
    from . import training
except ImportError:  # submission_api.py 作为独立脚本运行
    import training  # type: ignore[no-redef]

CRITERION = "同骨架、同族、同难度且此前未提交的变体；新题门禁通过、过程完整、未作废且得分率为 1.00。"


def unseen_peer(task: Mapping[str, Any], catalog: Iterable[Mapping[str, Any]],
                submitted_task_ids: set[str]) -> Mapping[str, Any] | None:
    position = training.family_position(task)
    template = task.get("variant_template_id")
    if position is None or not template:
        return None
    candidates = [
        item for item in catalog
        if item.get("task_id") != task.get("task_id")
        and item.get("task_id") not in submitted_task_ids
        and item.get("variant_template_id") == template
        and training.family_position(item) == position
        and (item.get("variant_meta") or {}).get("kind") == "variant"
    ]
    return sorted(candidates, key=lambda item: item["task_id"])[0] if candidates else None


def result(report: dict) -> dict:
    score = report["score"]
    passed = (score["ratio"] == 1.0 and not score["disqualified"]
              and not score.get("voided") and not report["process_fact"]["missing"])
    return {"submission_id": report["submission"]["submission_id"],
            "passed": passed, "criterion": CRITERION, "score_ratio": score["ratio"]}
