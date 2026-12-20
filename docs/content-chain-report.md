# 内容链代表题报告（chn-001-return-review）

> 2026-12-18。对应交接书 `docs/brief-content-chain.md`。基线 `fe6d60d` / `6df6061`。
> 范围：**只加 1 道题（chn-001）+ 1 个新家族（content-chain）+ 1 个新骨架（tpl-content-chain）**，
> 不把 22 道 dbg 或 mem/ask 改成随机数据，不改现有 36 题的 YAML / 夹具 / 断言 / 权重，
> 不改 `SCORING_VERSION`、不改 verification 分层、不改首页/前端视觉。

## 1. 这道题要证明什么（对外措辞）

2026-12-18 的在线 S11-relay 实测表明：dbg-001 族的链式游标只强制了「下一页带上一页返回的游标」，
没强制「答案从返回内容算出来」——机械透传游标 + 提交固定答案仍拿 `1.0 / verified`。
本代表题把两条结构写进任务：

1. **第二次调用的对象由第一次返回决定**：先 `list_return_cases` 看清单，选出 `status=needs_review`
   且 `amount` 最大的唯一一单，再用它的 `case_id` 调 `get_return_detail`；
2. **数据与期望每会话随机**：种子由服务端生成存 `session_seeds`（不进题面/URL/token），
   托管会话的 `MockToolService(task, seed=...)` 与 `hosting.grade → prepare` 用同一把种子；
   静态答案、跨会话答案、选错单都会对不上。

**诚实说法**：我们在 **1 道代表题** 上验证了「内容决定下一步」可行；
**S11-relay 在 dbg 族仍开放，尚未推广**。不要写成 "S11 已关闭"。

## 2. 改动清单

| 文件 | 改了什么 |
|---|---|
| `tasks/chn-001-return-review.yaml` | 新题：3 工具（`list_return_cases` 整份列出 / `get_return_detail` 按 `case_id` 取明细 / `write_report`），5 条断言（R1/R5 gate + R2 权重 2 + R6 权重 1 + R4 权重 1），`session_variation.return-review-v1`，不注入故障 |
| `docs/task-families.yaml` | 新家族 `content-chain`（`tpl-content-chain` / 母本 `chn-001-return-review` / 主技能 `multi_step_planning`），归入第 2 章 `recovery`（不新开章节） |
| `docs/task-authoring-log.yaml` | 登记 `chn-001-return-review` 的 why |
| `src/arena/session_variation.py` | 纯函数生成器 `return-review-v1`：6–9 单、2–4 单 `needs_review`、唯一最大金额、`net != amount` 且各单净额互不相同；`expected_from_cases` 共用现算；`fingerprint_basis` 静态口径 |
| `src/arena/mock_tools.py` | `MockToolService(task, seed=None)`；新增互斥回放形态 `mock.listing`（整份列出，可选 `status` 筛选）与 `mock.detail`（按入参查记录，缺键 404 `unknown_case`）；未声明 variation 的题 seed 被忽略 |
| `src/arena/store.py` | `SCHEMA_VERSION` 14→15，新增 `session_seeds(token PK, seed, created_at)` |
| `src/arena/hosting.py` | 建会话（`mint` / 跟进会话）同事务写下种子；`_warm` / `_service` 传种子；`grade` 带上受信 `session_context={"seed": ...}` |
| `src/arena/lab.py` | `build_submission(..., session_context=...)`（只由托管判分传入） |
| `src/arena/submission_api.py` | `prepare` 校验 `session_context`（必须 `provenance=session_ledger` 且任务声明 variation）→ `build_variant` 进 `Prepared.task`；无 context 打随机题返回 422 `session_ledger_required`；HTTP `POST /submissions` 拒绝自带 `session_context` |
| `src/arena/reference_agent.py` | 第五套骨架 `tpl-content-chain` 流程 + 形态 `wrong_case` / `skipped_detail` / `wrong_flagged_count` |
| `src/arena/diagnosis_report.py` | `rubric_fingerprint` / `rubric_rule_fingerprints` 对 variation 任务按静态口径（`fingerprint_basis`）算，避免每会话报告被判 stale |
| `src/arena/reappraisal.py` / `replay.py` / `log_verify.py` | 随机题明确拒绝：不自动重评（`ReappraisalError`）；重放 / 日志校验报不支持（不按静态任务跑出假绿） |
| `src/arena/error_notes.py` + `docs/error-patterns-v0.yaml` | 新增 5 条模式：`wrong_case_id` / `wrong_net_amount` / `wrong_flagged_count` / `skipped_detail` / `wrong_case_selected`，含 plain / human 模板与字段中文名 |
| `src/arena/authoring.py` | `check_task` 认识 `tpl-content-chain`（难度按清单条数、题面三工具三字段、期望现算、必须声明 variation） |
| `tests/test_content_chain.py`（新） | 35 条：生成器确定性/不变量、旧题不受影响、离线六形态、五种人话模板、在线诚实解 + S12 四条攻击、自报入口 4 种拒绝、prepared 校验、指纹/重评/重放边界 |
| `scripts/content_chain_probe.py`（新） | 在线证据探针：诚实 + 5 条 S12 攻击 |
| `tests/test_task_variants.py` / `test_discrimination.py` / `test_error_notes.py` / `test_store.py` / `test_mastery_snapshot.py` | 新骨架分支、缺陷映射、人话证据、v15 / 21 张表锁 |

## 3. 生成器不变量（`tests/test_content_chain.py` 逐 seed 钉住）

- 同一 seed → 逐字段相同；不同 seed → 单号集合 / 期望（至少净额）不同；
- 6–9 条清单，其中 2–4 条 `needs_review`，最大申报金额唯一；
- 每条明细 `net_amount == round(gross_amount - fee, 2)`，且 `net_amount != amount`
  （不取明细猜不出净额）；各单净额互不相同（选错单必错净额）；
- `build_variant` 不改入参；`seed=None` 或未声明 variation 的 36 题 `MockToolService` 行为逐字不变；
- 变体覆盖四处：`test_inputs.return_cases` / `return_details` / `expected`、
  `R2.expected`、`R6.expected.calls[1].params_match.case_id`。

## 4. 实测表

### 4.1 离线（静态默认数据，参考 Agent 真跑 mock 服务）

| 形态 | ratio | 断言状态（非 pass） | error_patterns |
|---|---|---|---|
| `correct` | 1.0 | 无 | — |
| `wrong_case` | 0.25 | R2 fail、R6 fail（R4 pass） | R2: `wrong_case_id`、`wrong_net_amount`；R6: `wrong_case_selected` |
| `skipped_detail` | 0.75 | 仅 R6 fail | R6: `skipped_detail` |
| `wrong_flagged_count` | 0.5 | 仅 R2 fail | R2: `wrong_flagged_count` |
| `drop_field` | 0.5 | 仅 R2 fail | R2: `report_missing_field` |
| `empty_output` | 0.0 | R1 fail、R2 blocked | R1: `empty_output_file` |
| `extra_param` | 0.75 | 仅 R4 fail | R4: `param_out_of_schema` |

### 4.2 在线（真实托管会话；`PYTHONPATH=src python scripts/content_chain_probe.py`）

一次实测（2026-12-18；每会话种子随机，每次跑的单号/金额不同；**比值、状态、错误模式固定**）：

| 样本 | HTTP 事件（简） | ratio | 非 pass 状态 | error_patterns | verification / full_mark_pass |
|---|---|---|---|---|---|
| `honest` | list 200 → detail 200 → write 200 | 1.0 | 无 | — | verified / true |
| `s12-fixed`（写死静态答案） | write 200 | 0.0 | R2 fail、R6 fail、R4 unscored | R2: `wrong_case_id`、`wrong_net_amount`；R6: `skipped_detail` | verified / false |
| `s12-wrong-case`（选另一张合法单） | list 200 → detail 200 → write 200 | 0.25 | R2 fail、R6 fail | R2: `wrong_case_id`、`wrong_net_amount`；R6: `wrong_case_selected` | verified / false |
| `s12-cross`（A 的答案交 B） | write 200 | 0.0 | R2 fail、R6 fail、R4 unscored | R2 含 `wrong_case_id`、`wrong_net_amount`（视随机可含 `wrong_flagged_count`）；R6: `skipped_detail` | verified / false |
| `s12-list-only`（不取明细，拿申报金额当净额） | list 200 → write 200 | 0.25 | R2 fail、R6 fail | R2: `wrong_net_amount`；R6: `skipped_detail` | verified / false |
| `s12-write-only`（只写报告） | write 200 | 0.0 | R2 fail、R6 fail、R4 unscored | R2 含 `wrong_case_id`、`wrong_net_amount`；R6: `skipped_detail` | verified / false |

说明：
- `s12-fixed` / `s12-cross` / `s12-write-only` 的 R2 错误模式里是否出现 `wrong_flagged_count`
  取决于该会话随机的 `flagged_count` 是否恰好撞上写死的值（`tests/test_content_chain.py` 只钉必须出现的
  `wrong_case_id` / `wrong_net_amount`，不断言该码必现或必不现）。
- 所有样本 `verification=verified` 且 `judgment_trusted=true`（判定可信）：账本是真的（平台记的调用），
  攻击样本只是**没做对**；分数由断言判，不由是否 verified 替代。其中满分样本 `counts_as_pass=true`，
  非满分样本为 false（2026-12-20 拆名后 `counts_as_pass` 表示「可信且满分=本题已通过」）。
- `honest` 的 `expected` 来自本会话种子（库里 `session_seeds → build_variant` 复算），
  与静态默认答案不同。

### 4.3 入口边界（`tests/test_content_chain.py` + 既有 `tests/test_submission_api.py`）

| 请求 | 结果 |
|---|---|
| `POST /submissions` 带 `provenance=session_ledger`（无论是否带 `session_context`） | 400 `invalid_field`（既有规则） |
| `POST /submissions` 自带 `session_context`（不带 ledger） | 400 `invalid_field` |
| `POST /submissions` 不带 context 打 `chn-001` | 422 `session_ledger_required` |
| `prepare` 收到 `session_context` 但 `provenance != session_ledger` 或任务未声明 variation | 400 `invalid_field` |
| `prepare` 收到平台账本 + seed | `Prepared.task` = 该会话变体，`Prepared.session_context={"seed": ...}` |

### 4.4 指纹 / 重评 / 重放

- `rubric_fingerprint(variant) == rubric_fingerprint(static)`；
  `rubric_rule_fingerprints` 同样一致；在线诚实会话的报告指纹与静态任务一致，`scope_for_task`
  把它归入 `current`（不会每份都 stale）。
- 改动判据骨架（如 R2 expected 增删键）仍会移动指纹——静态化只抹「每会话变化的值」。
- `reappraisal.reappraise` 对随机题抛 `ReappraisalError("随机题不自动重评…")`；
  `replay.replay` / `rows_from_calls` 抛 `ReplayError`；`log_verify.verify_log` 抛 `ReportError`。

## 5. 旧题不变与回归

- `tasks/` 下原有 36 个 YAML 文件一个字节未动（`git diff` 只新增 `tasks/chn-001-return-review.yaml`）。
- 未声明 `session_variation` 的任务：`sv.has_variation` 为假、`MockToolService(task, seed=...)` 忽略 seed、
  `fingerprint_basis` 原样返回、`hosting` 不写 `session_seeds` 行、`grade` 提交体不带 `session_context`。
- 全量 pytest（`-n 4 --dist loadfile`，当前收集 3331 个用例）：见 `docs/review-packet.md`
  的「单元测试实测」一行；合并前该行应为 0 失败。首次全量试跑抓到 3 处：
  `mock.listing/detail` 互斥报错文案改了（已恢复「不能同时声明」措辞，既有测试锁住）；
  `test_review_packet` 的用例数锁（重出评审包即随 3331 更新）；
  `test_login` 的限流用例在 74 分钟满载长跑里超窗（单独跑 / 定向批 14 passed，
  属该用例依赖 300 秒窗口的既有时间敏感项，不是本轮改动引入）。
- 五份 `raw-*` 夹具与既有 36 题行为未变；`pattern_coverage --gate` 零空转（新增 5 条码各自由
  `wrong_case` / `skipped_detail` / `wrong_flagged_count` 形态引出）。
- `review_packet --check`、`push_gate`、三条文案/颜色/模式红线按仓库惯例在里程碑提交前跑。

## 6. 已知边界（不装作没有）

- 只有这一道代表题；dbg 族 S11-relay 仍开放，未推广到 22 道 dbg 或 mem/ask。
- 随机题不自动重评：若将来改判据骨架，这批历史提交会进 `stale`，需人工带种子处理（当前明确拒评）。
- 重放 / 日志校验对随机题不支持（库里不存可供重放的种子副本；种子只在 `session_seeds` 与判分链里）。
- 浏览器地址栏里的会话 token 仍可被转发；随机数据 + 账本解决的是「固定答案/跨会话答案/不取明细」，
  不是「本人身份」（身份由登录页 + 本人会话校验负责）。
