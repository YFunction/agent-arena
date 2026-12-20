"""外部 Agent 接入契约（v1）。

**唯一来源**是题目的任务定义与 `public_task` 的白名单输出：这里只做结构整理，
不另写一份题面/工具说明。契约面向"用户自己写的 Agent"——它读到题面与工具 schema 后，
用 Bearer 令牌调用 `/agent/tools/<name>`，产物通过题目要求的 `write_report` 工具提交，
全部调用由服务端账本记账，最后由本人在做题页确认交卷。

刻意不放进契约的东西：rubric_gate / rubric_credit / test_inputs / fault_injection /
mock 配置 / 期望答案。`tests/test_agent_contract.py` 对全库逐题检查泄露与一致性。
"""

from __future__ import annotations

CONTRACT_VERSION = "arena-agent-1"
ARTIFACT_TOOL = "write_report"

# 任务白名单里允许出现在 manifest 的题面字段：全部来自 `public_task`，
# 不直接摸原始 task 的评分/夹具/故障位。
MANIFEST_TASK_FIELDS = (
    "task_id",
    "task_version",
    "title",
    "domain",
    "scenario",
    "difficulty",
    "family_id",
    "primary_skill_id",
    "secondary_skill_ids",
    "levels_total",
    "judges",
)


def build_manifest(public_task: dict, task: dict, session: dict) -> dict:
    """由同一份题目定义与已过白名单的 public_task 生成接入契约。"""
    tools = [
        {
            "name": tool.get("name"),
            "description": tool.get("description"),
            "parameters": [dict(param) for param in tool.get("parameters") or []],
        }
        for tool in public_task.get("tools") or []
    ]
    execution = task.get("execution") or {}
    requirements = task.get("submission_requirements") or {}
    return {
        "contract_version": CONTRACT_VERSION,
        "task": {key: public_task.get(key) for key in MANIFEST_TASK_FIELDS},
        "tools": tools,
        "limits": {
            "max_calls": int(session.get("max_calls") or 0),
            "invoke_timeout_seconds": execution.get("invoke_timeout_seconds"),
            "platform_retry": execution.get("platform_retry", 0),
        },
        "submission": {
            "requires_process": bool(requirements.get("requires_process")),
            "artifact_tool": ARTIFACT_TOOL if any(
                tool["name"] == ARTIFACT_TOOL for tool in tools
            ) else None,
            "artifact_note": (
                "产物通过该工具的 content 参数提交，path 按题面要求；"
                "服务端随调用账本记录产物并计算 sha256。"
            ),
            "confirm": "产物写完后由本人在浏览器做题页点「交卷」，Agent 不应自行结束正式测试。",
        },
        "protocol": {
            "auth": "Authorization: Bearer <会话令牌>",
            "manifest": "/agent/manifest",
            "tools": "/agent/tools/{name}",
            "status": "/agent/status",
            "tools_method": "POST",
            "content_type": "application/json",
            "non_2xx": "工具返回非 2xx 时原样返回状态码与响应体，平台不自动重试。",
            "ledger": "每次工具调用先落库再返回；call_index 由服务端从 1 连续编号。",
            "token_scope": "一条会话令牌只能用于本条会话；放在 Authorization 头，不放进 URL。",
        },
    }
