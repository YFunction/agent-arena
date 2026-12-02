"""报告证据的只读投影，供未来前端定位诊断与工具调用。"""

from __future__ import annotations


def _explicit_call_indices(value) -> set[int]:
    """只认证据中明确写出的调用编号；不凭顺序或相似参数猜。"""
    found: set[int] = set()
    if isinstance(value, dict):
        index = value.get("call_index")
        if isinstance(index, int) and not isinstance(index, bool) and index > 0:
            found.add(index)
        indices = value.get("call_indices")
        if isinstance(indices, list):
            found.update(i for i in indices if isinstance(i, int) and not isinstance(i, bool) and i > 0)
        for key, nested in value.items():
            if key not in ("call_index", "call_indices"):
                found.update(_explicit_call_indices(nested))
    elif isinstance(value, list):
        for nested in value:
            found.update(_explicit_call_indices(nested))
    return found


def from_report(report: dict) -> dict:
    """从生效报告导出地图；原报告仍是判分与重评的唯一真相源。"""
    raw_calls = report.get("trace_view")
    calls = [
        {key: call[key] for key in ("call_index", "name", "status", "http_status") if key in call}
        for call in raw_calls if isinstance(call, dict)
    ] if isinstance(raw_calls, list) else []
    known = {call.get("call_index") for call in calls}
    assertions = []
    unlinked = []
    unresolved = set()
    for item in report.get("assertions") or []:
        evidence = item.get("evidence") or {}
        indices = _explicit_call_indices({"observed": evidence.get("observed"),
                                          "extra": evidence.get("extra")})
        linked = sorted(indices & known)
        unresolved.update(indices - known)
        if not linked:
            unlinked.append(item["id"])
        assertions.append({
            "id": item["id"], "title": item.get("title", item["id"]),
            "state": item["state"], "error_patterns": item.get("error_patterns") or [],
            "call_indices": linked, "observed": evidence.get("observed"),
            "note": item.get("note"),
        })
    return {
        "submission_id": report["submission"]["submission_id"],
        "scoring_version": report["scoring_version"],
        "trace_available": isinstance(raw_calls, list),
        "calls": calls,
        "assertions": assertions,
        "unlinked_assertion_ids": unlinked,
        "unresolved_call_indices": sorted(unresolved),
    }
