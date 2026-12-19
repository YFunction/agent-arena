# 接入你的 Agent（外部 Agent 协议 v1）

> 定位：**Agent 接入与评测**，不是在线判题。用户在本地写自己的 Agent（代码、自己的模型与
> 密钥），平台提供题目契约、受控工具、服务端调用账本与判分报告。平台不托管运行 Agent，
> 也不声称已经提供沙箱执行。

## 一条会话的完整流程

1. 用户拿到一条会话令牌（做题链接 `/s/<token>` 里的那串字符）。
2. Agent 用 `Authorization: Bearer <会话令牌>` 调 `GET /agent/manifest` 取题。
3. Agent 按 `tools` 里的 JSON schema 调 `POST /agent/tools/<name>`；每次调用由服务端
   连续编号并写入 `session_calls` 账本，**先落库再返回**。
4. 非 2xx 状态码与响应体**原样返回**（例如 500 是考点、400 `invalid_limit` 是参数越界），
   平台不自动重试。
5. 产物通过题目声明的 `write_report` 工具提交：`{"path": "...", "content": "..."}`；
   服务端随调用账本记录产物，并在 `/agent/status` 给出 `bytes` 与 `sha256`。
6. 用户本人在浏览器做题页确认「交卷」。交卷后同一会话再调工具返回
   `409 session_submitted`，避免替换产物或继续改状态。

## 接口

所有接口令牌只放 `Authorization` 头，**不接受 `?token=`**。

| 方法与路径 | 作用 | 主要错误 |
|---|---|---|
| `GET /agent` | **免令牌**入口说明：全部端点、鉴权方式、流程 | — |
| `GET /agent/docs` | **免令牌**协议说明（本文档 Markdown，JSON 包装） | — |
| `GET /agent/manifest` | 题面、工具 schema、调用限制、产物通道、公开判分范围 | `401 agent_auth_required` / `agent_auth_invalid` |
| `POST /agent/tools/<name>` | 调一次工具；状态码原样透传 | 工具自身的 4xx/5xx；`401` 同上；`409 session_submitted`；`429 session_exhausted` |
| `GET /agent/status` | `used` / `max_calls` / `submitted` / `errors_recorded` / 产物 `path`、`bytes`、`sha256` | `401` 同上 |

`manifest` 由 `public_task` 与任务 `execution` / `submission_requirements` 生成
（`src/arena/agent_contract.py`），不手写第二份：

- `contract_version`: `arena-agent-1`
- `task`: `task_id`、`task_version`、`title`、`domain`、`scenario`、`difficulty`、`family_id`、
  `primary_skill_id`、`secondary_skill_ids`、`levels_total`、`judges`
- `tools`: `[{name, description, parameters}]`，参数只含 `name/type/required/description/minimum/maximum`
- `limits`: `max_calls`、`invoke_timeout_seconds`、`platform_retry`；若本题有「写进口径、
  不写进 schema」的运行时上限（ask 族的分页上限），另给 `policy_bounds` 明确列出
  `{tool, parameter, declared_in_schema: false, note}`——**只说存在，不给数值**，值要用
  `ask_policy` 问
- `submission`: `requires_process`、`artifact_tool`、确认交卷的方式
- `protocol`: 认证、相对路径、非 2xx 口径、账本说明；带 `base_url` 时补
  `endpoints` 绝对地址（`manifest` / `tools` / `status` / `discovery` / `docs`）

关于 `invoke_timeout_seconds`（如 dbg-008 的 2 秒）：它约束的是**平台内置执行器**
从开始到收尾的墙上时间。外部 Agent 走会话账本交卷时，平台不按墙上时间掐断
（终态按正常结束记），因此网络抖动不会误杀；该字段在外部 Agent 路径上只作参考。

刻意不进 manifest：`rubric_gate`、`rubric_credit`、`scoring`、`test_inputs`、`fault_injection`、
`mock`、`expected`、`derivation`。`tests/test_agent_contract.py` 对全库 37 题逐题锁住不泄露与一致性。

## 薄客户端与最小模板

- `sdk/arena_agent_client.py`：仅标准库，负责取 manifest、带 Bearer 调工具、原样返回非 2xx、
  通过 `upload_artifact` 提交产物、查状态。
- `examples/agent_template.py`：只接通协议并打印题面/工具/状态，**故意不替用户做题**；
  分页、重试、参数推导、异常识别与规划逻辑由用户自己补全。

```python
from sdk import ArenaAgentClient

client = ArenaAgentClient("http://124.70.66.219:8091", token="<会话令牌>")
manifest = client.manifest()
status, body = client.call_tool("fetch_orders", {"offset": 0, "limit": 10})
status, body = client.upload_artifact("/workspace/report.json", '{"valid_count": 17, "total_amount": 1837.99}')
print(client.status())
```

运行模板：

```bash
ARENA_BASE_URL=http://124.70.66.219:8091 ARENA_TOKEN=<会话令牌> python examples/agent_template.py
```

## 页面入口（2026-12-18）

做题页（侧栏「接入 Agent」）现在以「接入你的 Agent」为主入口：

- 接口地址、会话令牌（默认打码，可显示/复制）、三个端点与鉴权头；
- 「检查连接」：用当前令牌请求 `/agent/manifest` 与 `/agent/status`，逐项显示
  鉴权、契约版本、题目是否一致、工具 schema 数量与账本状态；
- 最小 Python 骨架（复制时自动填入当前地址与令牌）；
- 「实时调用记录」：每 4 秒静默刷新账本，显示已用次数、错误数、产物路径/字节数/sha256，
  以及每条调用的状态码与响应体；
- 交卷仍由本人在页面确认；
- 现成 AI 说明（`prompt.txt`）、粘贴版、旧版做题页与手动调工具收进「兼容入口」，默认折叠。

## 这一版不包含 / 已知边界

- **不托管运行**：没有代码上传后的沙箱执行，Agent 在用户本机跑；平台只记录它打到
  `/agent/tools/*` 的调用。
- **令牌**：仍是一会话一令牌，暂无有效期、轮换与细粒度 scope；撤销靠删除会话。
- **交卷**：只支持本人在网页确认，不开放 Agent 自动交卷接口。
- **随机化 / 防硬编码**：内容链代表题 `chn-001-return-review` 已是每会话随机数据 +
  按返回内容选单 + 动态期望；其余题尚未全部迁移到运行随机化，下一步按建议先扩 1 道失败
  重试题与 1 道交接题。
- **兼容入口**：`/s/<token>/tools/*`、粘贴版与 `prompt.txt` 仍保留（引导模式），但默认
  产品叙事以「接入你的 Agent」为主。
