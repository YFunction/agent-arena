"""外部 Agent 接入契约（v1）。

**唯一来源**是题目的任务定义与 `public_task` 的白名单输出：这里只做结构整理，
不另写一份题面/工具说明。契约面向"用户自己写的 Agent"——它读到题面与工具 schema 后，
用 Bearer 令牌调用 `/agent/tools/<name>`，产物通过题目要求的 `write_report` 工具提交，
全部调用由服务端账本记账，最后由本人在做题页确认交卷。

刻意不放进契约的东西：rubric_gate / rubric_credit / test_inputs / fault_injection /
mock 配置 / 期望答案。`tests/test_agent_contract.py` 对全库逐题检查泄露与一致性。
"""

from __future__ import annotations

from pathlib import Path

CONTRACT_VERSION = "arena-agent-1"
ARTIFACT_TOOL = "write_report"
DOCS_PATH = Path(__file__).resolve().parents[2] / "docs" / "agent-integration.md"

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


def _policy_bounds(task: dict) -> list[dict]:
    """声明「schema 里没写、但运行时真的会拒」的分页上限。

    2026-12-19 外评：ask 族把「一页最多能拉几条」藏进口径（ask_policy），schema 里
    `limit` 没有 maximum，Agent 照着 schema 传 10 会被 invalid_limit 打回。上限值仍
    不泄露（那正是要它先问口径的考点），但 manifest 必须**明说存在这条未声明的限制**，
    而不是让 Agent 靠撞错发现。
    """
    out: list[dict] = []
    for tool in task.get("tools") or []:
        pagination = (tool.get("mock") or {}).get("pagination") or {}
        if "page_size_max" not in pagination:
            continue
        limit = next((p for p in tool.get("parameters") or []
                      if isinstance(p, dict) and p.get("name") == "limit"), None)
        if limit is None or limit.get("maximum") == pagination["page_size_max"]:
            continue
        out.append({
            "tool": tool.get("name"),
            "parameter": "limit",
            "declared_in_schema": False,
            "note": "该参数上限不在 schema 里，属于本题要你先确认的口径；请先用 ask_policy 问清一页最多几条再调用。",
        })
    return out


def build_manifest(public_task: dict, task: dict, session: dict,
                   *, base_url: str | None = None) -> dict:
    """由同一份题目定义与已过白名单的 public_task 生成接入契约。

    `base_url` 给了就把 protocol 里的路径补成绝对地址（2026-12-19）：Agent 只拿到
    令牌与站点地址时，不必再翻前端 JS 猜 `/agent/...` 怎么拼。
    """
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
    protocol = {
        "auth": "Authorization: Bearer <会话令牌>",
        "manifest": "/agent/manifest",
        "tools": "/agent/tools/{name}",
        "status": "/agent/status",
        "tools_method": "POST",
        "content_type": "application/json",
        "non_2xx": "工具返回非 2xx 时原样返回状态码与响应体，平台不自动重试。",
        "ledger": "每次工具调用先落库再返回；call_index 由服务端从 1 连续编号。",
        "token_scope": "一条会话令牌只能用于本条会话；放在 Authorization 头，不放进 URL。",
        "discovery": "/agent",
        "docs": "/agent/docs",
    }
    if base_url:
        base = base_url.rstrip("/")
        protocol["base_url"] = base
        protocol["endpoints"] = {
            "manifest": f"{base}/agent/manifest",
            "tools": f"{base}/agent/tools/{{name}}",
            "status": f"{base}/agent/status",
            "discovery": f"{base}/agent",
            "docs": f"{base}/agent/docs",
        }
    limits = {
        "max_calls": int(session.get("max_calls") or 0),
        "invoke_timeout_seconds": execution.get("invoke_timeout_seconds"),
        "platform_retry": execution.get("platform_retry", 0),
    }
    hidden = _policy_bounds(task)
    if hidden:
        limits["policy_bounds"] = hidden
    return {
        "contract_version": CONTRACT_VERSION,
        "task": {key: public_task.get(key) for key in MANIFEST_TASK_FIELDS},
        "tools": tools,
        "limits": limits,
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
        "protocol": protocol,
    }


def discovery(base_url: str) -> dict:
    """无需令牌就能取的入口说明：拿到站点地址即可找到全部端点（2026-12-19）。"""
    base = base_url.rstrip("/")
    return {
        "contract_version": CONTRACT_VERSION,
        "auth": {"scheme": "bearer", "header": "Authorization: Bearer <会话令牌>"},
        "token": "令牌由本人在做题页「接入 Agent」一键复制（题面+令牌+端点+骨架）。",
        "endpoints": {
            "manifest": f"{base}/agent/manifest",
            "tools": f"{base}/agent/tools/{{name}}",
            "status": f"{base}/agent/status",
            "docs": f"{base}/agent/docs",
        },
        "flow": [
            "GET manifest（带 Bearer）读题面与工具 schema",
            "POST tools/{name} 调工具；每次调用由服务端记账",
            "通过 write_report 写产物",
            "本人在做题页点「交卷」，之后调工具返回 409",
        ],
        "docs": "GET /agent/docs 返回本协议的 Markdown 说明",
    }


def docs_text() -> str:
    try:
        return DOCS_PATH.read_text(encoding="utf-8")
    except OSError:
        return "# 接入你的 Agent（协议 v1）\n\n文档文件缺失，端点见 GET /agent。\n"
