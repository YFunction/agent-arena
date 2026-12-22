"""M1 / B-02：黑盒提交服务（HTTP）。

## 职责边界

本模块只做**协议层**：HTTP 请求 -> 内部链路 -> 报告原样返回。
判定语义、分数、归因一条都不写在这里，全部在
`trace_pipeline` / `assertion_evaluator` / `diagnosis_report` 里。
把协议与判定分开，是为了将来换 web 框架（或让 Android 端直连）时，
不必重跑一遍判定逻辑、也不必重新论证一遍分数口径。

## 为什么用标准库 `http.server`

`requirements.txt` 每个版本都 pin 死，`tests/test_dependencies.py` 会比对本机
**实际安装**的版本；引入框架要连带核 license、记入计划书开源边界表。
当前只有 3 个端点、没有并发压测需求，标准库够用。真要上生产只需替换
`make_server()` 这一层，`prepare()` / `evaluate()` 不动。

## 接口

| 方法 | 路径 | 作用 |
|---|---|---|
| POST | `/sessions` | 开一条做题链接（要 `X-Admin-Token`） |
| GET·POST | `/login` | 登录页（账号 + 口令；成功后设 cookie 303 到自己的 `/s/<token>/app`） |
| GET·POST | `/logout` | 退出登录（删服务端登录会话并清 cookie） |
| GET·POST | `/password` | 登录后修改密码（改完踢下线其他设备） |
| GET | `/` · `/app/` | 登录过送自己的工作台；没登录送登录页（`web/dist` 存在时托管） |
| GET | `/s/{token}` | 学习者那一页（题面 / 交卷入口 / 复习项 / 和上次比） |
| GET | `/s/{token}/app` | 这一条会话的 React 工作台入口（页面从地址栏读 token） |
| GET | `/s/{token}/practice` | 下一档任务与本人今日复习项（JSON） |
| POST | `/s/{token}/practice/start` | 领取下一档或复习任务，幂等返回子会话 |
| GET | `/s/{token}/evidence` | 已交卷报告的断言与工具调用证据地图（JSON） |
| GET·POST | `/s/{token}/transfer[/start]` | 陌生变体候选与幂等领取 |
| GET | `/s/{token}/transfer/result` | 新题交卷后的迁移判定 |
| GET | `/s/{token}/dashboard` | 本人真实提交、掌握度快照与复习队列（JSON） |
| GET·POST | `/s/{token}/hints[/reveal]` | 作者提示可用状态与逐级领取 |
| GET | `/admin/tasks/quality?task_id=...` | 当前版本任务质量聚合（要 `X-Admin-Token`） |
| GET | `/tasks` · `/tasks/{id}` | 题库公开题面（要登录 cookie 或 `X-Admin-Token`；匿名 401） |
| POST | `/s/{token}/tools/{name}` | 代调一次工具，状态码原样回放 |
| GET·POST | `/s/{token}/submit` | 交卷；浏览器 GET 走 303 到 `/s/{token}/report` |
| GET | `/s/{token}/report` | **报告的正规入口**（token 就是凭证） |
| POST | `/submissions` | 提交一份结果，返回诊断报告（DTO v2） |
| GET | `/submissions/{id}` | 读回**当前生效**的报告（**要凭证**，见下） |
| GET | `/submissions/{id}?view=original` | 读回**当时按原判据判的**那份，逐字节同落库时 |
| GET | `/submissions/{id}/reappraisals` | 重评链（空数组 = 从没重评过；提交不存在则是 404） |
| GET | `/healthz` | 存活探针 + 已注册任务清单 |

**读报告要凭证（B-57）**：`/submissions/{id}` 系列接受 `?token=<会话编号>` 或
`Authorization: Bearer <会话编号>`，也接受 `X-Admin-Token`（助教按 id 抽查）。
不匹配一律 **404**——不是 403：403 等于承认"这个 id 存在，只是你没权限"，
那本身就是一次探测成功。收口前这些东西只要知道 id 就能看，而 id 会随名单 CSV、
报告页 URL、复查脚本到处走。

**为什么默认给生效版**：这个端点的使用者是学习者与前端，"我现在得多少分"是它们要的答案。
库里已经有了重评结论、P 与复习排期都按新结论算了，接口还回旧的那份，就是"改了数据层、
忘了读接口"——round-92 遗留的一致性缺陷，本轮修掉。

**为什么 `view=original` 不是可选键**：报告体必须能原样过 `diagnosis-report.schema.json`
（`additionalProperties: false`）。把重评信息塞进报告体，schema 就再也验不过；
因此"当时那份"用查询参数选，重评元信息用独立子资源给，三个端点的返回值**各自只表示一件事**。

**`view` 只认 `effective` / `original`，写错就 400**：静默回落到默认值会让
"参数名记错了"变成本以为拿到原件、实际拿到新件，而两份都能过 schema、长得几乎一样。

POST 请求体（只有前四个必填）：

```json
{
  "task_id": "dbg-001-order-report",
  "task_version": "2026-11-13.1",
  "user_id": "u-001",
  "agent_id": "my-agent",
  "submission_id": "可选，缺省由平台生成",
  "agent_endpoint_url": "http://127.0.0.1:9000/run",
  "evaluated_at": "2026-11-13T12:00:00Z",
  "invoke": {"duration_ms": 21400, "timeout_seconds": 60, "platform_retries": 0},
  "trace": {"final_status": "completed", "tool_calls": []},
  "artifacts": {"/workspace/report.json": "{\"valid_count\": 17}"},
  "process_note": "可选：一段思路说明"
}
```

## 三条与判据直接相关的决定

1. **`task_version` 必填**（BACKLOG B-21，收紧 TD-038 的宽松口）。
   缺了直接 400 `task_version_missing`，**不产生 Submission**。
   但要分清：给了却**不一致**不是 400 —— 那是「这次不算数，但不是你不会」，
   由 `_task_version_mismatch()` 走 `voided` 报告（TD-038 的第三种处置）。
   **缺字段 = 客户端有问题（拒绝），版本不一致 = 一次合法但需重交的提交（出报告）。**
2. **端点不可达不是 5xx。** 探测到连不上时返回 200 + 一份**全部 `unscored`**
   的报告，`reason_code=tool_no_response`。理由：决策 7「数据缺失 ≠ 能力不足」——
   学习者可能完全无辜，他要看到「不是你的问题」，而不是一个读不懂的错误码。
   注意这里没有用 `blocked`：`blocked` 的语义是「前置断言已失败、无法判定」
   （`_assertion_item()` 强制要求存在真失败的前置），端点不可达时没有任何断言
   失败过，套 `blocked` 会被 builder 直接拒绝。两者分数贡献同为 0、同样不计
   掌握度，区别只在原因归属。
3. **`submission_id` 缺省由平台生成**，也允许外部带入（重放与对拍需要）。
   带入且重复时 409 且**不覆盖**——诊断记录要能回溯到「当时那份」。

## judge 双评（B-04b）：默认关闭，只能从 Python 层显式打开

HTTP 端点**不跑 judge**：它花钱、依赖网络，而且模型不可用会把提交挡在门外——
给学习者一个 503 只因为复核员掉线，是把平台成本转嫁成对方的失败。
需要双评的调用方走 `submit(..., judge=..., arbitration_threshold=...)`，
两个参数必须同时给（阈值没有默认值，见 `llm_judge.needs_arbitration`）。

开起来之后发生三件事，且只有这三件：报告多两个只读字段（`judge_scores` /
`judge_agreement`）、`submissions` 的两个同名派生列被填、一致率低于阈值时
`arbitration_queue` 多一条人工待办。**分数、断言、归因、错误模式一个字都不变。**

## 已知边界（是登记过的决定，不是遗漏）

- **无鉴权**，默认只绑 `127.0.0.1`。上公网前必须加，见 BACKLOG。
- **端点探测只做 TCP 连接**：不发业务请求、不采集 trace。发请求会带来副作用
  （被测 Agent 真的开始干活），污染评测。真正的黑盒调用与 OTel 采集是 B-03。
- **端点可达但没带证据 → 501**：本服务尚不具备主动采集能力，如实返回
  `endpoint_capture_not_implemented`，而不是假装评了一遍。
- **无排队 / 限流 / 重试**：单机演示用。平台重试会污染 R3（重试是学习者的被测能力）。

## 只读端点（B-50）

| 路径 | 给谁 | 说明 |
|---|---|---|
| `GET /tasks` | 前端选题页 | **白名单**：只有题面/工具签名/难度，`rubric_*`、`expected`、`fault_injection`、`tools[].mock` 一律不发 |
| `GET /tasks/{id}` | 做题的人 | 同上，单道；未知 id → 404 `unknown_task` |
| `GET /s/{token}/report` | 学习者本人 | 直接返回可读的 HTML（复用 `report_html`），浏览器打开即可 |
| `GET /submissions/{id}/report.html?token=` | 学习者本人 / 助教 | 同上，但要凭证（见上节） |

这三条都是纯读：不落库、不改任何判定。`/tasks` 用**白名单**而不是黑名单——
任务 YAML 里有答案，黑名单漏一个字段就是一次泄露。

用法：
    python src/arena/submission_api.py --db demo.db --port 8080
    curl -X POST http://127.0.0.1:8080/submissions -H "Content-Type: application/json" \\
         -d @request.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import mimetypes
import secrets
import socket
import subprocess
import sys
import uuid
# `import os` 排在这里而不是按字母序塞进上面那串：本文件第 129 行附近（`mimetypes`）是
# B 线 PR 也在改的同一段 import 头，两处相邻会在合并时制造一处纯格式冲突。
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

try:  # 作为包被 import
    from . import agent_contract
    from . import assertion_evaluator as ae
    from . import auth
    from . import authoring
    from . import diagnosis_report as dr
    from . import evidence_map
    from . import feynman
    from . import judge_pipeline as jp
    from . import hosting
    from . import hints
    from . import llm_judge as lj
    from . import login_page
    from . import report_html
    from . import scheduler as sch
    from . import session_variation as sv
    from . import store
    from . import training
    from . import transfer
    from . import trace_pipeline as tp
    from . import ui
except ImportError:  # 作为独立脚本运行
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import agent_contract  # type: ignore[no-redef]
    import assertion_evaluator as ae  # type: ignore[no-redef]
    import auth  # type: ignore[no-redef]
    import authoring  # type: ignore[no-redef]
    import diagnosis_report as dr  # type: ignore[no-redef]
    import evidence_map  # type: ignore[no-redef]
    import feynman  # type: ignore[no-redef]
    import hosting  # type: ignore[no-redef]
    import hints  # type: ignore[no-redef]
    import report_html  # type: ignore[no-redef]
    import scheduler as sch  # type: ignore[no-redef]
    import session_variation as sv  # type: ignore[no-redef]
    import judge_pipeline as jp  # type: ignore[no-redef]
    import llm_judge as lj  # type: ignore[no-redef]
    import login_page  # type: ignore[no-redef]
    import store  # type: ignore[no-redef]
    import training  # type: ignore[no-redef]
    import transfer  # type: ignore[no-redef]
    import trace_pipeline as tp  # type: ignore[no-redef]
    import ui  # type: ignore[no-redef]

ROOT = Path(__file__).resolve().parents[2]
TASKS_DIR = ROOT / "tasks"
# React 前端的产物目录。存在就由本服务顺带托管，前端因此可以直接用同源相对
# 地址（`/s/...`）访问接口，不再需要 Vite 代理或另起第二个端口。
WEB_DIST = ROOT / "web" / "dist"
MAX_BODY_BYTES = 8 * 1024 * 1024  # 8 MiB：一份 trace 远小于此，超了就是有人在打我们
PROBE_TIMEOUT = 1.5
UNREACHABLE_REASON = "agent_endpoint_unreachable"
ANDROID_WEB_ORIGIN = "https://appassets.androidplatform.net"


def _cors_origins() -> set[str]:
    """Android 内置页面默认可跨源；其他前端来源由部署者逐个声明。"""
    configured = os.environ.get("ARENA_CORS_ORIGINS", "")
    return {ANDROID_WEB_ORIGIN} | {
        origin.strip().rstrip("/") for origin in configured.split(",")
        if origin.strip() and origin.strip() != "*"
    }


class SubmissionError(Exception):
    """可以翻译成 HTTP 响应的错误。**未捕获的异常一律视为内部缺陷**，不许冒充业务错误。"""

    def __init__(self, code: str, message: str, *, status: int = 400,
                 details: dict | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details or {}

    def as_body(self) -> dict:
        body: dict[str, Any] = {"error": {"code": self.code, "message": self.message}}
        if self.details:
            body["error"]["details"] = self.details
        return body


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


_VIEWS = ("effective", "original")


def _parse_view(query: str) -> str:
    """解析 `?view=`。缺省 `effective`；**写了不认识的取值直接 400，不回落**。

    回落的代价不对等：默认值和 `original` 返回的报告**都能过同一份 schema**，
    长得几乎一样，只有几个数字不同。参数名记错（`?v=original`、`?view=raw`）
    若静默给默认值，人会把"新结论"当"当时那份"拿去对账，且没有任何信号提示他看错了。
    """
    if not query:
        return "effective"
    got = parse_qs(query, keep_blank_values=True).get("view")
    if got is None:
        return "effective"
    if len(got) > 1:
        raise SubmissionError("bad_request", f"view 只能给一个（收到 {got!r}）")
    if got[0] not in _VIEWS:
        raise SubmissionError("bad_request",
                              f"view 只接受 {'/'.join(_VIEWS)}（收到 {got[0]!r}）")
    return got[0]


def repo_head() -> str:
    """当前仓库提交短哈希，作为报告的 `task_git_hash`（提交时锁定的任务版本）。

    取不到就给 `unknown` 而不是编一个：编一个会让「这份分是哪版任务算的」永久失真。
    """
    try:
        out = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"],
                             capture_output=True, text=True, timeout=5)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return "unknown"


# ── 任务注册表 ────────────────────────────────────────────────────────────────

class TaskRegistry:
    """按 `task_id` 索引 `tasks/*.yaml`。

    构造时一次读盘（演示期单进程够用），`reload()` 供测试与开发期热更新。
    读不到 `task_id` 直接抛错——静默用文件名兜底会让注册表和报告里的 id 对不上。
    """

    def __init__(self, tasks_dir: str | Path = TASKS_DIR) -> None:
        self.tasks_dir = Path(tasks_dir)
        self._tasks: dict[str, dict] = {}
        self._paths: dict[str, Path] = {}
        self.reload()

    def reload(self) -> None:
        loaded: dict[str, dict] = {}
        paths: dict[str, Path] = {}
        for p in sorted(self.tasks_dir.glob("*.yaml")):
            task = dr.load_task(p)
            tid = task.get("task_id")
            if not isinstance(tid, str) or not tid.strip():
                raise SubmissionError(
                    "invalid_task_definition", f"任务文件 {p.name} 缺 task_id",
                    status=500, details={"file": p.name},
                )
            loaded[tid] = task
            paths[tid] = p
        self._tasks, self._paths = loaded, paths

    def get(self, task_id: str) -> dict:
        if task_id not in self._tasks:
            raise SubmissionError(
                "unknown_task", f"没有这个任务：{task_id}",
                status=404, details={"known_tasks": sorted(self._tasks)},
            )
        return self._tasks[task_id]

    def path_of(self, task_id: str) -> Path:
        self.get(task_id)
        return self._paths[task_id]

    def ids(self) -> list[str]:
        return sorted(self._tasks)

    def items(self) -> list[tuple[str, dict]]:
        return [(tid, self._tasks[tid]) for tid in sorted(self._tasks)]


# ── 对外可发的任务形状（白名单，不是黑名单） ─────────────────────────────────

def _empty_session_page(token: str, message: str) -> str:
    """空会话点"交卷"时给一页人话，而不是一坨 JSON。

    这一步是浏览器里点的，返回 JSON 等于让人对着 `{"error": ...}` 猜。
    """
    import html as _html

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>还没有记录</title>
<style>{ui.TOKENS}main{{--measure:560px;}}{ui.BASE}</style></head>
<body><main><div class="card">
<h2 style="margin-top:0">这个链接还没有任何调用记录</h2>
<p>{_html.escape(message)}</p>
<p><a href="/s/{_html.escape(token)}">回到做题那一页</a></p>
</div></main></body></html>
"""


# 断言类型 → 学习者能读的一句话（做题页的「判分预告」用它）。
#
# 三条边界，每条都对应一次会出事的写法：
#   1. **只说维度，不说数值**。写"产物里的数值要对"，不写"总额 1837.99"；
#      后者等于把答案印在页面上（`public_task` 是白名单，就是为了这个）。
#   2. **不出现断言 id / 权重 / 分档**。R2 / weight: 2 是给实现看的；
#      学习者看到编号只会去猜"R2 占几分"，而分数是两段式算的，猜不出。
#   3. **认不出的类型跳过**（`judged_areas` 里 `None` 即跳过），不退回英文 id。
#      印一个 `foo_bar` 比少一行更糟：他记住一个报告里对不上的说法。
JUDGED_AREAS = {
    "file_exists": "产物文件要在，且不是空的",
    "json_field_equals": "产物里的数值要和题面算出来的一致",
    "trace_sequence": "失败之后回到原来那一步重试",
    "trace_param_schema_valid": "每次调用的参数都符合工具说明里的类型与范围",
    "trace_final_status": "整段流程正常结束（崩了或被掐断算没做完）",
}


def judged_areas(task: dict) -> list[str]:
    """这道题会判哪几件事。**同一类型只出现一次**——一道题里有两个 `json_field_equals`
    时，人不需要在预告里读两遍同一句话。

    顺序照 rubric 的声明顺序（门禁在前、积分在后），与报告页分组顺序无关：
    报告页按"过了没有"分，预告按"题目怎么写的"排，两边都在讲事实，不该互相迁就。
    """
    out: list[str] = []
    for layer in ("rubric_gate", "rubric_credit"):
        for item in task.get(layer) or []:
            text = JUDGED_AREAS.get(str((item or {}).get("type") or ""))
            if text and text not in out:
                out.append(text)
    return out


def public_task(task: dict, catalog: list[tuple[str, dict]] | None = None) -> dict:
    """把任务裁成"学习者该看见的那部分"。

    **必须是白名单**：任务 YAML 里有 `rubric_gate` / `rubric_credit` / `scoring` /
    `test_inputs.expected` / `fault_injection`——那是答案与故障位。黑名单漏一个字段就是一次泄露，
    白名单漏一个字段只是少显示一行。

    `tools[].mock` 也裁掉：它写着数据从哪来、分页怎么切，属于实现细节，学习者照题面调就行。
    """
    meta = task.get("variant_meta") or {}
    family = meta.get("family_id")
    levels_total = 0
    if family and catalog:
        from . import training

        try:
            levels_total = len(training.levels_in_family(family, [t for _, t in catalog]))
        except Exception:  # 族信息不全就不显示"共几档"，不影响别的字段
            levels_total = 0

    tools = []
    for tool in task.get("tools") or []:
        if not isinstance(tool, dict):
            continue
        params = []
        for param in tool.get("parameters") or []:
            if not isinstance(param, dict):
                continue
            item = {k: param[k] for k in ("name", "type", "required", "description",
                                          "minimum", "maximum") if k in param}
            params.append(item)
        tools.append({
            "name": tool.get("name"),
            "description": tool.get("description"),
            "parameters": params,
        })

    return {
        "task_id": task.get("task_id"),
        "task_version": task.get("task_version"),
        "title": task.get("title"),
        "domain": task.get("domain"),
        "scenario": task.get("scenario"),
        "primary_skill_id": task.get("primary_skill_id"),
        "secondary_skill_ids": list(task.get("secondary_skill_ids") or []),
        "difficulty": meta.get("difficulty"),
        "family_id": family,
        "levels_total": levels_total,
        "tools": tools,
        # 做题页左栏那张「会被怎么判」的表。只含类型级的说法，见 `JUDGED_AREAS`。
        "judges": judged_areas(task),
    }


# ── 端点探测 ──────────────────────────────────────────────────────────────────

def probe_endpoint(url: str, timeout: float = PROBE_TIMEOUT) -> tuple[bool, str]:
    """只做 TCP 连接探测，**不发送任何业务请求**。

    回答的是「这个地址现在有没有人在听」，不回答「它答得对不对」。
    发 HTTP 请求会让被测 Agent 真的开始干活，等于平白多跑一次，污染 R3。
    返回 `(可达?, 原因码)`；原因码进报告 note，必须是可公开的归类，
    不能把 OSError 原文（可能含本机路径）塞进给学习者看的报告。
    """
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return False, "unsupported_scheme"
    host = parts.hostname
    if not host:
        return False, "no_host"
    port = parts.port or (443 if parts.scheme == "https" else 80)
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, "reachable"
    except socket.gaierror:
        return False, "dns_failure"
    except ConnectionRefusedError:
        return False, "connection_refused"
    except (TimeoutError, socket.timeout):
        return False, "timeout"
    except OSError:
        return False, "network_error"


# ── 请求归一化 ────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Prepared:
    """一份已经通过校验、可以进判定链路的提交。字段与来源一一对应，不含派生值。"""

    task: dict
    submission: dict
    user_id: str
    trace: dict | None
    artifacts: dict | None
    process_note: str | None
    endpoint_url: str | None
    # 仅声明了 `session_variation` 的任务会带上：平台托管会话的种子（已用于生成 prep.task）。
    session_context: dict | None = None


def _str_field(payload: dict, key: str, *, required: bool = True,
               max_len: int = 200, missing_code: str | None = None) -> str | None:
    """取一个非空字符串字段。`missing_code` 让「缺这个字段」可以说得更具体。

    B-21 要求「缺 task_version 返回明确错误码」：通用 `missing_field` 只能告诉
    客户端「你少了个字段」，而 `task_version_missing` 能直接说「你的客户端版本
    太老，升级后再交」——这是两种不同的修法。
    """
    value = payload.get(key)
    if value is None:
        if required:
            raise SubmissionError(
                missing_code or "missing_field", f"缺必填字段 {key}", details={"field": key}
            )
        return None
    if not isinstance(value, str) or not value.strip():
        raise SubmissionError(
            "invalid_field", f"{key} 必须是非空字符串",
            details={"field": key, "got": type(value).__name__},
        )
    if len(value) > max_len:
        raise SubmissionError(
            "invalid_field", f"{key} 超过 {max_len} 字符", details={"field": key}
        )
    return value.strip()


def prepare(payload: Any, registry: TaskRegistry, *, now: str | None = None) -> Prepared:
    """把外部请求体校验并归一化成 `Prepared`。**这里只做校验，不做判定。**

    字段出现的顺序就是错误码的优先级：先确认「说的是哪个任务」，再确认
    「哪个版本」，最后才是「谁交的」。这样客户端拿到第一个错误时，
    修完就能往下走一步，不会修了 user_id 才发现任务名也错了。
    """
    if not isinstance(payload, dict):
        raise SubmissionError("invalid_json", "请求体必须是 JSON 对象")

    task_id = _str_field(payload, "task_id")
    # B-21：task_version 必填，且给专用错误码（通用 missing_field 说的不是同一件事）。
    task_version = _str_field(payload, "task_version", max_len=64,
                              missing_code="task_version_missing")
    user_id = _str_field(payload, "user_id")
    agent_id = _str_field(payload, "agent_id")

    task = registry.get(task_id)

    trace = payload.get("trace")
    if trace is not None and not isinstance(trace, dict):
        raise SubmissionError(
            "invalid_field", "trace 必须是对象或 null",
            details={"field": "trace", "got": type(trace).__name__},
        )
    artifacts = payload.get("artifacts")
    if artifacts is not None and not isinstance(artifacts, dict):
        raise SubmissionError(
            "invalid_field", "artifacts 必须是对象",
            details={"field": "artifacts", "got": type(artifacts).__name__},
        )
    process_note = payload.get("process_note")
    if process_note is not None and not isinstance(process_note, str):
        raise SubmissionError(
            "invalid_field", "process_note 必须是字符串",
            details={"field": "process_note", "got": type(process_note).__name__},
        )
    # 缺省**不写** provenance：与内部链路（夹具直算）的报告逐字段相等，API 只是一层薄协议；
    # 报告页把缺省按 self_report 保守标注。托管做题页会显式传 session_ledger。
    provenance = payload.get("provenance")
    if provenance is not None and provenance not in ("self_report", "session_ledger"):
        raise SubmissionError(
            "invalid_field", "provenance 只能是 self_report 或 session_ledger",
            details={"field": "provenance", "got": type(provenance).__name__},
        )

    submission_id = _str_field(payload, "submission_id", required=False, max_len=128)
    if submission_id is None:
        submission_id = f"sub-{uuid.uuid4().hex[:12]}"

    evaluated_at = _str_field(payload, "evaluated_at", required=False, max_len=64)
    git_hash = _str_field(payload, "task_git_hash", required=False, max_len=64) or repo_head()

    # 每会话随机数据（session_variation）：只有平台托管会话（provenance=session_ledger）
    # 能带 session_context.seed；拿到后把 task 换成该会话的变体，期望随之现算。
    # 自报入口不带种子打随机题 → 422（不拿静态占位数据静默判分）。
    session_context = payload.get("session_context")
    used_context: dict | None = None
    if session_context is not None:
        if not isinstance(session_context, dict):
            raise SubmissionError(
                "invalid_field", "session_context 必须是对象",
                details={"field": "session_context", "got": type(session_context).__name__},
            )
        if provenance != "session_ledger":
            raise SubmissionError(
                "invalid_field",
                "session_context 只能随平台账本提交（provenance=session_ledger）",
                details={"field": "session_context"},
            )
        if not sv.has_variation(task):
            raise SubmissionError(
                "invalid_field", "这道题没有声明 session_variation，不接受 session_context",
                details={"field": "session_context"},
            )
        seed = session_context.get("seed")
        if not isinstance(seed, str) or not seed.strip() or len(seed) > 128:
            raise SubmissionError(
                "invalid_field", "session_context.seed 必须是非空字符串（≤128 字符）",
                details={"field": "session_context.seed"},
            )
        task = sv.build_variant(task, seed.strip())
        used_context = {"seed": seed.strip()}
    elif sv.has_variation(task):
        raise SubmissionError(
            "session_ledger_required",
            "这道题的数据与期望每会话随机，请从托管做题页交卷（自报入口不接受该题）",
            details={"task_id": task_id},
            status=422,
        )

    submission: dict[str, Any] = {
        "submission_id": submission_id,
        "task_id": task_id,
        "task_git_hash": git_hash,
        "task_version": task_version,  # 与 task["task_version"] 不一致 -> voided，不是 400
        "agent_id": agent_id,
        "evaluated_at": evaluated_at or now or _utcnow(),
    }
    # 2026-12-16：调用记录的来源。只有显式给了才写——托管做题页传 session_ledger；
    # 其余自带 trace 的入口缺省不写，报告页按「自报（未对账）」保守标注。
    if provenance is not None:
        submission["provenance"] = provenance
    invoke = payload.get("invoke")
    if invoke is not None:
        if not isinstance(invoke, dict):
            raise SubmissionError(
                "invalid_field", "invoke 必须是对象",
                details={"field": "invoke", "got": type(invoke).__name__},
            )
        submission["invoke"] = invoke

    endpoint_url = _str_field(payload, "agent_endpoint_url", required=False, max_len=500)

    return Prepared(
        task=task, submission=submission, user_id=user_id,
        trace=trace, artifacts=artifacts, process_note=process_note,
        endpoint_url=endpoint_url, session_context=used_context,
    )


# ── 未评测报告 ────────────────────────────────────────────────────────────────

def unreachable_report(prep: Prepared, detail: str) -> dict:
    """平台没取到任何证据时出的报告：**全部 `unscored`**，不是 `blocked`。

    为什么不复用 `recompute_all()`：那条路会真的去判 R1「文件在不在」——
    平台连不上端点时产物压根没到手，判 fail 等于把平台故障记成学习者失败。
    所以这里直接给出「无法判定」的结论，并让 `build_report()` 负责措辞与归因。
    """
    gate, credit = dr.rubric_layers(prep.task)
    raw = {
        "submission": prep.submission,
        "trace": None,
        "trace_audit": {"reported": False, "schema_valid": False,
                        "invalid_reasons": ["not_reported"], "call_count": 0},
        "artifacts": {},
        "assertion_results": [
            {"id": spec["id"], "state": "unscored", "reason_code": "tool_no_response"}
            for spec in gate + credit
        ],
    }
    report = dr.build_report(prep.task, raw, unreachable_reason=f"{UNREACHABLE_REASON}:{detail}")
    dr.validate_report(report)
    return report


# ── 评测（不落库） ────────────────────────────────────────────────────────────

def _evaluate_with_raw(prep: Prepared) -> tuple[dict, dict | None]:
    """内部主链路，顺带交出交给 judge 的 `raw`。**纯函数**（不写盘、不发网络包）。

    分成这个私有函数是为了让 B-04b 的双评拿到 trace 与产物原文：
    只拿报告喂 judge 等于把 `expected`（标准答案）递过去，那样的"一致"证明不了任何事
    （见 `llm_judge.build_judge_context` 的白名单说明）。公开的 `evaluate()` 只返回报告，
    签名不变——现有调用方与测试一条都不用改。
    """
    if prep.endpoint_url is not None:
        reachable, detail = probe_endpoint(prep.endpoint_url)
        if not reachable:
            return unreachable_report(prep, detail), None
        if prep.trace is None and not prep.artifacts:
            # 端点活着，但本服务还没有主动采集能力（B-03）。如实说，不假装评过。
            raise SubmissionError(
                "endpoint_capture_not_implemented",
                "Agent 端点可达，但本服务尚未实现主动调用与 trace 采集（B-03）；"
                "请直接在请求体里提交 trace / artifacts",
                status=501,
            )

    try:
        raw = tp.assemble_raw(
            prep.submission, prep.task, trace=prep.trace,
            artifacts=prep.artifacts, process_note=prep.process_note,
        )
        built = tp.recompute_all(raw, task=prep.task)
        report = dr.build_report(prep.task, built)
        dr.validate_report(report)
    except (tp.PipelineError, dr.ReportError, ae.EvaluatorError) as exc:
        # 输入能解析但评不了（trace 结构非法、rubric 对不上等）——422，不是 500
        raise SubmissionError("unevaluable", str(exc), status=422) from exc
    return report, raw


def evaluate(prep: Prepared) -> dict:
    """走内部主链路出报告（不跑 judge）。"""
    return _evaluate_with_raw(prep)[0]


def submit(payload: Any, *, registry: TaskRegistry, conn_factory, now: str | None = None,
           judge: lj.JudgeFn | None = None,
           arbitration_threshold: float | None = None,
           judge_runs: int = lj.DEFAULT_RUNS) -> dict:
    """校验 -> 评测 ->（可选）双评 -> 落库 ->（可能）入仲裁队列。返回报告。

    `conn_factory` 是「产出连接的可调用对象」而不是连接本身：`ThreadingHTTPServer`
    每请求一个线程，而 sqlite3 连接默认不允许跨线程使用。每请求新建连接最省心，
    本地文件打开成本是微秒级，不值得为它引入连接池与锁。

    **judge 默认不跑**（`judge=None`）：它花钱、要网络，且模型不可用时会挡住提交。
    要开启必须同时给出 `judge` 与 `arbitration_threshold`——只给一个属于部署配置错误，
    返回 500 而不是拿一个默认阈值顶上（`llm_judge` 拒绝给默认值的同一条理由）。
    """
    if (judge is None) != (arbitration_threshold is None):
        raise SubmissionError(
            "judge_config_incomplete",
            "judge 与 arbitration_threshold 必须同时给或同时不给；"
            "单独给一个，运行时就只能替你拍一个阈值",
            status=500,
        )

    prep = prepare(payload, registry, now=now)
    report, raw = _evaluate_with_raw(prep)

    outcome = None
    if judge is not None and raw is not None:
        # raw 为 None = 平台没拿到任何证据（端点不可达）。没材料就没有可复核的东西，
        # 硬跑双评只会让模型对着一份空壳打分，把"平台没采到"记成"考生不行"。
        try:
            outcome = jp.run_judge(
                report, raw, prep.task, judge,
                threshold=arbitration_threshold, runs=judge_runs,
                vocab=dr.load_vocabulary(),
            )
        except lj.JudgeError as exc:
            # 模型/接口不可用是平台侧故障，不是这份提交的错：503，且**不落库**。
            # 落了库就等于存了一份"评过但没评完"的证据，后续无法区分。
            raise SubmissionError("judge_unavailable", str(exc), status=503) from exc
        report = outcome.report
        dr.validate_report(report)

    conn = conn_factory()
    try:
        # 三步写成一笔（round-93 / B-07d ③）：用户、提交（含 P 快照刷新）、仲裁入队
        # 要么全成、要么全不成。以前各写各的，中断会留下"有提交、没成绩"或
        # "有提交、该排队却没排"的半状态——两者都不会被任何上游断言发现。
        with store.atomic(conn):
            store.ensure_user(conn, prep.user_id)
            try:
                store.save_submission(
                    conn, report, user_id=prep.user_id,
                    trace=prep.trace, artifacts=prep.artifacts,
                    agent_endpoint_url=prep.endpoint_url,
                    judge_scores=report.get("judge_scores"),
                    judge_agreement=report.get("judge_agreement"),
                )
            except store.StoreError as exc:
                # 重复 submission_id 走这里：409 + 不覆盖，诊断记录要能回溯到「当时那份」。
                # **就地转换再上抛**，而不是放到外层 except：外层还包含入队那一步，
                # 入队失败是平台侧故障（500 兜底），冒充成 409 "store_rejected"
                # 会让调用方去改一个本来没问题的请求体。
                raise SubmissionError("store_rejected", str(exc), status=409) from exc
            if outcome is not None:
                # 必须在落库之后：队列外键指向 submissions，先入队会指向不存在的证据。
                jp.record_arbitration(conn, outcome)
            _schedule_after_submission(conn, report, prep)
    finally:
        conn.close()
    return report


def _schedule_after_submission(conn, report: dict, prep) -> None:
    """交完立刻排期（B-55）：卡片与复习项**从这份提交长出来**。

    ## 为什么补这一步

    `scheduler` / `reminder` / Android 的提醒页全都写好了，但 `save_schedule()` 的调用者
    只有两个 walk 脚本——**真实提交路径上从来没排过期**。结果是：复习页能显示，
    但那个页面读的是打包时烘好的 `reminder.json`，一个真学生做完题，库里一条复习项都没有。
    功能全在，链路是断的。

    ## 三条口径

    1. **写在同一个事务里**，但**单独一层 savepoint**：排期失败要回滚排期，
       不能带着半截卡片提交；也不能把已经算好的报告一起回滚掉。
    2. **失败不让提交失败**。报告的价值高于排期，学习者不该因为排期出错就拿不到报告；
       但**绝不静默**——往 stderr 打一行，服务器日志里能查到。吞掉等于把
       "复习再也不出现了"变成无人知道的故障。
    3. `task_has_fault` 取自任务 YAML 的 `fault_injection.enabled`：有故障位的题，
       复习形态是「重做上次出错的那一页」；没有的就是原题重做（`scheduler` 里两种形态）。
    """
    task = getattr(prep, "task", None) or {}
    fault = task.get("fault_injection") or {}
    try:
        with store.atomic(conn):
            result = sch.schedule_submission(
                report,
                user_id=prep.user_id,
                at=(report.get("submission") or {}).get("evaluated_at"),
                cards=sch.cards_from_rows(store.load_fsrs_cards(conn, prep.user_id)),
                task_id=task.get("task_id"),
                task_has_fault=bool(fault.get("enabled")),
            )
            store.save_schedule(conn, result)
    except (sch.SchedulerError, store.StoreError) as exc:
        sys.stderr.write(f"[排期失败] {type(exc).__name__}: {exc}（报告已照常返回）\n")


# ── HTTP 层 ──────────────────────────────────────────────────────────────────

def _history_cells(reports: list[dict], title_of, *, limit: int = 0, since: str = "") -> list[dict]:
    """按时间升序返回有效交卷。日历按日期筛选，不能按次数截断某一天。

    三种结果不进战绩：作废（不算数）、参考结果（verification 不入掌握度）、
    不计掌握度的提交（缺过程等）。它们的分数不是能力证据，画进热力图会误导。
    """
    out: list[dict] = []
    for item in reports:
        if since and (item.get("created_at") or "") < since:
            continue
        report = item.get("report") or {}
        score = report.get("score") or {}
        if score.get("voided"):
            continue
        verification = report.get("verification")
        if isinstance(verification, dict) and verification.get("enters_mastery") is False:
            continue
        attribution = report.get("report_attribution")
        if isinstance(attribution, dict) and attribution.get("counts_toward_mastery") is False:
            continue
        try:
            ratio = float(score.get("ratio", 0.0))
        except (TypeError, ValueError):
            ratio = 0.0
        task_id = str(item.get("task_id") or "")
        out.append({
            "submission_id": item.get("submission_id"),
            "task_id": task_id,
            "title": title_of(task_id),
            "created_at": item.get("created_at"),
            "score_ratio": max(0.0, min(1.0, ratio)),
        })
    return out[-limit:] if limit > 0 else out


class _Handler(BaseHTTPRequestHandler):
    server_version = "ArenaSubmission/0.1"
    protocol_version = "HTTP/1.1"

    @property
    def ctx(self) -> dict:
        return self.server.ctx  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        if self.ctx.get("quiet"):
            return
        sys.stderr.write(f"{self.address_string()} - {fmt % args}\n")

    # -- 响应工具 --

    def _send(self, status: int, body: dict, headers: dict | None = None) -> None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def _redirect(self, location: str, status: int = 303,
                  headers: dict[str, str] | None = None) -> None:
        """303：交完卷用 GET 去取报告页，浏览器地址栏停在报告上，刷新不会重复交卷。

        `headers` 给登录/退出的 `Set-Cookie` 用；其余调用不传，行为不变。
        """
        self.send_response(status)
        self.send_header("Location", location)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _send_download(self, filename: str, text: str, content_type: str) -> None:
        """附件下载。文件名固定（学生手上一律叫 `arena-run.bat`），不拼时间戳：
        同一个文件反复下载时，浏览器会变成 `arena-run (3).bat`，而 `plan.json`
        必须和它放同一个文件夹——**名字一乱，学生就放错地方**。
        """
        data = text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_html(self, status: int, page: str) -> None:
        data = page.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    # -- 静态前端（web/dist） ------------------------------------------------

    def _web_root(self) -> Path | None:
        """构建产物存在才托管；不存在时 `/` 给一段构建说明，而不是假装 404。"""
        raw = self.ctx.get("web_root")
        if not raw:
            return None
        root = Path(raw)
        return root if (root / "index.html").is_file() else None

    def _send_web_missing(self) -> None:
        self._send_html(503, f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>前端还没有构建</title>
<style>{ui.TOKENS}body{{font-family:var(--font);max-width:640px;margin:48px auto;
padding:0 20px;line-height:var(--lh);color:var(--ink);background:var(--bg)}}
code,pre{{background:var(--code-bg);border-radius:var(--radius-sm)}}
pre{{padding:14px 16px;overflow:auto}}</style></head><body>
<h1>前端还没有构建</h1>
<p>这个地址要读取 React 前端的构建产物。在仓库根目录执行：</p>
<pre>cd web
npm ci
npm run build</pre>
<p>然后刷新本页。后端接口和 <code>/s/&lt;token&gt;</code> 做题页不受影响。</p>
</body></html>""")

    def _try_static(self, relative: str, *, fallback_index: bool = False) -> bool:
        """只从 `web_root` 里取文件；路径逃逸与不存在的资源都返回 False。

        `fallback_index` 只给无扩展名的前端路由用；有扩展名却找不到时必须 404，
        否则浏览器会把 HTML 当 JS 执行，报一个看不懂的语法错误。
        """
        root = self._web_root()
        if root is None:
            return False
        rel = unquote(relative).replace("\\", "/").lstrip("/")
        if "\x00" in rel:
            return False
        target = (root / rel).resolve()
        try:
            target.relative_to(root.resolve())
        except ValueError:
            return False
        if target.is_dir():
            target = target / "index.html"
        if not target.is_file():
            if fallback_index and not Path(rel).suffix:
                target = root / "index.html"
            else:
                return False
        data = target.read_bytes()
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        suffix = target.suffix.lower()
        if suffix in (".js", ".mjs"):
            content_type = "application/javascript; charset=utf-8"
        elif suffix == ".css":
            content_type = "text/css; charset=utf-8"
        elif suffix == ".html":
            content_type = "text/html; charset=utf-8"
        elif suffix == ".json":
            content_type = "application/json; charset=utf-8"
        elif suffix == ".svg":
            content_type = "image/svg+xml"
        elif suffix == ".webp":
            content_type = "image/webp"
        elif suffix == ".woff2":
            content_type = "font/woff2"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        if target.name == "index.html":
            self.send_header("Cache-Control", "no-store")
        elif rel.startswith("assets/"):
            self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        else:
            self.send_header("Cache-Control", "public, max-age=3600")
        self.end_headers()
        self.wfile.write(data)
        return True

    def _send_app(self, path: str) -> None:
        if path == "/app":
            self._redirect("/app/", status=302)
            return
        rel = path[len("/app/"):] if path.startswith("/app/") else ""
        if not self._try_static(rel, fallback_index=not Path(rel).suffix):
            if self._web_root() is None:
                self._send_web_missing()
            else:
                raise SubmissionError("not_found", f"前端资源不存在：{rel}", status=404)

    def end_headers(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 的钩子
        """同源页面无需 CORS；仅允许 Android WebView 和显式配置的前端来源。"""
        origin = self.headers.get("Origin")
        self.send_header("Vary", "Origin")
        if origin in _cors_origins():
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header(
                "Access-Control-Allow-Headers", "Content-Type, Authorization, X-Admin-Token"
            )
        super().end_headers()

    def _read_json(self) -> Any:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            raise SubmissionError("missing_body", "缺 Content-Length")
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise SubmissionError("invalid_json", "Content-Length 不是整数") from exc
        if length <= 0:
            raise SubmissionError("invalid_json", "请求体为空")
        if length > MAX_BODY_BYTES:
            raise SubmissionError(
                "body_too_large", f"请求体超过 {MAX_BODY_BYTES} 字节", status=413
            )
        blob = self.rfile.read(length)
        try:
            return json.loads(blob.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise SubmissionError("invalid_json", f"请求体不是合法 JSON：{exc}") from exc

    def _read_form(self) -> dict[str, str]:
        """读浏览器表单（`application/x-www-form-urlencoded`）。

        为什么不用 JSON：报告页那条"不许有脚本"的约束还在——没有脚本，就只能靠
        `<form method="post">` 原生的这一种编码。为此在这一层多一个解析器，
        比为了省一个函数而在页面上引入一行 JS 划算：那行 JS 一进来，
        "这页不上传任何东西"就再也说不清了。
        """
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            raise SubmissionError("missing_body", "缺 Content-Length")
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise SubmissionError("bad_form", "Content-Length 不是整数") from exc
        if length <= 0:
            raise SubmissionError("bad_form", "表单为空")
        if length > MAX_BODY_BYTES:
            raise SubmissionError(
                "body_too_large", f"请求体超过 {MAX_BODY_BYTES} 字节", status=413
            )
        blob = self.rfile.read(length)
        try:
            pairs = parse_qs(blob.decode("utf-8"), keep_blank_values=True)
        except UnicodeDecodeError as exc:
            raise SubmissionError("bad_form", "表单不是 UTF-8", status=400) from exc
        return {key: values[0] for key, values in pairs.items() if values}

    # -- 登录页（2026-12-17）：账号口令 → HttpOnly cookie → 这个人的工作台 --

    def _cookie_token(self) -> str | None:
        raw = self.headers.get("Cookie")
        if not raw:
            return None
        jar = SimpleCookie()
        try:
            jar.load(raw)
        except CookieError:
            return None
        morsel = jar.get(auth.LOGIN_COOKIE)
        return morsel.value if morsel is not None and morsel.value else None

    def _cookie_user_id(self) -> str | None:
        token = self._cookie_token()
        if not token:
            return None
        conn = self.ctx["conn_factory"]()
        try:
            return auth.resolve_login(conn, token)
        finally:
            conn.close()

    def _home_token_for(self, user_id: str) -> str | None:
        """把登录用户换成他的工作台链接：最近一次交卷所在的会话（没交过卷取最近一条），都没有就用默认题补开一条。"""
        conn = self.ctx["conn_factory"]()
        try:
            token = auth.existing_home_token(conn, user_id)
        finally:
            conn.close()
        if token:
            return token
        sessions = self.ctx.get("sessions")
        if sessions is None:
            return None
        ids = self.ctx["registry"].ids()
        if not ids:
            return None
        default_task = "dbg-001-order-report" if "dbg-001-order-report" in ids else ids[0]
        return sessions.create(default_task, user_id=user_id)["token"]

    # 人的页面必须本人登录（2026-12-17 A 方案）：`/s/<token>/...` 除 AI 端点外都要
    # 登录 cookie，且账号必须是这条会话的主人。只有 `/tools/<name>` 与 `prompt.txt`
    # 保持"token 即凭证"——前者是 AI 调工具的唯一入口，后者是贴给 AI 的说明文本。
    _BROWSER_GET_PAGES = frozenset({"app", "problems", "progress", "review", "guide",
                                    "report", "manual", "submit"})

    def _is_browser_get(self, parts: list[str]) -> bool:
        if len(parts) == 2:
            return True
        if len(parts) == 3 and parts[2] in self._BROWSER_GET_PAGES:
            return True
        if len(parts) == 4 and parts[2] == "manual" and parts[3] == "runner.bat":
            return True
        if len(parts) == 5 and parts[2] == "review" and parts[4] == "done":
            return True
        return False

    def _gate_owner(self, session: dict, *, browser: bool) -> bool:
        """检查登录 cookie 是否为会话主人；不通过时写响应并返回 False。

        - 没登录：浏览器页面 303 `/login`；JSON 接口 401 `login_required`。
        - 登录了但不是本人：浏览器页面 303 `/`（回自己的工作台）；接口 403 `not_your_session`。
        """
        if self._admin_ok():
            return True          # 管理口令（助教抽查 / smoke 自检）不看登录 cookie
        cookie_user = self._cookie_user_id()
        if cookie_user is None:
            if browser:
                self._redirect("/login")
                return False
            raise SubmissionError("login_required", "先登录再访问：/login", status=401)
        if cookie_user != session["user_id"]:
            if browser:
                self._redirect("/")
                return False
            raise SubmissionError("not_your_session", "这不是你的会话", status=403)
        return True

    def _require_login_or_admin(self) -> None:
        """题库公开题面接口只给已登录的人或带管理口令的维护者；匿名不再能列全库。"""
        if self._admin_ok():
            return
        if self._cookie_user_id() is None:
            raise SubmissionError("login_required", "先登录再访问：/login", status=401)

    def _entry_route(self) -> None:
        """`/` 与裸 `/app`：登录过送到这个人的工作台，没登录送到登录页。"""
        user_id = self._cookie_user_id()
        if user_id:
            token = self._home_token_for(user_id)
            if token:
                self._redirect(f"/s/{token}/app")
                return
        self._redirect("/login")

    def _send_login(self, status: int = 200, *, error: str | None = None,
                    notice: str | None = None, username: str = "") -> None:
        conn = self.ctx["conn_factory"]()
        try:
            has = auth.has_accounts(conn)
        finally:
            conn.close()
        self._send_html(status, login_page.render(
            error=error, notice=notice, username=username, has_accounts=has,
        ))

    def _login_throttle(self) -> auth.LoginThrottle:
        throttle = self.ctx.get("login_throttle")
        if throttle is None:
            throttle = auth.LoginThrottle()
            self.ctx["login_throttle"] = throttle
        return throttle

    def _handle_login(self) -> None:
        form = self._read_form()
        username = (form.get("username") or "").strip()
        password = form.get("password") or ""
        ip = self.client_address[0] if self.client_address else ""
        throttle = self._login_throttle()
        key = f"{ip}|{username.lower()}"
        wait = throttle.retry_after(key)
        if wait > 0:
            minutes = max(1, (wait + 59) // 60)
            self._send_html(429, login_page.render(
                error=f"试错次数太多，请 {minutes} 分钟后再试。", username=username,
            ))
            return
        conn = self.ctx["conn_factory"]()
        try:
            user_id = auth.authenticate(conn, username, password)
            if user_id is None:
                throttle.record_failure(key)
                self._send_login(401, error="用户名或密码不对。", username=username)
                return
            throttle.reset(key)
            login_token = auth.issue_login(conn, user_id)
        finally:
            conn.close()
        home = self._home_token_for(user_id)
        if not home:
            self._send_login(503, error="这台服务器还没开托管会话，暂时不能登录。",
                             username=username)
            return
        self._redirect(f"/s/{home}/app",
                       headers={"Set-Cookie": auth.cookie_header(login_token)})

    def _handle_logout(self) -> None:
        token = self._cookie_token()
        if token:
            conn = self.ctx["conn_factory"]()
            try:
                auth.revoke_login(conn, token)
            finally:
                conn.close()
        self._redirect("/login", headers={"Set-Cookie": auth.clear_cookie_header()})

    def _send_password_page(self, status: int = 200, *, error: str | None = None,
                            notice: str | None = None) -> None:
        user_id = self._cookie_user_id()
        if not user_id:
            self._redirect("/login")
            return
        conn = self.ctx["conn_factory"]()
        try:
            account = auth.get_account_by_user(conn, user_id)
        finally:
            conn.close()
        if account is None:
            self._redirect("/login")
            return
        self._send_html(status, login_page.render_password(
            username=str(account["username"]), error=error, notice=notice,
        ))

    def _handle_password_change(self) -> None:
        user_id = self._cookie_user_id()
        if not user_id:
            self._redirect("/login")
            return
        form = self._read_form()
        old_password = form.get("old_password") or ""
        new_password = form.get("new_password") or ""
        confirm = form.get("confirm_password") or ""
        conn = self.ctx["conn_factory"]()
        try:
            account = auth.get_account_by_user(conn, user_id)
            if account is None:
                self._redirect("/login")
                return
            username = str(account["username"])
            if auth.authenticate(conn, username, old_password) != user_id:
                self._send_password_page(400, error="当前密码不对。")
                return
            if new_password != confirm:
                self._send_password_page(400, error="两次输入的新密码不一样。")
                return
            try:
                auth.set_password(conn, username, new_password)
            except auth.AuthError as exc:
                self._send_password_page(400, error=exc.message)
                return
            # 改密码会清掉该用户全部登录会话（安全），当前浏览器随即重新发一张
            fresh = auth.issue_login(conn, user_id)
        finally:
            conn.close()
        self._redirect("/password?changed=1",
                       headers={"Set-Cookie": auth.cookie_header(fresh)})

    def _guard(self, fn) -> None:
        """统一错误出口。**只有这里能写响应**，避免一条请求写两次响应。"""
        try:
            fn()
        except SubmissionError as exc:
            self._send(exc.status, exc.as_body())
        except hosting.HostError as exc:
            # 托管层的错自带状态码（404 未知会话 / 429 超预算 / 409 空会话）。
            # 放到这里统一转，省得每个入口各写一遍——漏一处就是 500，而 500 会让人
            # 以为"服务挂了"，实际只是他手里的链接不完整。
            self._send(exc.status, exc.as_body())
        except Exception as exc:  # noqa: BLE001 - 兜底，绝不让连接空响应挂死
            self._send(500, {"error": {"code": "internal_error",
                                       "message": f"{type(exc).__name__}: {exc}"}})

    # -- 托管会话（B-51）：学生只拿一条链接，过程留在服务端 --

    def _sessions(self) -> hosting.SessionRegistry:
        sessions = self.ctx.get("sessions")
        if sessions is None:
            raise SubmissionError(
                "session_hosting_disabled",
                "这台服务没开托管会话：启动时加 --admin-token 才会开", status=403,
            )
        return sessions

    def _admin_ok(self) -> bool:
        """开新会话要口令。`compare_digest` 而不是 `==`：口令比较不该泄露时序。"""
        expected = str(self.ctx.get("admin_token") or "")
        given = str(self.headers.get("X-Admin-Token") or "")
        return bool(expected) and secrets.compare_digest(expected, given)

    def _given_token(self) -> str:
        """请求方手上的会话编号：`?token=` 或 `Authorization: Bearer`，两种都收。

        为什么查询串也要收：报告链接是浏览器里**直接点开**的，没有地方塞 header。
        为什么 header 也要收：脚本（参考 Agent、助教的对账行程）用 header 更自然，
        而且 header 不会出现在浏览器历史、代理日志和"复制链接发给别人"里。
        """
        query_token = parse_qs(self.path.partition("?")[2], keep_blank_values=True).get("token")
        if query_token and query_token[0]:
            return query_token[0]
        header = str(self.headers.get("Authorization") or "")
        if header.lower().startswith("bearer "):
            return header[len("bearer "):].strip()
        return ""

    def _session_user(self, token: str) -> str | None:
        """会话编号 → 它绑的那个人。查不到返回 `None`（不猜、不给默认值）。"""
        if not token:
            return None
        conn = self.ctx["conn_factory"]()
        try:
            row = conn.execute("SELECT user_id FROM sessions WHERE token = ?", (token,)).fetchone()
            return str(row["user_id"]) if row else None
        finally:
            conn.close()

    def _report_token_ok(self, submission_id: str, token: str | None = None) -> bool:
        """读这份报告要不要凭证——判据只有一条：**你手上是不是这条会话的链接**。

        收口前：`/submissions/<id>/report.html` 只要知道 id 就能看，而 id 会随
        `roster` 的 CSV、报告页 URL、复查脚本到处传。一场活动结束后，一条链接的持有者
        能看全班的报告。

        返回 False 时调用方一律回 **404**，不回 403：403 等于告诉对方"这个 id 存在，
        只是你没权限"，那本身就是一次探测成功。
        """
        if self._admin_ok():
            return True
        given = token or self._given_token()
        if not given:
            return False
        conn = self.ctx["conn_factory"]()
        try:
            row = conn.execute(
                "SELECT 1 FROM sessions WHERE submission_id = ? AND token = ?",
                (submission_id, given),
            ).fetchone()
            return row is not None
        finally:
            conn.close()

    def _base_url(self) -> str:
        """给页面拼绝对地址。

        默认用 `Host` 头——它由请求方给，但只影响他自己看到的链接，不会改变服务行为；
        反过来写死 `127.0.0.1` 则会让托管后的页面把地址写错。**换端口、走反代都不会错**，
        这一点靠的正是"跟着请求走"，所以默认值不能改。

        `ARENA_PUBLIC_BASE_URL` 是**覆盖项**（B-103 / 决策书 v1.1 §7.2）：只有服务挂在
        与学生实际访问地址不一致的位置时才设它——反代改了域名、或者将来把链接指到新界面。
        不设时行为与以前逐字一致（`tests/test_submission_api.py` 两条用例各锁一边）。
        """
        override = os.environ.get("ARENA_PUBLIC_BASE_URL", "").strip()
        if override:
            return override.rstrip("/")
        host = self.headers.get("Host")
        if not host:
            h, port = self.server.server_address[:2]
            host = f"{h}:{port}"
        return f"http://{host}"

    def _submit_fn(self):
        """判分入口只在这里组装：`hosting` 不 import 本模块（会成环）。"""
        registry = self.ctx["registry"]
        conn_factory = self.ctx["conn_factory"]
        return lambda payload: submit(payload, registry=registry, conn_factory=conn_factory)

    def _open_session(self) -> None:
        sessions = self._sessions()
        if not self._admin_ok():
            raise SubmissionError(
                "forbidden", "开新会话需要管理口令（请求头 X-Admin-Token）", status=403,
            )
        payload = self._read_json()
        task_id = payload.get("task_id") if isinstance(payload, dict) else None
        if not isinstance(task_id, str) or not task_id:
            raise SubmissionError("bad_request", "缺 task_id", status=400)
        session = sessions.create(task_id)
        self._send(201, {
            "session": session,
            "url": f"{self._base_url()}/s/{session['token']}",
            "tools_url": f"{self._base_url()}/s/{session['token']}/tools/",
        })

    def _practice_offer(self, sessions, session: dict) -> dict:
        """给未来前端的训练入口；只取公开题目字段与本人复习项。"""
        catalog = [task for _tid, task in self.ctx["registry"].items()]
        next_task = None
        if session["submission_id"]:
            candidate = training.next_in_family(sessions.task(session["task_id"]), catalog)
            if candidate:
                next_task = {
                    "task_id": candidate["task_id"],
                    "title": candidate["title"],
                    "difficulty": candidate["variant_meta"]["difficulty"],
                }
        conn = self.ctx["conn_factory"]()
        try:
            review = hosting.review_of(conn, session["user_id"])
        finally:
            conn.close()
        return {
            "source_submission_id": session["submission_id"],
            "next": next_task,
            "review": review,
        }

    def _start_practice(self, sessions, token: str) -> None:
        session = sessions.get(token)
        payload = self._read_json()
        if not isinstance(payload, dict) or payload.get("kind") not in ("next", "review"):
            raise SubmissionError("bad_request", "kind 只能是 next 或 review", status=400)
        kind = payload["kind"]
        required = {"kind"} if kind == "next" else {"kind", "review_id"}
        if set(payload) != required:
            raise SubmissionError("bad_request", "练习请求字段不匹配", status=400)
        if kind == "review":
            review_id = payload["review_id"]
            if not isinstance(review_id, str) or not review_id:
                raise SubmissionError("bad_request", "缺 review_id", status=400)
            existing = sessions.existing_review_followup(session["user_id"], review_id)
            if existing:
                self._send(200, {
                    "session": existing["session"],
                    "url": f"{self._base_url()}/s/{existing['session']['token']}",
                    "source": {"kind": "review", "submission_id": existing["source_submission_id"],
                               "review_id": review_id},
                    "reused": True,
                })
                return
        offer = self._practice_offer(sessions, session)
        if kind == "next":
            target = offer["next"]
            if target is None:
                raise SubmissionError("no_next_task", "这道题目前没有下一档任务", status=409)
            task_id = target["task_id"]
            review_id = None
            source_key = "next"
        else:
            rows = (offer["review"] or {}).get("today") or []
            row = next((r for r in rows if r["review_id"] == review_id), None)
            if row is None:
                raise SubmissionError("review_unavailable", "这条复习项今天不可开始", status=404)
            task_id = row["task_id"]
            if not task_id:
                raise SubmissionError("review_unavailable", "这条复习项没有可执行任务", status=409)
            source_key = f"review:{review_id}"
        child, created = sessions.create_followup(
            token, task_id, source_key=source_key, review_id=review_id,
        )
        self._send(201 if created else 200, {
            "session": child,
            "url": f"{self._base_url()}/s/{child['token']}",
            "source": {"kind": kind, "submission_id": sessions.followup_source_submission(child["token"]),
                       "review_id": review_id},
            "reused": not created,
        })

    def _transfer_offer(self, sessions, session: dict) -> dict:
        if not session["submission_id"]:
            return {"status": "not_submitted", "candidate": None,
                    "criterion": transfer.CRITERION}
        conn = self.ctx["conn_factory"]()
        try:
            linked = conn.execute(
                "SELECT s.task_id FROM practice_links p JOIN sessions s ON s.token = p.child_token "
                "WHERE p.origin_token = ? AND p.source_key = 'transfer'",
                (session["token"],),
            ).fetchone()
            seen = {row[0] for row in conn.execute(
                "SELECT DISTINCT task_id FROM submissions WHERE user_id = ?",
                (session["user_id"],),
            )}
        finally:
            conn.close()
        if linked:
            task = sessions.task(str(linked[0]))
            return {"status": "started", "candidate": {
                "task_id": task["task_id"], "title": task["title"],
                "difficulty": task["variant_meta"]["difficulty"]},
                "criterion": transfer.CRITERION}
        catalog = [task for _tid, task in self.ctx["registry"].items()]
        candidate = transfer.unseen_peer(sessions.task(session["task_id"]), catalog, seen)
        public = ({"task_id": candidate["task_id"], "title": candidate["title"],
                   "difficulty": candidate["variant_meta"]["difficulty"]}
                  if candidate else None)
        return {"status": "available" if public else "no_candidate",
                "candidate": public, "criterion": transfer.CRITERION}

    def _start_transfer(self, sessions, token: str) -> None:
        session = sessions.get(token)
        payload = self._read_json()
        if payload != {}:
            raise SubmissionError("bad_request", "迁移练习请求体应为 {}", status=400)
        offer = self._transfer_offer(sessions, session)
        if offer["status"] not in ("available", "started"):
            raise SubmissionError("transfer_unavailable", "当前没有可领取的陌生变体", status=409)
        child, created = sessions.create_followup(
            token, offer["candidate"]["task_id"], source_key="transfer",
        )
        self._send(201 if created else 200, {
            "session": child, "url": f"{self._base_url()}/s/{child['token']}",
            "source": {"kind": "transfer",
                       "submission_id": sessions.followup_source_submission(child["token"]),
                       "review_id": None},
            "reused": not created,
        })

    def _transfer_result(self, token: str) -> dict:
        conn = self.ctx["conn_factory"]()
        try:
            row = conn.execute(
                "SELECT s.submission_id FROM practice_links p "
                "JOIN sessions s ON s.token = p.child_token "
                "WHERE p.origin_token = ? AND p.source_key = 'transfer'",
                (token,),
            ).fetchone()
            if row is None or row[0] is None:
                raise SubmissionError("nothing_to_grade", "迁移练习尚未交卷", status=409)
            report = store.effective_report(conn, str(row[0]))
            return transfer.result(report)
        finally:
            conn.close()

    def _learner_dashboard(self, session: dict) -> dict:
        conn = self.ctx["conn_factory"]()
        try:
            latest = conn.execute(
                "SELECT submission_id, task_id FROM submissions WHERE user_id = ? "
                "ORDER BY created_at DESC, submission_id DESC LIMIT 1",
                (session["user_id"],),
            ).fetchone()
            latest_obj = None
            if latest:
                latest_obj = {"submission_id": latest["submission_id"],
                              "task_id": latest["task_id"],
                              "score_ratio": store.effective_ratio(conn, latest["submission_id"])}
            skills = [dict(row) for row in conn.execute(
                "SELECT m.skill_id, k.name, m.mastery_p AS p_raw, m.updated_at "
                "FROM mastery_snapshots m JOIN skills k ON k.skill_id = m.skill_id "
                "WHERE m.user_id = ? ORDER BY m.skill_id",
                (session["user_id"],),
            )]
            recent = [{"token": row["token"], "task_id": row["task_id"],
                       "submitted": row["submission_id"] is not None}
                      for row in conn.execute(
                          "SELECT token, task_id, submission_id FROM sessions "
                          "WHERE user_id = ? ORDER BY created_at DESC, token DESC LIMIT 10",
                          (session["user_id"],),
                      )]
            # 首页「练过的题」按账号全量去重，不能用 recent_sessions（只取最近 10 条）：
            # 交过 37 道的人会被显示成 10 道。
            trained_tasks = int(conn.execute(
                "SELECT COUNT(DISTINCT task_id) FROM sessions WHERE user_id = ?",
                (session["user_id"],),
            ).fetchone()[0])
            review = hosting.review_of(conn, session["user_id"])
            reports = store.user_reports(conn, session["user_id"])
        finally:
            conn.close()
        # 首页卡片的标题：未交卷时显示「当前这道题是哪道」，不再只写泛化的“继续当前题目”。
        current_task = None
        try:
            task = self.ctx["registry"].get(session["task_id"])
        except SubmissionError:
            task = None
        if task is not None:
            current_task = {"task_id": task["task_id"],
                            "title": task.get("title") or task["task_id"]}

        def _title_of(task_id: str) -> str:
            try:
                task = self.ctx["registry"].get(task_id)
            except SubmissionError:
                return "题目已下架"
            return task.get("title") or "未命名题目"

        # 服务端时间使用 UTC，给浏览器按当地自然日截取 365 天留出时差。
        since = (datetime.now(timezone.utc).date() - timedelta(days=366)).isoformat()
        return {"learner": {"user_id": session["user_id"]},
                "latest_submission": latest_obj,
                "current_task": current_task,
                "history": _history_cells(reports, _title_of, since=since),
                "trained_tasks": trained_tasks,
                "skill_states": skills, "review": review, "recent_sessions": recent}

    def _hint_levels(self, session: dict) -> dict:
        available = session["task_id"] in self.ctx["hints"]
        conn = self.ctx["conn_factory"]()
        try:
            used = {row[0] for row in conn.execute(
                "SELECT level FROM session_hints WHERE token = ?", (session["token"],),
            )}
        finally:
            conn.close()
        return {"levels": [{"level": level, "available": available,
                            "used": level in used} for level in (1, 2, 3)]}

    def _reveal_hint(self, sessions, token: str) -> None:
        session = sessions.get(token)
        payload = self._read_json()
        if not isinstance(payload, dict) or set(payload) != {"level"}:
            raise SubmissionError("bad_request", "只接受 level 字段", status=400)
        level = payload["level"]
        if isinstance(level, bool) or not isinstance(level, int) or level not in (1, 2, 3):
            raise SubmissionError("bad_request", "level 必须为 1、2 或 3", status=400)
        authored = self.ctx["hints"].get(session["task_id"])
        if authored is None:
            raise SubmissionError("hint_unavailable", "这道题尚未配置提示", status=409)
        conn = self.ctx["conn_factory"]()
        try:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT text, revealed_at FROM session_hints WHERE token = ? AND level = ?",
                (token, level),
            ).fetchone()
            if existing:
                text_value, revealed_at = existing["text"], existing["revealed_at"]
                reused = True
            else:
                previous = conn.execute(
                    "SELECT MAX(level) FROM session_hints WHERE token = ?", (token,),
                ).fetchone()[0] or 0
                if level != previous + 1:
                    raise SubmissionError("hint_out_of_order", "请按层级依次领取提示", status=409)
                text_value, revealed_at = authored[level - 1], _utcnow()
                conn.execute(
                    "INSERT INTO session_hints (token, level, text, revealed_at) VALUES (?, ?, ?, ?)",
                    (token, level, text_value, revealed_at),
                )
                reused = False
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
        self._send(200 if reused else 201,
                   {"level": level, "text": text_value,
                    "revealed_at": revealed_at, "reused": reused})

    def _task_quality(self, task_id: str) -> dict:
        if not self._admin_ok():
            raise SubmissionError("forbidden", "任务质量数据需要管理口令", status=403)
        task = self.ctx["registry"].get(task_id)
        path = self.ctx["registry"].path_of(task_id)
        findings = [{"level": finding.level, "message": finding.message}
                    for finding in authoring.check_task(path)]
        version = task.get("task_version")
        counts = {state: 0 for state in ("pass", "fail", "blocked", "unscored")}
        versions: dict[str, int] = {}
        submission_count = 0
        unattributed = 0
        conn = self.ctx["conn_factory"]()
        try:
            rows = conn.execute(
                "SELECT submission_id FROM submissions WHERE task_id = ?",
                (task_id,),
            ).fetchall()
            for row in rows:
                report = store.effective_report(conn, str(row[0]))
                reported_version = (report.get("submission") or {}).get("task_version") or "unknown"
                versions[reported_version] = versions.get(reported_version, 0) + 1
                if reported_version != version:
                    continue
                submission_count += 1
                for assertion in report.get("assertions") or []:
                    state = assertion.get("state")
                    if state in counts:
                        counts[state] += 1
                unattributed += len(report.get("unattributed_patterns") or [])
            appeal_count = conn.execute(
                "SELECT COUNT(*) FROM appeals a JOIN submissions s "
                "ON s.submission_id = a.submission_id WHERE s.task_id = ?", (task_id,),
            ).fetchone()[0]
            reappraisal_count = conn.execute(
                "SELECT COUNT(*) FROM reappraisals r JOIN submissions s "
                "ON s.submission_id = r.submission_id WHERE s.task_id = ?", (task_id,),
            ).fetchone()[0]
        finally:
            conn.close()
        return {"task_id": task_id, "task_version": version,
                "authoring_findings": findings,
                "submission_count": submission_count,
                "total_submission_count": len(rows),
                "submission_versions": dict(sorted(versions.items())),
                "assertion_counts": counts,
                "unattributed_pattern_count": unattributed,
                "appeal_count_all_versions": appeal_count,
                "reappraisal_count_all_versions": reappraisal_count}

    def _session_post(self, path: str) -> bool:
        """`/s/<token>/tools/<name>`、`/s/<token>/submit`、`/s/<token>/start/<task_id>`、
        `/s/<token>/report/recall`。"""
        parts = [p for p in path.split("/") if p]
        if len(parts) < 2 or parts[0] != "s":
            return False
        sessions = self._sessions()
        token = parts[1]
        if len(parts) == 4 and parts[2] == "tools":
            # AI 直连的唯一入口：仍只认 token，不看登录 cookie。
            self._session_tool(sessions, token, parts[3])
            return True
        # 其余 /s/<token>/... 写操作都要求本人登录（2026-12-17 A 方案）。
        try:
            session = sessions.get(token)
        except hosting.HostError as exc:
            raise SubmissionError(exc.code, exc.message, status=exc.status) from exc
        browser = len(parts) == 3 and parts[2] == "manual"
        if not self._gate_owner(session, browser=browser):
            return True
        if len(parts) == 4 and parts[2:] == ["practice", "start"]:
            self._start_practice(sessions, token)
            return True
        if len(parts) == 4 and parts[2:] == ["catalog", "start"]:
            self._start_catalog_problem(sessions, token)
            return True
        if len(parts) == 3 and parts[2] == "recall":
            self._save_recall_json(sessions, token)
            return True
        if len(parts) == 4 and parts[2:] == ["transfer", "start"]:
            self._start_transfer(sessions, token)
            return True
        if len(parts) == 4 and parts[2:] == ["hints", "reveal"]:
            self._reveal_hint(sessions, token)
            return True
        if len(parts) == 3 and parts[2] == "manual":
            self._manual_post(sessions, token)
            return True
        if len(parts) == 4 and parts[2] == "start":
            self._start_problem(sessions, token, parts[3])
            return True
        if len(parts) == 4 and parts[2] == "report" and parts[3] == "recall":
            self._save_session_recall(sessions, token)
            return True
        if len(parts) == 3 and parts[2] == "submit":
            report, created = self._grade_session(sessions, token)
            sid = report["submission"]["submission_id"]
            self._send(201 if created else 200, {
                "submission_id": sid,
                "reused": not created,
                # 报告入口给**这条路**：它凭 token，谁拿着这条链接谁就能看，
                # 而 `/submissions/<id>/report.html` 现在也要 token 才能读。
                "report_url": f"/s/{token}/report",
                "report": report,
            })
            return True
        return False

    def _manual_page(self, token: str, session: dict) -> None:
        """渲染粘贴版那一页。`?after=N` 表示"只看第 N 次之后的调用"。

        **结果从库里读，不从请求里带**：POST 执行完 303 回到这里，
        所以刷新页面（会重放 GET）不会重放调用。这是 PRG 的全部意义。
        """
        query = parse_qs(urlsplit(self.path).query)
        try:
            after = int((query.get("after") or ["0"])[0])
        except ValueError:
            after = 0
        conn = self.ctx["conn_factory"]()
        try:
            recent = hosting.recent_calls_of(conn, token, after=after)
        finally:
            conn.close()
        notice = ""
        if recent:
            notice = f"刚才执行了 {len(recent)} 次调用（重试也各算一次）。"
            if recent[-1]["status"] >= 400:
                notice += ("最后这次是失败返回，后面的步骤没有执行——"
                           "把它整段贴回给 AI，让它决定下一步。")
        public = public_task(self._sessions().task(session["task_id"]),
                             self.ctx["registry"].items())
        page = hosting.render_manual_page(session, public, root=f"/s/{token}",
                                          recent=recent, notice=notice)
        self._send_html(200, page)

    def _manual_post(self, sessions, token: str) -> None:
        """替 AI 执行贴进来的那一步（或那一段）。**记账仍由服务端做**。

        三条边界：

        1. **交过卷就不许再贴**：同一份提交只判一次，之后再贴的调用会落在"报告之外"，
           既不计分也会让学生以为"还能改"；
        2. **结构错不算一次调用**（抄错工具名 / 抄漏必填参数 / JSON 写坏）：
           那是搬运问题，不是 AI 的决策（判据见 `hosting.parse_manual_payload`）；
        3. **失败就停**：某一步返回 4xx/5xx 且不在 AI 写的 `retry_on` 里，后面的步骤不执行，
           把结果交给 AI 决定——批量执行器替 AI 做决定，就把"它会不会重试"这一维考掉了。
        """
        try:
            session = sessions.get(token)
        except hosting.HostError as exc:
            raise SubmissionError(exc.code, exc.message, status=exc.status) from exc
        public = public_task(sessions.task(session["task_id"]),
                             self.ctx["registry"].items())

        if session.get("submission_id"):
            page = hosting.render_manual_page(session, public, root=f"/s/{token}")
            self._send_html(409, page)
            return

        payload = self._read_form().get("payload", "")
        try:
            steps = hosting.parse_manual_payload(payload, hosting.manual_tools(public))
        except hosting.ManualError as exc:
            page = hosting.render_manual_page(session, public, root=f"/s/{token}",
                                              error=str(exc))
            self._send_html(400, page)
            return

        before = int(session["used"])
        for step in steps:
            status = 0
            for attempt in range(step["attempts"]):
                try:
                    _index, status, _body = sessions.call(token, step["tool"], step["params"])
                except hosting.HostError as exc:
                    page = hosting.render_manual_page(
                        session, public, root=f"/s/{token}",
                        recent=self._calls_after(token, before),
                        error=f"停在这一步：{exc.message}")
                    self._send_html(exc.status, page)
                    return
                if status not in step["retry_on"] or attempt + 1 >= step["attempts"]:
                    break
            if status >= 400:
                break                       # 失败就停：剩下的交给 AI 决定
        self._redirect(f"/s/{token}/manual?after={before}")

    def _calls_after(self, token: str, after: int) -> list[dict]:
        conn = self.ctx["conn_factory"]()
        try:
            return hosting.recent_calls_of(conn, token, after=after)
        finally:
            conn.close()

    def _start_problem(self, sessions, token: str, task_id: str) -> None:
        """刷题区点「开始做」：给他一条这道题的链接，303 跳过去。

        **必须是 POST**：这条路径会建会话（改库）。GET 会改库的页面会被浏览器预抓、
        被聊天软件预览链接时抓取——"谁转了这条链接，谁就替我开了一道题"。

        **同一个人同一道题**：手上有没交卷的那条时回去那条；都已经交卷了，默认回到
        最近交卷的那一条（看记录），**不自动再开空会话**——2026-12-19 外评：交完卷
        点一下题目就多出一条 0 次调用的空会话，首页「当前任务」还停在那道题上。
        要「重新挑战」走 `_start_catalog_problem` 的 `redo: true`（或旧的 /start 只给
        未交卷时用；已交卷的题请走 catalog/start）。

        `user_id` 沿用当前会话的：跨题累积（掌握度、复习、我的进度）全靠这个键，
        换成新编号等于"每道题一个人"。
        """
        query = parse_qs(urlsplit(self.path).query)
        redo = (query.get("redo") or ["0"])[0] in ("1", "true")
        fresh, _created, _state = self._choose_problem(sessions, token, task_id, redo=redo)
        self._redirect(f"/s/{fresh['token']}")

    def _choose_problem(self, sessions, token: str, task_id: str, *,
                        redo: bool = False) -> tuple[dict, bool, str]:
        """挑一条该给的会话，返回 `(session, 是否新建, state)`。

        state：`open`（有未交卷的，接着做）/ `submitted`（已交卷，看上次记录）/
        `new`（新开一条）。`redo=True` 时跳过复用，直接新建。
        """
        session = sessions.get(token)
        sessions.task(task_id)  # 未知题目必须先拒绝，不能用它查询或创建会话。
        user_id = session["user_id"]
        conn = self.ctx["conn_factory"]()
        try:
            if not redo:
                row = conn.execute(
                    "SELECT token FROM sessions "
                    "WHERE user_id = ? AND task_id = ? AND submission_id IS NULL "
                    "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                    (user_id, task_id),
                ).fetchone()
                if row is not None:
                    return sessions.get(str(row["token"])), False, "open"
                done = conn.execute(
                    "SELECT token FROM sessions "
                    "WHERE user_id = ? AND task_id = ? AND submission_id IS NOT NULL "
                    "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                    (user_id, task_id),
                ).fetchone()
                if done is not None:
                    return sessions.get(str(done["token"])), False, "submitted"
        finally:
            conn.close()
        return sessions.create(task_id, user_id=user_id), True, "new"

    def _start_catalog_problem(self, sessions, token: str) -> None:
        payload = self._read_json()
        allowed = {"task_id", "redo"}
        if (not isinstance(payload, dict) or not set(payload) <= allowed
                or set(payload) < {"task_id"}
                or not isinstance(payload["task_id"], str) or not payload["task_id"]
                or not isinstance(payload.get("redo", False), bool)):
            raise SubmissionError("bad_request",
                                  "只接受非空 task_id，可选 redo（布尔）", status=400)
        child, created, state = self._choose_problem(
            sessions, token, payload["task_id"], redo=bool(payload.get("redo", False)))
        self._send(201 if created else 200, {"session": child,
                   "url": f"{self._base_url()}/s/{child['token']}",
                   "reused": not created, "state": state})

    def _workbench_state(self, sessions, session: dict) -> dict:
        conn = self.ctx["conn_factory"]()
        try:
            calls = hosting.recent_calls_of(conn, session["token"])
        finally:
            conn.close()
        return {"session": {key: session[key] for key in
                            ("token", "task_id", "max_calls", "used", "submission_id")},
                "task": public_task(sessions.task(session["task_id"]),
                                    self.ctx["registry"].items()),
                "calls": calls}

    def _recall_state(self, sessions, session: dict) -> dict:
        submission_id = session.get("submission_id")
        if not submission_id:
            raise SubmissionError("nothing_to_grade", "交卷后才能复述", status=409)
        conn = self.ctx["conn_factory"]()
        try:
            report = store.effective_report(conn, str(submission_id))
            saved = store.load_recall(conn, str(submission_id))
        finally:
            conn.close()
        prompt = feynman.build_prompt(report, sessions.task(session["task_id"]))
        return {"submission_id": submission_id, "questions": prompt["questions"],
                "recall": saved}

    def _save_recall_json(self, sessions, token: str) -> None:
        session = sessions.get(token)
        payload = self._read_json()
        if not isinstance(payload, dict) or set(payload) != {"text"} or not isinstance(payload["text"], str):
            raise SubmissionError("bad_request", "只接受 text 字符串", status=400)
        text = payload["text"].strip()
        if not text:
            raise SubmissionError("bad_request", "请先写下复述内容", status=400)
        if len(text) > store.RECALL_MAX_CHARS:
            raise SubmissionError("recall_too_long", f"复述超过 {store.RECALL_MAX_CHARS} 字", status=413)
        submission_id = session.get("submission_id")
        if not submission_id:
            raise SubmissionError("nothing_to_grade", "交卷后才能复述", status=409)
        conn = self.ctx["conn_factory"]()
        try:
            saved = store.save_recall(conn, str(submission_id), user_id=session["user_id"], text=text)
        except store.StoreError as exc:
            raise SubmissionError("not_found", "没有这份报告", status=404) from exc
        finally:
            conn.close()
        self._send(200, {"submission_id": submission_id, "recall": saved})

    def _save_session_recall(self, sessions, token: str) -> None:
        """收下这一份提交的复述原文，然后 303 回到报告页。

        **这一条不做判分**：复述没有第二真相源（理由写在 `store.save_recall` 里）。
        这里只做三件：拿凭证认人 → 存原文 → 回报告页给一句回执。

        边界三条，都是真实会发生的：

        1. **没交卷就没有复述**：复述挂在**一份提交**上，没有提交时那一页本来也打不开。
        2. **空提交不算错**：点两下、键盘误触都会产生空表单。回一句"没写内容"比甩一张
           400 错误页合适——他不是攻击者，是手滑。
        3. **超长报清楚字数**：不截断、不静默存半段（`store` 那边同样拒绝，这里是提前
           给出人话版本）。字数上限只在这里读一次 `store.RECALL_MAX_CHARS`，不另抄一个数。
        """
        try:
            session = sessions.get(token)
        except hosting.HostError as exc:
            raise SubmissionError(exc.code, exc.message, status=exc.status) from exc
        submission_id = session.get("submission_id")
        if not submission_id:
            raise SubmissionError("nothing_to_grade", "这个链接还没有交卷记录", status=409)

        text = self._read_form().get("text", "")
        if not text.strip():
            self._redirect(f"/s/{token}/report?recall=empty")
            return
        if len(text.strip()) > store.RECALL_MAX_CHARS:
            raise SubmissionError(
                "recall_too_long",
                f"复述 {len(text.strip())} 字，超过上限 {store.RECALL_MAX_CHARS} 字——"
                "挑最要紧的那一处讲，不用写全",
                status=413,
            )

        conn = self.ctx["conn_factory"]()
        try:
            store.save_recall(conn, str(submission_id), user_id=session["user_id"], text=text)
        except store.StoreError as exc:
            # 到这一步只剩"这份提交不存在/不是他的"两种可能。统一 404：403 等于承认存在。
            raise SubmissionError("not_found", "没有这份报告", status=404) from exc
        finally:
            conn.close()
        self._redirect(f"/s/{token}/report?recall=saved")

    def _forward_tool_call(self, sessions, token: str, name: str) -> None:
        payload = self._read_json()
        try:
            _index, status, body = sessions.call(token, name, payload)
        except hosting.HostError as exc:
            raise SubmissionError(exc.code, exc.message, status=exc.status) from exc
        self._send(status, body if isinstance(body, dict) else {"body": body})

    def _session_tool(self, sessions, token: str, name: str) -> None:
        """代调一次工具，**状态码原样回放**。

        回放 500 不是"服务出错"，是这道题的考点：学习者要看到失败、决定要不要重试。
        这里若把 500 吞成 200，整道题就白出了。
        """
        self._forward_tool_call(sessions, token, name)

    # ── Agent 接入协议（2026-12-18）：令牌放 Authorization 头，不拼进 URL ──

    def _agent_session(self, sessions) -> dict:
        """只认 `Authorization: Bearer <会话令牌>`；不接受查询串里的 token。"""
        header = str(self.headers.get("Authorization") or "")
        scheme, _, raw = header.partition(" ")
        token = raw.strip()
        if scheme.lower() != "bearer" or not token:
            raise SubmissionError(
                "agent_auth_required",
                "接入 Agent 的接口需要在 Authorization 头里放 Bearer <会话令牌>",
                status=401,
            )
        try:
            return sessions.get(token)
        except hosting.HostError as exc:
            raise SubmissionError("agent_auth_invalid", "会话令牌无效或已失效", status=401) from exc

    def _agent_manifest(self, sessions) -> None:
        session = self._agent_session(sessions)
        task = sessions.task(session["task_id"])
        public = public_task(task, self.ctx["registry"].items())
        self._send(200, agent_contract.build_manifest(
            public, task, session, base_url=self._base_url()))

    def _agent_discovery(self) -> None:
        """免令牌的入口说明：知道站点地址即可查到全部 /agent/... 端点。"""
        self._send(200, agent_contract.discovery(self._base_url()))

    def _agent_docs(self) -> None:
        """协议说明（Markdown），与仓库里的 docs/agent-integration.md 同源。"""
        self._send(200, {
            "contract_version": agent_contract.CONTRACT_VERSION,
            "format": "markdown",
            "text": agent_contract.docs_text(),
        })

    def _agent_status(self, sessions) -> None:
        session = self._agent_session(sessions)
        calls, artifacts = sessions.calls(session["token"])
        cells = []
        for path, content in sorted(artifacts.items()):
            raw = content.encode("utf-8")
            cells.append({
                "path": path,
                "bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
            })
        self._send(200, {
            "task_id": session["task_id"],
            "used": session["used"],
            "max_calls": session["max_calls"],
            "submitted": bool(session.get("submission_id")),
            "submission_id": session.get("submission_id"),
            "errors_recorded": sum(
                1 for call in calls if not 200 <= int(call["http_status"]) < 300
            ),
            "artifacts": cells,
        })

    def _agent_tool(self, sessions, name: str) -> None:
        session = self._agent_session(sessions)
        self._forward_tool_call(sessions, session["token"], name)

    def _grade_session(self, sessions, token: str):
        try:
            return sessions.grade(token, self._submit_fn())
        except hosting.HostError as exc:
            raise SubmissionError(exc.code, exc.message, status=exc.status) from exc

    def _session_get(self, path: str) -> None:
        """`/s/<token>` 是做题那一页；`/s/<token>/submit` 交卷；`/s/<token>/report` 看报告。

        交卷用 GET 是刻意的：这一页不许有脚本（与报告页同一条约束），
        没有脚本就没法用按钮发 POST。重复点由 `sessions.grade` 的"钉住 submission_id"兜住。

        `/s/<token>/report` 是**报告的正规入口**：token 就是凭证，
        所以"知道 id 就能看"这条旧路没有存在的必要（旧路保留但要求凭证）。
        """
        parts = [p for p in path.split("/") if p]
        if len(parts) < 2:
            raise SubmissionError("not_found", "缺会话编号", status=404)

        sessions = self._sessions()
        token = parts[1]

        if len(parts) == 3 and parts[2] == "app":
            # React 工作台入口（2026-12-17 A 方案起）：必须先登录本人账号，
            # 没登录去登录页、登录了别人回自己的工作台；会话本身不存在才 404。
            cookie_user = self._cookie_user_id()
            if not self._admin_ok():
                if not cookie_user:
                    self._redirect("/login")
                    return
                try:
                    session = sessions.get(token)
                except hosting.HostError as exc:
                    raise SubmissionError(exc.code, exc.message, status=exc.status) from exc
                if session["user_id"] != cookie_user:
                    self._redirect("/")
                    return
            if not self._try_static("", fallback_index=True):
                self._send_web_missing()
            return

        try:
            session = sessions.get(token)
        except hosting.HostError as exc:
            raise SubmissionError(exc.code, exc.message, status=exc.status) from exc

        # `prompt.txt` 是给 AI 的说明文本，仍只认 token（与 /tools 同一条豁免）。
        if not (len(parts) == 3 and parts[2] == "prompt.txt"):
            if not self._gate_owner(session, browser=self._is_browser_get(parts)):
                return

        if len(parts) == 3 and parts[2] == "practice":
            self._send(200, self._practice_offer(sessions, session))
            return

        if len(parts) == 3 and parts[2] == "workbench":
            self._send(200, self._workbench_state(sessions, session))
            return

        if len(parts) == 3 and parts[2] == "catalog":
            conn = self.ctx["conn_factory"]()
            try:
                catalog = hosting.problems_of(conn, session["user_id"],
                                              catalog=self.ctx["registry"].items())
            finally:
                conn.close()
            self._send(200, catalog)
            return

        if len(parts) == 3 and parts[2] == "recall":
            self._send(200, self._recall_state(sessions, session))
            return

        if len(parts) == 3 and parts[2] == "evidence":
            sid = session.get("submission_id")
            if not sid:
                raise SubmissionError("nothing_to_grade", "这个链接还没有交卷记录", status=409)
            conn = self.ctx["conn_factory"]()
            try:
                report = store.effective_report(conn, sid)
            finally:
                conn.close()
            self._send(200, evidence_map.from_report(report))
            return

        if len(parts) == 3 and parts[2] == "transfer":
            self._send(200, self._transfer_offer(sessions, session))
            return

        if len(parts) == 3 and parts[2] == "dashboard":
            self._send(200, self._learner_dashboard(session))
            return

        if len(parts) == 3 and parts[2] == "hints":
            self._send(200, self._hint_levels(session))
            return

        if len(parts) == 4 and parts[2:] == ["transfer", "result"]:
            self._send(200, self._transfer_result(token))
            return

        if len(parts) == 5 and parts[2] == "review" and parts[4] == "done":
            # 「做完了」：只把**他本人的**那条 pending 项标掉，不动卡片、不动掌握度
            # （点按钮不是证据，证据只能来自交卷）。已 done 的重复点击是幂等的，
            # 所以浏览器预抓、连点两次都不会报错。
            conn = self.ctx["conn_factory"]()
            try:
                store.mark_review_done(conn, session["user_id"], parts[3])
            finally:
                conn.close()
            self._redirect(f"/s/{token}?marked=1")
            return

        if len(parts) == 3 and parts[2] == "report":
            sid = session.get("submission_id")
            if not sid:
                # 还没交卷：说清楚，而不是给一个空报告或 404"没有这份"。
                raise SubmissionError("nothing_to_grade", "这个链接还没有交卷记录", status=409)
            self._send_report_html(
                str(sid), token=token,
                recall_flash=(parse_qs(urlsplit(self.path).query).get("recall") or [None])[0],
            )
            return

        if len(parts) == 4 and parts[2] == "manual" and parts[3] == "runner.bat":
            # 双击版（B-lite）：一个自带 PowerShell 的 .bat，里面已经写死这条链接。
            # **它就是凭证**：页面上的说明写清了"别转发这个文件"。
            body = hosting.render_runner_bat(token, self._base_url())
            self._send_download("arena-run.bat", body, "application/octet-stream")
            return

        if len(parts) == 3 and parts[2] == "prompt.txt":
            # 给"想复制给 AI"的人一条更省事的路：整段存成 .txt，双击打开全选即可。
            # 内容与做题页那一块**同一个函数**（hosting.relay_text），不各拼一份。
            # 文件名固定且是 ASCII：中文名在部分浏览器里会变成乱码或被截断。
            body = hosting.relay_text(
                public_task(self.ctx["registry"].get(session["task_id"]),
                            self.ctx["registry"].items()),
                # `_base_url()` 只有协议与主机；这条链接的身份在 `/s/<token>` 里，
                # 漏掉它助手会把调用打到别人的（或 404 的）地址上。
                f"{self._base_url().rstrip('/')}/s/{token}",
            )
            self._send_download("agent-arena-prompt.txt", body, "text/plain; charset=utf-8")
            return

        if len(parts) == 3 and parts[2] == "manual":
            # 粘贴版（B-100）：学生替 AI 贴调用。GET 只渲染、不执行——
            # 执行在 POST，且 POST 完成后 303 回这里（刷新不会重复扣一次调用）。
            self._manual_page(token, session)
            return

        if len(parts) == 3 and parts[2] in ("progress", "review", "guide", "problems"):
            self._send_personal_page(session, parts[2])
            return

        if len(parts) == 2:
            task = sessions.task(session["task_id"])
            # 复习项与"已交卷"状态都在库里：这一页是学习者唯一会自己回访的地方，
            # 每次打开都现算，而不是让他记住上一次那一页。
            conn = self.ctx["conn_factory"]()
            submitted = session.get("submission_id")
            try:
                review = hosting.review_of(conn, session["user_id"])
                # 「和上一次比」锚在**这一份**提交上：这个人可能已经交了四次，
                # 而他现在看的是第二次那一页——拿"最近两次"来比会换掉卷子。
                since_last = (hosting.since_last_of(conn, submitted) if submitted else None)
                # 「你做过的其他题」：`mint --user` 绑出来的多条链接，彼此本来看不见。
                others = hosting.others_of(conn, session["user_id"], token)
                # 交了卷却没讲过（B-58 的学生侧）：这一格以前只有助教看得到，
                # 而"满分的人不会自己想到还要讲一遍"——所以提醒必须在学生自己这一页。
                retell_pending = bool(
                    submitted and store.load_recall(conn, str(submitted)) is None)
            finally:
                conn.close()
            page = hosting.render_landing(
                session, public_task(task, self.ctx["registry"].items()), self._base_url(),
                review=review,
                report_url=(f"/s/{token}/report" if submitted else None),
                since_last=since_last,
                just_marked=parse_qs(urlsplit(self.path).query).get("marked") == ["1"],
                others=others,
                retell_pending=retell_pending,
                app_url=(f"/s/{token}/app" if self._web_root() else None),
            )
            self._send_html(200, page)
            return

        if len(parts) == 3 and parts[2] == "submit":
            try:
                report, _created = sessions.grade(token, self._submit_fn())
            except hosting.HostError as exc:
                if exc.code != "nothing_to_grade":
                    raise SubmissionError(exc.code, exc.message, status=exc.status) from exc
                self._send_html(409, _empty_session_page(token, exc.message))
                return
            sid = report["submission"]["submission_id"]
            self._redirect(f"/s/{token}/report")
            return

        raise SubmissionError("not_found", f"没有这个路径：{path}", status=404)

    # -- 路由 --

    def do_OPTIONS(self) -> None:  # noqa: N802
        """跨源预检。Android WebView（appassets 源）或填了局域网地址时，
        `application/json` / `Authorization` 都会触发预检；没有这一条，POST 直接被拦。"""
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self) -> None:  # noqa: N802
        def run() -> None:
            path = self.path.split("?", 1)[0]
            if path == "/sessions":
                self._open_session()
                return
            if path == "/login":
                self._handle_login()
                return
            if path == "/logout":
                self._handle_logout()
                return
            if path == "/password":
                self._handle_password_change()
                return
            if path.startswith("/agent/tools/"):
                name = unquote(path[len("/agent/tools/"):])
                if not name or "/" in name:
                    raise SubmissionError("not_found", f"没有这个路径：{self.path}", status=404)
                self._agent_tool(self._sessions(), name)
                return
            if self._session_post(path):
                return
            if path == "/submissions":
                payload = self._read_json()
                if isinstance(payload, dict) and payload.get("provenance") == "session_ledger":
                    # 平台账本只能由服务端托管做题页写入（hosting.grade 直接调 submit）：
                    # 外部提交方自报 session_ledger 等于自己宣布「已核验」，必须拒绝
                    raise SubmissionError(
                        "invalid_field",
                        "provenance=session_ledger 只能由平台托管做题页写入，提交方不能自报",
                        details={"field": "provenance"},
                    )
                if isinstance(payload, dict) and payload.get("session_context") is not None:
                    # 随机题的种子由服务端从库里读（hosting.grade）；外部自带种子等于
                    # 自己挑一份对自己有利的数据来判分
                    raise SubmissionError(
                        "invalid_field",
                        "session_context 只能由平台托管做题页写入，提交方不能自带",
                        details={"field": "session_context"},
                    )
                report = submit(payload, registry=self.ctx["registry"],
                                conn_factory=self.ctx["conn_factory"])
                self._send(201, report)
                return
            # `/submissions/{id}/appeals`：学习者对某一份判分提出异议。
            parts = [p for p in path.split("/") if p]
            if len(parts) == 3 and parts[0] == "submissions" and parts[2] == "appeals":
                self._send(201, self._create_appeal(parts[1], self._read_json()))
                return
            raise SubmissionError("not_found", f"没有这个路径：{self.path}", status=404)

        self._guard(run)

    def do_GET(self) -> None:  # noqa: N802
        def run() -> None:
            parts = urlsplit(self.path)
            path = parts.path
            if path == "/healthz":
                self._send(200, {
                    "ok": True,
                    "schema_version": store.SCHEMA_VERSION,
                    "tasks": self.ctx["registry"].ids(),
                })
                return
            if path in ("/agent", "/agent/"):
                self._agent_discovery()
                return
            if path == "/agent/docs":
                self._agent_docs()
                return
            if path == "/agent/manifest":
                self._agent_manifest(self._sessions())
                return
            if path == "/agent/status":
                self._agent_status(self._sessions())
                return
            if path == "/admin/tasks/quality":
                task_id = (parse_qs(parts.query).get("task_id") or [""])[0]
                if not task_id:
                    raise SubmissionError("bad_request", "缺 task_id", status=400)
                self._send(200, self._task_quality(task_id))
                return
            if path == "/tasks":
                self._require_login_or_admin()
                self._send(200, {"tasks": [
                    public_task(task, self.ctx["registry"].items())
                    for _tid, task in self.ctx["registry"].items()
                ]})
                return
            if path.startswith("/tasks/"):
                self._require_login_or_admin()
                task_id = path[len("/tasks/"):].strip("/")
                if not task_id:
                    raise SubmissionError("bad_request", "缺 task_id", status=400)
                self._send(200, public_task(
                    self.ctx["registry"].get(task_id), self.ctx["registry"].items()
                ))
                return
            if path == "/login":
                q = parse_qs(parts.query)
                notice = "已退出登录。" if (q.get("out") or [""])[0] == "1" else None
                self._send_login(200, notice=notice)
                return
            if path == "/logout":
                self._handle_logout()
                return
            if path == "/password":
                changed = (parse_qs(parts.query).get("changed") or [""])[0] == "1"
                self._send_password_page(
                    200,
                    notice="密码已更新，其他设备上的登录已失效。" if changed else None,
                )
                return
            if path.startswith("/s/"):
                self._session_get(path)
                return
            if path.startswith("/submissions/"):
                rest = path[len("/submissions/"):].strip("/")
                if not rest:
                    raise SubmissionError("bad_request", "缺 submission_id", status=400)

                # 子资源先判：否则 `/submissions/x/reappraisals` 会被当成 id 为
                # "x/reappraisals" 的单份提交，然后 404 得像是"这份不存在"。
                if rest.endswith("/reappraisals"):
                    self._send_reappraisals(rest[: -len("/reappraisals")].strip("/"))
                    return
                if rest.endswith("/appeals"):
                    self._send_appeals(rest[: -len("/appeals")].strip("/"))
                    return
                if rest.endswith("/report.html"):
                    self._send_report_html(rest[: -len("/report.html")].strip("/"))
                    return

                self._send_report(rest, _parse_view(parts.query))
                return
            # 静态前端：`/` 与 `/app/...` 是工作台入口；其余路径仍按 API 优先。
            # 放在所有 API 路由之后，避免 `/assets/...` 以外的新接口被静态匹配抢走。
            if path in ("/", "/index.html"):
                if self._web_root() is None:
                    self._send_web_missing()
                else:
                    # 根路径是"登录后进哪个人"的入口，不是静态首页：
                    # 有 cookie 送工作台，没有送登录页。
                    self._entry_route()
                return
            if path == "/app" or path.startswith("/app/"):
                # 前端静态入口也要求先登录：否则 `/app/?token=<旧token>` 能绕过
                # `/s/<token>/app` 那道门（React 的 bootstrapSession 认 ?token=）。
                if not self._cookie_user_id():
                    self._redirect("/login")
                    return
                if path == "/app":
                    self._entry_route()
                else:
                    self._send_app(path)
                return
            if self._try_static(path, fallback_index=False):
                return
            raise SubmissionError("not_found", f"没有这个路径：{path}", status=404)

        self._guard(run)

    def _send_report(self, submission_id: str, view: str) -> None:
        """`view=effective` 给生效报告，`view=original` 给当时那份。

        **要凭证**：报告里有逐条断言与期望值，凭 id 就能读等于全班成绩公开。
        """
        if not submission_id:
            raise SubmissionError("bad_request", "缺 submission_id", status=400)
        if not self._report_token_ok(submission_id):
            raise SubmissionError("not_found", "没有这份报告", status=404)
        conn = self.ctx["conn_factory"]()
        try:
            report = (store.load_report(conn, submission_id) if view == "original"
                      else store.effective_report(conn, submission_id))
            self._send(200, report)
        except store.StoreError as exc:
            raise SubmissionError("not_found", str(exc), status=404) from exc
        finally:
            conn.close()

    def _send_personal_page(self, session: dict, what: str) -> None:
        """`/s/<token>/problems`（刷题区）、`/progress`（掌握度）、`/review`（复习）、
        `/guide`（用户须知）。

        **除用户须知外都只认 token，不认 submission_id**：刷题区、掌握度、复习都是
        "这个人"的属性，而这个人是谁由手上那条链接决定。所以没交卷也能看。
        刷题区尤其要能看——它正是"我还没做哪些"的那一页。

        **只有查看，没有写**：复习项的「做完了」仍走既有的 `/s/<token>/review/<id>/done`
        （B-08c）；刷题区的「开始做」是 POST `/s/<token>/start/<task_id>`，在这个方法之外。
        一个 GET 页面能改状态，就会被浏览器预抓触发。
        """
        root = f"/s/{session['token']}"
        if what == "guide":
            # 用户须知不读库：它讲的是"怎么用"，与这个人做到哪一步无关。
            # 走 token 这一路只是为了侧栏的相对路径（`root`）能拼对。
            self._send_html(200, hosting.render_guide_page(root=root))
            return
        conn = self.ctx["conn_factory"]()
        try:
            at = _utcnow()          # 本模块统一的时刻口径（`Z` 结尾的 UTC）
            if what == "progress":
                rows = hosting.mastery_of(conn, session["user_id"], as_of=at)
                page = hosting.render_mastery_page(session["user_id"], rows,
                                                   root=root, as_of=at)
            elif what == "problems":
                # 目录从 registry 取（磁盘上的 task YAML），不第二份复制到库里：
                # 新加一道题只要放进 tasks/，刷题区下一次刷新就列出来了。
                data = hosting.problems_of(conn, session["user_id"],
                                           catalog=self.ctx["registry"].items())
                page = hosting.render_problems_page(session["user_id"], data, root=root)
            else:
                data = hosting.review_page_of(conn, session["user_id"], at=at)
                page = hosting.render_review_page(session["user_id"], data, root=root)
        finally:
            conn.close()
        self._send_html(200, page)

    def _send_report_html(self, submission_id: str, *, token: str | None = None,
                          recall_flash: str | None = None) -> None:
        """把报告渲染成一页 HTML 直接返回——浏览器打开就能看，不用先存文件再跑命令。

        `token` 由 `/s/<token>/report` 显式传进来：那条路径上 token 是路径的一段，
        查询串里没有，`_given_token()` 读不到它。

        **只有走 token 这条路才给"交上去"的按钮**（B-58）：助教从 `/submissions/<id>`
        抽查时，表单的 action 会是空的——那就退化成"只读"（预填已讲过的内容、不给提交），
        而不是给一个点了会 404 的按钮。
        """
        if not submission_id:
            raise SubmissionError("bad_request", "缺 submission_id", status=400)
        if not self._report_token_ok(submission_id, token):
            raise SubmissionError("not_found", "没有这份报告", status=404)
        conn = self.ctx["conn_factory"]()
        try:
            report = store.effective_report(conn, submission_id)
            recall = store.load_recall(conn, submission_id)
        except store.StoreError as exc:
            raise SubmissionError("not_found", str(exc), status=404) from exc
        finally:
            conn.close()

        task = None
        task_id = (report.get("submission") or {}).get("task_id")
        if task_id:
            try:
                task = self.ctx["registry"].get(task_id)
            except SubmissionError:
                task = None          # 任务文件被换掉了，也照样把当时的报告给人看
        title = (task or {}).get("title") or ""
        self._send_html(200, report_html.render_html(
            report, task_title=title, task=task,
            recall_action=(f"/s/{token}/report/recall" if token else None),
            recall=recall, recall_flash=recall_flash,
            # 导航只在"从链接进来的这一路"给：助教按 id 抽查那一页和导出的单文件
            # 都没有"做题/复习"可跳，摆上去就是三个 404
            nav=(hosting.nav_html(f"/s/{token}", "report") if token else None),
        ))

    def _send_reappraisals(self, submission_id: str) -> None:
        """重评链（按 revision 升序）。

        **提交不存在时 404，不返回空数组**：空数组的语义是"这份交过、没重评过"。
        两者混成一样，"我拼错了 id"会显示成"这份没人改过分"。
        """
        if not submission_id:
            raise SubmissionError("bad_request", "缺 submission_id", status=400)
        if not self._report_token_ok(submission_id):
            raise SubmissionError("not_found", "没有这份记录", status=404)
        conn = self.ctx["conn_factory"]()
        try:
            store.load_report(conn, submission_id)          # 兼做存在性检查
            self._send(200, {"submission_id": submission_id,
                             "effective_ratio": store.effective_ratio(conn, submission_id),
                             "original_ratio": float(
                                 store.load_submission(conn, submission_id)["assert_score"]),
                             "reappraisals": store.list_reappraisals(conn, submission_id)})
        except store.StoreError as exc:
            raise SubmissionError("not_found", str(exc), status=404) from exc
        finally:
            conn.close()


    def _create_appeal(self, submission_id: str, payload: dict) -> dict:
        """提一条申诉。返回落库后的行（`status` 恒为 `pending`）。

        **只落库，不重评**：接受申诉是人的判断，新判据要人给（`reappraise(task=...)`）。
        这里若"顺手重算一遍"，等于替裁决人决定了标准。

        错误码分三类，因为修法完全不同：
        - 404：这份提交不存在（拼错 id / 还没交）
        - 409：你已经有一条待处理申诉（等结果，别再提）
        - 400：请求本身有问题（理由空 / 断言 id 不存在 / 替别人申诉）
        """
        if not submission_id:
            raise SubmissionError("bad_request", "缺 submission_id", status=400)
        if not self._report_token_ok(submission_id):
            raise SubmissionError("not_found", "没有这份记录", status=404)
        user_id = _str_field(payload, "user_id", max_len=100)
        reason = _str_field(payload, "reason_text", max_len=2000)
        target = _str_field(payload, "target_assertion", required=False, max_len=100)
        if not self._admin_ok():
            # 凭证就是身份：手上是这条链接，才谈得上"我的判分"。
            # 以前只看 payload 里的 user_id，知道别人的编号就能替他申诉。
            owner = self._session_user(self._given_token())
            if user_id and owner and user_id != owner:
                raise SubmissionError("invalid_appeal", "只能替自己申诉", status=400)
            user_id = user_id or owner or ""
        conn = self.ctx["conn_factory"]()
        try:
            return store.create_appeal(conn, submission_id, user_id=user_id or "",
                                       reason_text=reason or "", target_assertion=target)
        except store.StoreError as exc:
            # 用消息分流而不是给 StoreError 派生子类：这三句话是给人看的、也稳定，
            # 而为三个错误码各造一个异常类，只会让 store 层多背一层协议知识。
            message = str(exc)
            if "还没落库" in message:
                raise SubmissionError("not_found", message, status=404) from exc
            if "已经在队列里" in message:
                raise SubmissionError("appeal_already_pending", message, status=409) from exc
            raise SubmissionError("invalid_appeal", message, status=400) from exc
        finally:
            conn.close()

    def _send_appeals(self, submission_id: str) -> None:
        """一份提交的申诉链（含历史，按提交先后）。

        **提交不存在时 404，不返回空数组**——与 `_send_reappraisals` 同一条理由：
        空数组的语义是"交过、没申诉过"；混成一样，"id 拼错了"会显示成"没人有异议"。
        """
        if not submission_id:
            raise SubmissionError("bad_request", "缺 submission_id", status=400)
        if not self._report_token_ok(submission_id):
            raise SubmissionError("not_found", "没有这份记录", status=404)
        conn = self.ctx["conn_factory"]()
        try:
            store.load_report(conn, submission_id)          # 兼做存在性检查
            self._send(200, {"submission_id": submission_id,
                             "appeals": store.load_appeals(conn, submission_id)})
        except store.StoreError as exc:
            raise SubmissionError("not_found", str(exc), status=404) from exc
        finally:
            conn.close()



def bootstrap(db_path: str | Path, registry: TaskRegistry) -> None:
    """建库 + 种子导入（幂等）。技能 / 错误模式 / 任务三类种子都从仓库里的真相源读。

    **25 条任务注册包在一个事务里（2026-11-23，B-36）**：`register_task` 各自带
    `atomic()`，逐条调用就是 25 次真正的事务提交 = 25 次 fsync。实测本机一条 60ms，
    25 条 1.5 秒，而每次建临时库都要付——那是测试里最大的一笔固定开销。
    外层再套一个 `atomic()` 后，内层 savepoint 嵌套、只有最外层 `RELEASE` 落盘，
    语义反而更严：以前中途失败会留下"前 k 条已注册"的半成品库，现在全有或全无。
    """
    conn = store.connect(db_path)
    try:
        store.init_db(conn)
        store.register_skills(conn)
        store.register_patterns(conn)
        with store.atomic(conn):
            for tid, _task in registry.items():
                store.register_task(conn, registry.path_of(tid))
    finally:
        conn.close()


def make_server(db_path: str | Path, *, host: str = "127.0.0.1", port: int = 0,
                tasks_dir: str | Path = TASKS_DIR, quiet: bool = False,
                bootstrap_db: bool = True,
                admin_token: str | None = None,
                max_calls: int = hosting.DEFAULT_MAX_CALLS,
                web_root: str | Path | None = WEB_DIST) -> ThreadingHTTPServer:
    """构造（但不启动）服务。`port=0` 由系统分配——测试据此拿真实端口，不猜。

    `admin_token` 决定**托管会话是否启用**：不给就没有 `/sessions` 这条路由（403），
    而不是给一个默认口令。默认关闭是刻意的——这条路由能开新会话，等于能消耗服务器资源，
    上线时忘了配口令比忘配数据库危险得多。

    `web_root` 是 React 构建产物（默认 `web/dist`）。传 `None` 或目录里没有
    `index.html` 时，`/` 会回一段构建说明，接口与做题页不受影响。
    """
    registry = TaskRegistry(tasks_dir)
    hint_catalog = hints.load_catalog(tasks_dir)
    if set(hint_catalog) - set(registry.ids()):
        raise hints.HintError("提示目录引用了未注册任务")
    if bootstrap_db:
        bootstrap(db_path, registry)

    def conn_factory():
        return store.connect(db_path)

    server = ThreadingHTTPServer((host, port), _Handler)
    server.daemon_threads = True
    sessions = None
    if admin_token:
        sessions = hosting.SessionRegistry(tasks_dir, conn_factory=conn_factory,
                                           max_calls=max_calls)
    server.ctx = {  # type: ignore[attr-defined]
        "registry": registry,
        "conn_factory": conn_factory,
        "db_path": str(db_path),
        "quiet": quiet,
        "sessions": sessions,
        "hints": hint_catalog,
        "admin_token": admin_token,
        "web_root": str(web_root) if web_root else None,
        "login_throttle": auth.LoginThrottle(),
    }
    return server


def serve(db_path: str, *, host: str = "127.0.0.1", port: int = 8080,
          quiet: bool = False, admin_token: str | None = None,
          max_calls: int = hosting.DEFAULT_MAX_CALLS,
          web_root: str | Path | None = WEB_DIST) -> int:
    server = make_server(db_path, host=host, port=port, quiet=quiet,
                         admin_token=admin_token, max_calls=max_calls,
                         web_root=web_root)
    real_host, real_port = server.server_address[:2]
    print(f"listening on http://{real_host}:{real_port}  (db={db_path})")
    print(f"tasks: {server.ctx['registry'].ids()}")  # type: ignore[attr-defined]
    web_ready = bool(web_root) and (Path(web_root) / "index.html").is_file()
    if web_ready:
        print(f"web UI:  http://{real_host}:{real_port}/")
    else:
        print("web UI:  未构建（cd web && npm ci && npm run build）")
    if admin_token:
        print(f"托管会话已开：每个会话最多 {max_calls} 次调用")
        print(f"  开一个：curl -X POST -H 'X-Admin-Token: <口令>' "
              f"-d '{{\"task_id\": \"dbg-001-order-report\"}}' "
              f"http://{real_host}:{real_port}/sessions")
    else:
        print("托管会话未开（加 --admin-token 才开）")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")
    finally:
        server.server_close()
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="M1 / B-02：黑盒提交服务")
    ap.add_argument("--db", default="arena.db", help="SQLite 文件路径（不存在会自动建）")
    ap.add_argument("--host", default="127.0.0.1",
                    help="绑定地址；默认只绑本机——当前没有鉴权，不要绑 0.0.0.0")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--quiet", action="store_true", help="不打印每条请求日志")
    ap.add_argument("--admin-token", default=None,
                    help="开了它才启用托管会话（/sessions）。不给=不开，不是给默认口令")
    ap.add_argument("--max-calls", type=int, default=hosting.DEFAULT_MAX_CALLS,
                    help="每个会话最多允许多少次工具调用")
    ap.add_argument("--web-dir", default=str(WEB_DIST),
                    help="React 构建产物目录；默认 web/dist，不存在时 / 返回构建说明")
    args = ap.parse_args(argv)
    return serve(args.db, host=args.host, port=args.port, quiet=args.quiet,
                 admin_token=args.admin_token, max_calls=args.max_calls,
                 web_root=args.web_dir)


if __name__ == "__main__":
    raise SystemExit(main())
