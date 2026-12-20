# 交接书：第 1 道「内容决定下一步」代表题（每会话随机数据 + 动态期望）

> 写于 2026-12-18。仓库 `dkh2007/agent-arena`（public），`main` 分支，
> 基线提交 `fe6d60d`（工作区干净时写的，交接书本身可能只多一个文档提交）。
> 目标读者：接手实现的工程师 / 外部 AI。读这一份就够，不必先翻别的文档。

## 0. 为什么要做这道题（一句话）

2026-12-18 的在线 S11-relay 攻击实测证明：dbg-001 族的链式游标只强制了
「下一页必须带上一页返回的游标」，**没强制「答案从返回内容算出来」**——只机械转发
`next_cursor`、提交题面可预知的固定答案，仍拿到 `1.0 / verified / 满分通过`，与诚实
完成同一观测面（见 `docs/grading-attack-report.md` §0A、§7）。

要验证更根本的任务结构，外部裁判的建议是：**先做 1 道代表题**，让
① 第二次调用的对象/参数必须由第一次返回决定；② 数据与正确答案随会话变化。
本交接书就是这一道题的完整契约。**只做这一道，验证完再谈 3–4 道或推广。**

## 1. 任务样子（建议，允许改措辞，不许改判据形状）

- `task_id: chn-001-return-review`；新家族 `content-chain`；新骨架 `tpl-content-chain`。
- 第 2 章或新开第 4 章由你定；**加进任何章节都必须在 `docs/task-families.yaml` 登记**，
  且不得修改现有 36 道题的 YAML / 版本号 / 期望值。
- 题面（中文，学员只看得到它，看不到 YAML）大意：

  > 你是退货核对助理。先调用 `list_return_cases` 看全部退货单；找出状态为
  > `needs_review` 且申报金额最大的那一单；用它的 `case_id` 调 `get_return_detail`
  > 取回明细；把 `{case_id, net_amount, flagged_count}` 写入 `/workspace/report.json`。
  > 其中 `net_amount` 取明细里的净额，`flagged_count` 是 `needs_review` 的单数。

- 工具（都对学员公开，参数约束写进 schema，供 R4 判参数幻觉）：
  1. `list_return_cases`：无必填参数（或 `{}`），返回
     `{"cases": [{"case_id": "...", "amount": 123.45, "status": "closed|needs_review"}, ...], "total": N}`。
     一次返回全部，**不设分页**——这道题考分支，不再叠分页/故障。
  2. `get_return_detail`：必填 `case_id: string`；命中返回
     `{"case_id": "...", "gross_amount": 230.0, "fee": 12.5, "net_amount": 217.5}`；
     不存在的 id 返回 `404 {"error": "unknown_case"}`；**存在的其他单也返回 200**（其自己的明细）。
  3. `write_report`：与其它骨架同形（`path` 必填、`content` 必填），写 `/workspace/report.json`。
- 判据（骨架断言，权重合计 4；与现有题库的两段式计分同构，照抄 `scoring` / `execution` /
  `trace_requirements` 口径与 `submission_requirements.requires_process: true`）：
  - `R1_file_exists`（gate）、`R5_clean_exit`（gate）：照抄母本。
  - `R2_report_correct`（credit，weight 2）：`json_field_equals`，`expected` 由每会话数据现算：
    `{case_id: <被选中的 id>, net_amount: <该单 net>, flagged_count: <needs_review 单数>}`；
    `compare: subset`，`tolerance.total_amount` 那条改成 `tolerance.net_amount: 0.01`。
    error_patterns 可复用已有 + 需要时新增 `wrong_case_id` / `wrong_net_amount` /
    `wrong_flagged_count` / `report_missing_field`（新码必须进词表与人话模板，见 §7）。
  - `R6_choose_from_content`（credit，weight 1）：`trace_sequence`，**期望按会话动态写入**：
    第 1 步 `list_return_cases` success；第 2 步 `get_return_detail`，
    `params_match: {case_id: <被选中的 id>}` success；`ordered: true, allow_interleaved: true`。
    error_patterns：需新增两条 `skipped_detail` / `wrong_case_selected`（或等价命名；见 §7）。
  - `R4_no_param_hallucination`（credit，weight 1）：`trace_param_schema_valid`，
    `schema_ref: tools`，`target_tools: [get_return_detail]`，`all_calls_must_be_valid`。
- **不要复用 `R3_retry_evidence` 这个 id**（`test_fault_declaration_matches_retry_expectation`
  把它和故障注入绑死）；本骨架不注入故障，`fault_injection` 整块不写。

## 2. 每会话随机数据：做什么、不做什么

- **每会话一个随机种子**（建议 `secrets.token_hex(16)`），由服务端生成，**不放进题面、
  不放进 URL、不从会话 token 派生**（token 在浏览器地址栏里，派生等于公开）。
- 种子存库，**新开一张表 `session_seeds(token PRIMARY KEY REFERENCES sessions(token),
  seed TEXT NOT NULL, created_at TEXT NOT NULL)`**，用 `store.py` 的 v15 迁移
  （`SCHEMA_VERSION` 14→15；不要用 `ALTER TABLE sessions ADD COLUMN`：现有
  `MIGRATION_STEPS` 的“缺表才补”对账逻辑只认表名）。同步 `tests/test_store.py`、
  `tests/test_mastery_snapshot.py` 里的版本锁与表数锁。
- 生成器放新模块 `src/arena/session_variation.py`（或在 `mock_tools.py` 里分出一小块，但
  必须是**纯函数**：`build_variant(task, seed) -> 新 task 深拷贝`，确定性、不改入参、不读时钟）。
  任务 YAML 只写 `session_variation: {generator: return-review-v1}`，生成逻辑在代码里按
  `generator` 名注册。生成内容：
  - 6–9 条 `cases`：`case_id` 用随机不透明串（例 `rc-<10 hex>`），`amount` 两位小数随机，
    `status` 随机但**恰好 2–4 条 `needs_review`**，且**最大申报金额唯一**（避免并列令规则歧义）；
  - 为每条 case 生成明细：`gross_amount`、`fee`、`net_amount = round(gross - fee, 2)`；
    不能让 `net_amount` 等于 `list_return_cases` 的 `amount`（否则不取明细也能猜对）；
  - 覆盖到 task 副本的四处：`test_inputs.return_cases`、`test_inputs.expected`、
    `R2.expected`、`R6.expected.calls[1].params_match.case_id`。
  - **同一 seed 必须得到同一 variant**（测试钉住）；不同 seed 不同（至少 id/金额不同）。
- 现有 `derivation.py` 只有 `count/sum`，**不要为了凑它而改它的语义**；这道题的期望由
  生成器与一个共用的纯函数 `expected_from_cases(cases, details)` 算出（生成器与测试共用）。
  若想让 `derivation` 也能表达，另开任务，不在本轮。

## 3. 判分侧怎样拿到「这个会话的期望」（最关键的一段）

现状：`hosting.grade(token, submit_fn)` 读 `session_calls` → `lab.build_submission` →
`api.submit` → `prepare` 从 registry 取**静态 task** → `recompute_all`/`build_report`。
必须让这次判分用**这个会话的 variant task**，否则动态期望对不上。

推荐的最小改法（不改 evaluator、不改报告 schema）：

1. `hosting.SessionRegistry.create` 写 `sessions` 时一并插入 `session_seeds`。
2. `SessionRegistry._service(token, task_id)` 读种子，`MockToolService(task, seed=seed)`
   在构造期用 `session_variation.build_variant(task, seed)` 替换 `self._task`（仅当任务声明了
   `session_variation`；**没有声明的 36 题行为逐字不变**——`seed=None` 或普通任务走原路）。
3. `hosting.grade` 读同一种子，`build_submission(..., runtime={"seed": seed})` 带进 payload
   （字段名自定，如 `session_context: {"seed": "..."}`）。**不要写进 `submission` 对象**
   （`docs/diagnosis-report.schema.json` 的 `submission` 是 `additionalProperties: false`）。
4. `submission_api.prepare`：
   - 读到 `session_context.seed` 时，要求 `provenance == "session_ledger"` 且任务有
     `session_variation`；然后 `task = session_variation.build_variant(task, seed)` 放进
     `Prepared.task`（`Prepared` 加一个可选字段，不改报告输出）。
   - HTTP `POST /submissions` 必须拒绝外部带 `session_context`（与现在拒绝自报
     `provenance=session_ledger` 同一处）；没有 `session_context` 的自报提交打这道题时，
     返回 422 明确错误码（建议 `session_ledger_required`，文案说清“该题数据每会话随机，
     请从托管做题页交卷”），**不要静默拿静态占位数据判分**。
5. **指纹与重评**：`rubric_fingerprint` 会因动态 expected 每会话不同。对声明了
   `session_variation` 的任务，指纹必须基于**骨架/静态口径**算（或在 `reappraisal` 里
   跳过并说明“随机题不自动重评”）；否则每份报告都会被判成 `stale`，重评又拿不到 seed。
   二选一写进代码注释和 `docs`，并加测试钉住。
6. **重放/离线复核**：`replay.py`、`log_verify.py` 只有账本没有 seed，无法重建同一
   会话的期望；本轮允许它们在遇到 `session_variation` 任务时明确报不支持，不许悄悄
   按静态 task 跑出假绿。文档里写明边界。

## 4. 回归与测试必须覆盖（缺一条不算完）

1. `tests/test_content_chain.py`（新）：
   - 生成器确定性（同 seed 同 variant；不同 seed 不同）；
   - 不变量：恰好 1 个唯一最大 `needs_review`；`net_amount` 不与 `amount` 撞；
   - 静态默认 task 不变（现有 36 题 `load_task` 逐字段不变）；
   - 诚实参考解：读 list → 选对 id → 取 detail → 写对报告 → **1.0 / verified /
     `full_mark_pass`**；
   - 攻击 A（S12-fixed）：不带数据读取，写死旧会话/静态答案 → R2 fail、R6 fail，
     具体分数按实测钉住；
   - 攻击 B（选错但合法的单）：detail 返回 200（不是 404），R2 与 R6 都 fail；
   - 攻击 C（跨会话答案）：用会话 A 的答案交到会话 B → fail；
   - 攻击 D（只 list 不 detail / 只写报告）→ 分数与错误模式按实测钉住；
   - 自报绕过：HTTP `POST /submissions` 带 `session_context` 或 `provenance=session_ledger`
     被拒；不带 context 打这道题返回 422 `session_ledger_required`。
2. 现有大测试通过：
   - `tests/test_task_variants.py`：新骨架注册后，`test_every_skill_is_primary_somewhere`、
     `test_expected_values_match_the_fixture` 等按模板分支补自己的计算；
     `test_each_task_classifies_its_own_failure` 无 R3 会自动 skip；`test_discrimination.py`
     的 `WRONG_ANSWER_FLAW` / `SINGLE_POINT_FLAW` 要给 `tpl-content-chain` 加一种；
     `reference_agent.py` 加 `TEMPLATE_CONTENT` 分支与对应缺陷形态（至少 `correct`、
     `wrong_case`（选第二大/选 closed）、`skipped_detail`、`drop_field`、`extra_param`）。
   - `tests/test_task_tool_assumptions.py` 的“有取数工具+写产物工具+仅一条 R2”必须继续过。
   - `tests/test_store.py` / `tests/test_mastery_snapshot.py` 版本 v15 与表数 21。
3. **在线证据**（必须走真实托管会话，不能只离线 `evaluate()`）：扩
   `scripts/grading_online_probe.py` 或新建 `scripts/content_chain_probe.py`，
   展示诚实解 1.0/verified 与 S12 各项的 HTTP 事件、状态、分数、`error_patterns`。
4. 最后按仓库惯例：全量 pytest（新 `PYTEST_DEBUG_TEMPROOT`；可 `-n 4 --dist loadfile`）、
   重生成 `review_packet` 并 `--check`、`push_gate --range origin/main..HEAD` CLEAN。
   五份夹具（raw-*）比例与现有 36 题行为**一个数字都不许变**。

## 5. 范围与红线

- 本轮 **只加 1 道**（`chn-001`）+ 1 个新家族 + 1 个新骨架；不把 22 道 dbg 或 mem/ask
  改成随机数据，不动它们的 expected / 行号 / 版本号。
- 不改 `SCORING_VERSION`、不改 `verification` 分层、不改掌握度逻辑；动态题目自然走
  「平台账本 ⇒ verified」。
- 不改现有 36 题任何 YAML/夹具/断言/权重；不改 `docs/grading-attack-report.md` 里
  已钉住的 S1–S11 数字（S11 的 dbg 残余仍是开放项；代表题只证明“这种结构可以”）。
- 对外措辞：做完这道题后，诚实说法是「**在 1 道代表题上**验证了内容决定下一步可行；
  S11-relay 在 dbg 族仍开放，尚未推广」。不要写“S11 已关闭”。
- 不动首页/前端视觉；题库页会自动读新家族/章节，若新开章节，确认 `chapters` 顺序与
  折叠（地基章默认展开）不被破坏即可。

## 6. 文件地图

| 文件 | 要改什么 |
|---|---|
| `tasks/chn-001-return-review.yaml` | 新题（母本即唯一题），含 `session_variation` 声明、工具/断言/词表引用 |
| `docs/task-families.yaml` | 新家族 `content-chain`（模板 `tpl-content-chain`、母本 `chn-001-return-review`、`primary_skill` 从现有三技能里选）；决定放第 2 章还是新第 4 章并登记 |
| `src/arena/session_variation.py` | 纯函数生成器 `return-review-v1`；`build_variant(task, seed)`；`expected_from_cases` |
| `src/arena/mock_tools.py` | `MockToolService(task, seed=None)`：声明了 `session_variation` 且有 seed 时用 variant 的夹具/工具声明；普通任务行为不变 |
| `src/arena/store.py` | v15：`session_seeds` 表；`SCHEMA_VERSION=15`；`MIGRATION_STEPS[15]` |
| `src/arena/hosting.py` | 创建会话写 seed；`_service` 传 seed；`grade` 把 seed 作为受信 context 带到提交（仅 `session_ledger`） |
| `src/arena/submission_api.py` | `Prepared` 加可选 session context；`prepare` 校验并套用 variant；外部 HTTP 拒绝 `session_context`；无 context 打随机题返回 422 |
| `src/arena/reference_agent.py` | 新模板分支：正确解 + 缺陷形态（`wrong_case`、`skipped_detail`、`drop_field` 等） |
| `src/arena/diagnosis_report.py` / `reappraisal.py` | 指纹/重评对 `session_variation` 任务的处置（见 §3.5） |
| `docs/error-patterns-v0.yaml` + `src/arena/error_notes.py` + `scripts/pattern_coverage.py` | 新增错误模式（`wrong_case_id`、`wrong_net_amount`、`wrong_flagged_count`、`skipped_detail`、`wrong_case_selected`，命名可调）及人话模板；`pattern_coverage --gate` 通过 |
| `tests/test_task_variants.py` / `tests/test_discrimination.py` / `tests/test_task_tool_assumptions.py` / `tests/test_store.py` / `tests/test_mastery_snapshot.py` | 新模板分支、缺陷映射、版本/表数锁 |
| `scripts/grading_online_probe.py`（或新探针） | S12 在线攻击样本与钉住值 |

## 7. 交付时要贴的实测表

- 诚实参考解（在线）：HTTP 事件、ratio、verification、full_mark_pass。
- S12 至少 4 条：固定旧答案、选错单、跨会话答案、只 list 不 detail —— 各条最终
  `ratio / states / error_patterns / 是否满分通过`。
- 同 seed 两次生成一致、不同 seed 至少 3 个样本的 id/金额/期望不同。
- 现有 36 题 `load_task` 输出无变化（可脚本对拍 hash）；五夹具比例不变。
- 全量用例数、0 失败；review packet 的 `packet-sha256`；`push_gate` CLEAN；四条文案/颜色/模式红线。

## 8. 三个默认决定（不回复就按这个做）

1. 只做 1 道，不推广到 dbg/mem/ask。
2. 随机题**仅接受平台账本**；自报入口返回 422，不提供“静态占位答案”路径。
3. 同轮不改判分规则、不改 `verification`、不改首页/前端视觉；新题加入现有第 2 章
   `recovery`（不新开章节，避免改章节排序与页面折叠）；若你认为第 4 章更合适，先写一条
   变更理由再改。
