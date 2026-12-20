# Agent Arena 学习闭环：后端分步实施与前端接口

> 2026-12-02。Agent Arena 的任务、真实工具调用、确定性断言、诊断报告、掌握度与复习调度是主线；ICPC Bench 只提供“练习工作流可持续使用”的产品启发。此文件区分**已实现**和**待实现**，不把接口草案当成已上线功能。UI 留到后续。

## 共通约束

- 学习者端以 `/s/{token}` 中的高熵 token 作为凭证；服务端从 token 取得 `user_id`，请求体不接受自报的 `user_id`。无权访问统一返回 404。
- 管理端延续 `X-Admin-Token`，不把评分 YAML 的 `rubric`、`test_inputs`、`fault_injection` 提前发给学习者。报告只在交卷后可读。
- 所有 JSON 错误统一为 `{"error":{"code":"...","message":"..."}}`；创建返回 201，幂等重试返回 200。
- 前端只使用这里列出的 DTO 和既有 `/tasks`、`/s/{token}/tools/{name}`、`/s/{token}/submit`、`/submissions/{id}?token=...`。状态与分数由服务端计算，前端不重算。

## 第 1 步：报告接下一次练习、到期复习接真实作答（已实现）

先把报告里的“下一道”和复习提醒变成可领取的新会话。会话沿用同一匿名 `user_id`，来源记录在 `practice_links`，可查是从哪份报告或哪条复习项开始的。领取不修改成绩、FSRS 卡或复习状态；新会话交卷才形成能力证据。现有网页的“做完了”仍是手动关闭入口，后续 UI 应使用领取接口。

### `GET /s/{token}/practice`

响应 200：

```json
{
  "source_submission_id": "sub-...或null",
  "next": {"task_id": "dbg-003-purchase-report", "title": "...", "difficulty": 2},
  "review": {"today": [{"review_id": "...", "task_id": "...", "task_title": "..."}], "empty": false}
}
```

`next` 仅在源会话已交卷且同族恰有下一档任务时给出，否则为 `null`。`review` 复用现有提醒 DTO；新用户没有复习记录时为 `null`。`today` 已由服务端应用到期时间和每日上限；完整字段见 `src/arena/reminder.py`，前端只依赖这里点名的字段。

### `POST /s/{token}/practice/start`

请求仅支持下面两种严格 JSON 形状：

```json
{"kind":"next"}
```

```json
{"kind":"review","review_id":"..."}
```

响应 201（首次）或 200（重复领取）：

```json
{
  "session": {"token":"...","task_id":"...","user_id":"...","max_calls":120,"used":0,"created_at":"...","submission_id":null},
  "url": "http://127.0.0.1:8080/s/...",
  "source": {"kind":"review","submission_id":"sub-...或null","review_id":"...或null"},
  "reused": false
}
```

前端凭 `session.token` 进入做题，后续调用和交卷仍走原有接口。同一源会话的 `next` 重试、同一复习项的 `review` 重试均返回原会话。`next` 无目标返回 409 `no_next_task`；复习项不属于本人、未到期、超出今日上限或已被手动关闭且未领取时返回 404 `review_unavailable`；错误字段返回 400 `bad_request`。重复领取已开始的复习项，即使完成后也能取回原会话。

验收：真实 HTTP 链路验证未交卷/已交卷、本人/他人复习项、重试、同一学习者身份、数据库迁移和未泄露评测配置。对应 `tests/test_submission_api.py` 与 `tests/test_store.py`。

## 第 2 步：证据地图（已实现）

目标是让每个诊断结论能追到**已有**的调用和断言证据，不增加第二套评分。服务端以 `submissions.trace` 和生效报告的 `assertion_results` 为唯一输入，产出适合 UI 的扁平只读数据；重评后按生效报告刷新。

`GET /s/{token}/evidence`：未交卷 409 `nothing_to_grade`；200 响应 `{submission_id, scoring_version, trace_available, calls:[{call_index,name,status,http_status}], assertions:[{id,title,state,error_patterns,call_indices,observed,note}], unlinked_assertion_ids:[], unresolved_call_indices:[]}`。`call_indices` 只从断言观测证据中显式写出的 `call_index` / `call_indices` 得来，并与报告中合法的调用编号求交集。无法建立关联的断言列入 `unlinked_assertion_ids`；证据引用了报告中不存在的编号则列入 `unresolved_call_indices`。两者都不影响既有判分。没有可信 trace 时 `trace_available=false`、`calls=[]`，不拿半截轨迹冒充完整证据。验收覆盖缺 trace、重评读取和脱敏字段。

## 第 3 步：分层提示（后端接口已实现；提示内容先覆盖示范题）

提示属于任务作者资产，不由模型临时编造。首版资产放在 `tasks/hints/{task_id}.json`，每题三个层级；目前只为 `dbg-001-order-report` 写了示范内容，其余任务返回不可用，作者应逐题补写并审核泄露风险。每级只讲检查方向、可操作步骤或回顾问题，交卷前不透露标准答案及隐藏测试数据。提示的级别、文本快照和领取时间记录在 `session_hints`，不改变现有分数；是否计入研究指标单列分析。

`GET /s/{token}/hints` → `{levels:[{level,available,used}]}`；`POST /s/{token}/hints/reveal` 请求 `{level:1|2|3}` → `{level,text,revealed_at,reused}`。首次领取 201，重复领取同一级 200 并返回库里的原文；越级 409 `hint_out_of_order`，任务没有作者提示 409 `hint_unavailable`，非法级别 400 `bad_request`。提示不消耗工具调用预算。验收覆盖越级、幂等、落库及未在可用状态中泄露提示正文。

## 第 4 步：陌生变体与迁移验证（已实现）

从现有 `variant_meta.family_id`、`difficulty`、`kind` 和任务骨架选题，不另造题目。记录某用户是否曾在该任务上提交；推荐“陌生变体”时排除已做过的任务，并固定候选排序以便复现。迁移成功只根据新任务的确定性评分与门禁判定，不从回忆或点击推断。

`GET /s/{token}/transfer` → `{status:"not_submitted"|"available"|"started"|"no_candidate",candidate:{task_id,title,difficulty}|null,criterion}`；`POST /s/{token}/transfer/start` 请求 `{}`，响应沿用第 1 步的 `{session,url,source,reused}`，`source.kind="transfer"`。开始后候选固定，不会因新提交而跳到另一题。`GET /s/{token}/transfer/result` → `{submission_id,passed,criterion,score_ratio}`；新会话未交卷时 409 `nothing_to_grade`。选题与“通过”规则在 `src/arena/transfer.py`，前端不定义阈值。

## 第 5 步：真实数据供 Android 等前端消费（后端接口已实现）

已有静态 Android 页面中的演示数据后续应逐页替换为同一用户的服务端数据。`GET /s/{token}/dashboard` → `{learner:{user_id},latest_submission:{submission_id,task_id,score_ratio}|null,skill_states:[{skill_id,name,p_raw,updated_at}],review:{today,empty}|null,recent_sessions:[{token,task_id,submitted}]}`。所有字段来自现有提交、生效报告、掌握度快照与复习调度；没有数据返回空数组或 `null`。`p_raw` 是未做时间衰减的快照值，前端不可把它标成“此刻记忆强度”；若需要 `p_effective`，须在后续增加带显式 `as_of` 的读接口。Android 接线与离线/重连处理留到 UI 阶段。

## 第 6 步：任务质量与实验看板（后端接口已实现，管理端）

把 `authoring` 静态检查、真实提交覆盖、断言四态分布、无法归因项、重评/仲裁和任务版本集中起来，供作者发现坏题与不稳定判据。不同用户之间的成绩比较不在此步引入。

`GET /admin/tasks/quality?task_id=...`（`X-Admin-Token`）→ `{task_id,task_version,authoring_findings:[{level,message}],submission_count,total_submission_count,submission_versions:{版本:数量},assertion_counts:{pass,fail,blocked,unscored},unattributed_pattern_count,appeal_count_all_versions,reappraisal_count_all_versions}`。无口令 403，未知任务 404。断言四态与未归因模式仅聚合**当前任务版本**的生效报告；`submission_versions` 列出历史与未声明版本的样本量；申诉/重评计数明确为全版本。接口返回原始数量，前端不要在样本过少时画“趋势”或做跨用户排名。

## 实施顺序与门槛

`web/` 已接上本文件的真实接口：React 工作台在 `/s/{token}/app` 自动读取会话，展示概览、报告、复习、证据、提示与迁移任务；领取下一题后会切换到新会话，交卷返回后自动刷新。后端直接托管 `web/dist`（同源，无需 CORS；也给 Android WebView 开了跨源读取），开发服务器仍用 `/api` 代理。逐页接线遵循本文件的响应形状，**不新增“缺字段就用样例”的回退**：核心请求失败会显示错误与重试入口。

实施顺序为 1→2→4→5→6→3。六步的后端接口均已接通；第 3 步仍需作者为其他任务逐题补提示内容，不能自动从判分配置生成。UI 接线留到后续。每步的逻辑、HTTP 和真实链路测试与本文一起维护。
