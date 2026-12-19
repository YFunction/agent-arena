"""外部 Agent 接入契约：全库一致性 + 不泄露私有任务字段。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import agent_contract as ac  # noqa: E402
from arena import diagnosis_report as dr  # noqa: E402
from arena import submission_api as api  # noqa: E402

TASKS = sorted((ROOT / "tasks").glob("*.yaml"))

# 这些字段只能留在任务定义与判分侧，绝不能出现在给外部 Agent 的 manifest 里。
BANNED_KEYS = {
    "rubric_gate", "rubric_credit", "scoring", "test_inputs", "fault_injection",
    "mock", "expected", "derivation", "attribution_policy", "base_task",
}
BANNED_TEXT = ("rubric_gate", "rubric_credit", "test_inputs", "fault_injection")


def _keys(value):
    if isinstance(value, dict):
        for key, child in value.items():
            yield str(key)
            yield from _keys(child)
    elif isinstance(value, list):
        for child in value:
            yield from _keys(child)


def _manifests():
    loaded = [(path.stem, dr.load_task(path)) for path in TASKS]
    catalog = [(task["task_id"], task) for _, task in loaded]
    for name, task in loaded:
        public = api.public_task(task, catalog)
        yield name, task, public, ac.build_manifest(public, task, {"max_calls": 120})


def test_manifest_matches_public_task_for_every_task():
    count = 0
    for name, task, public, manifest in _manifests():
        count += 1
        assert manifest["contract_version"] == ac.CONTRACT_VERSION, name
        assert manifest["task"]["task_id"] == task["task_id"], name
        assert manifest["task"]["task_version"] == task.get("task_version"), name
        assert manifest["task"]["scenario"] == public["scenario"], name
        assert manifest["task"]["judges"] == public["judges"], name
        assert manifest["tools"] == public["tools"], name
        assert manifest["submission"]["artifact_tool"] == "write_report", name
        assert any(tool["name"] == "write_report" for tool in manifest["tools"]), name
        execution = task.get("execution") or {}
        expected_limits = {
            "max_calls": 120,
            "invoke_timeout_seconds": execution.get("invoke_timeout_seconds"),
            "platform_retry": execution.get("platform_retry", 0),
        }
        # ask 族把分页上限藏进口径：manifest 不能装没这回事，要在 limits.policy_bounds 明说。
        limits = dict(manifest["limits"])
        limits.pop("policy_bounds", None)
        assert limits == expected_limits, name
    assert count == len(TASKS) and count > 0


def test_hidden_page_ceiling_is_declared_without_leaking_its_value():
    """schema 没写 maximum 的题（ask 族）必须在 manifest 里明说「这条限制不在 schema 里」。"""
    declared = {}
    for path in TASKS:
        task = dr.load_task(path)
        public = api.public_task(task)
        manifest = ac.build_manifest(public, task, {"max_calls": 120})
        bounds = manifest["limits"].get("policy_bounds")
        if bounds:
            declared[task["task_id"]] = bounds
    assert set(declared) == {
        "ask-001-report-handover", "ask-002-return-handover", "ask-003-monthly-recon",
        "ask-004-duplicate-export", "ask-005-refund-line",
    }
    for task_id, bounds in declared.items():
        for bound in bounds:
            assert bound["parameter"] == "limit" and bound["declared_in_schema"] is False
            assert "ask_policy" in bound["note"]
    # 上限数值只留在任务定义里：manifest 里不出现 page_size_max 这个内部键。
    for name, _task, _public, manifest in _manifests():
        assert "page_size_max" not in json.dumps(manifest, ensure_ascii=False), name


def test_manifest_never_leaks_private_fields_or_token():
    for name, _task, _public, manifest in _manifests():
        leaked_keys = sorted(BANNED_KEYS & set(_keys(manifest)))
        assert not leaked_keys, f"{name} 泄露字段：{leaked_keys}"
        dumped = json.dumps(manifest, ensure_ascii=False)
        for marker in BANNED_TEXT:
            assert marker not in dumped, f"{name} 文本泄露：{marker}"
        # 令牌只能由客户端放在 Authorization 头里，不能出现在契约中。
        assert "/s/" not in dumped, f"{name} 契约里出现了带会话令牌的路径"
        assert "token=" not in dumped, f"{name} 契约里出现了查询串令牌"


def test_manifest_is_single_source_for_tools_and_limits():
    path = ROOT / "tasks" / "chn-001-return-review.yaml"
    task = dr.load_task(path)
    public = api.public_task(task)
    manifest = ac.build_manifest(public, task, {"max_calls": 40})
    assert manifest["task"]["task_id"] == "chn-001-return-review"
    assert manifest["limits"]["max_calls"] == 40
    names = [tool["name"] for tool in manifest["tools"]]
    assert "list_return_cases" in names and "get_return_detail" in names
    assert all(set(tool) == {"name", "description", "parameters"} for tool in manifest["tools"])
    # 每个参数对象只带公开 schema 字段，不夹带 mock 或内部实现。
    allowed_param_keys = {"name", "type", "required", "description", "minimum", "maximum"}
    for tool in manifest["tools"]:
        for param in tool["parameters"]:
            assert set(param) <= allowed_param_keys, (tool["name"], param)
