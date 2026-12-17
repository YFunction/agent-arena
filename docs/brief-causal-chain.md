# 交接书：让「正确的调用序列」必须依赖前一次返回（关闭 S2「碰巧调对」）

> **谁读这份**：接手这段开发的 AI 或人。读完按 §7 的顺序做，不需要再问一遍「现在是什么状态」。
> **谁拍板**：产品负责人。§10 列了三个建议默认值，**不回复就按默认值开工**；其余（命名、错误码、内部结构）你自己定。
> **写于** 2026-12-17。仓库 `dkh2007/agent-arena`（public），分支 `feat/foundation-chapter`；基线提交 `1cc5f7b`（本交接书与它一起推送，交接书本身可能只多一个文档提交）。
> 本文件只讲需求与判据，不规定实现方式。

---

## 1. 一句话

让分页/多步取数类题目的工具契约变成**链式**：完成题目需要的后续调用参数（游标）只能从前一次工具返回里拿到，
每会话随机、服务端校验。这样「不读返回、照抄静态调用序列也能拿 1.0」的 S2 样本就过不了门；
判分口径（断言、权重、分母、分数分层）一个字不改。

---

## 2. 为什么做（外部裁判 2026-12-16 的结论原文摘要）

- 判分链已可复现、可审计；但三个出口还没关：**S3**（先写产物后补调）、**S4**（自报伪造重试）、**S2**（碰巧调对）。
- S3/S4 已由「判定可信度」分层处理（`verification`：自报/时序矛盾只算参考结果，不计掌握度、不算通过），
  见 `docs/grading-attack-report.md` §6 与 `docs/diagnosis-report-schema.md` §3.4。
- **S2 仍未关闭**：平台账本只能证明「调用确实发生过」，不能证明「答案是从返回里算出来的」；
  当前轨迹只能看参数与状态，看不到「有没有读返回」。外部裁判给的处方是：
  > 「若要保留迭代调整的教学价值，应改变任务结构：第二次调用的游标、对象或参数必须由第一次返回决定，
  > 让正确的调用序列本身具有分支。这样测到的仍是行为，不需要读心。」
- 所以本轮**不动判分规则、只动题目/工具契约**：把「正确的调用序列」变成不读返回就写不出来的东西。

---

## 3. 现状事实（别重复劳动 / 别猜）

| 事实 | 值 |
|---|---|
| 题库 | 36 题；4 个母本 + 32 个 `base_task` 变体（合并逻辑在 `diagnosis_report.load_task`） |
| 母本与家族 | `dbg-001-order-report`（+21 变体：dbg-002..008、prm-001..005、ret-001..009）；`mem-001-remember-policy`（+2）；`ask-001-report-handover`（+4）；`fix-001-token-expiry`（+5） |
| 工具契约 | 写在各任务 YAML 的 `tools[]`（`parameters`：name/type/required/min/max；`additional_properties: false`；`mock:` 块）。学习者看到的 `public_task()` 只保留 `parameters`/`description`，`mock` 被裁掉（`submission_api.public_task`） |
| mock 行为 | `src/arena/mock_tools.py` 的 `MockToolService`，三种互斥形态：`pagination`（按 offset/limit 切片 + 页上限）、`lookup`（按某参数查表）、`static`（固定应答）。另支持 `fault_injection`（按 `match` 首次失败，如 `offset_covers: 10` → 500，重试成功）。**现有所有分页参数都是可预知的整数** |
| 会话与账本 | `hosting.SessionService`：每个 token 一个内存 `MockToolService`（`_services[token]`），调用先落库 `session_calls` 再返回；交卷 `grade()` 用服务端账本提交，`provenance=session_ledger` |
| 判定链 | `trace_pipeline.assemble_raw → recompute_all → diagnosis_report.build_report`。断言：R1 产物存在（门禁）、R5 正常退出（门禁）、R2 结果正确（权重 2）、R3 重试/分页证据（`trace_sequence`，权重 1，另含 `pagination_incomplete` 等错误模式）、R4 参数合规（`trace_param_schema_valid`，权重 1）。mem 系第四条叫 `R7_evidence_grounding`（同 `trace_sequence` 类型）。分母恒为 4 |
| 判定可信度 | 报告顶层 `verification`：`verified`（平台账本且时序无矛盾）/ `reference`（自报、时序矛盾、轨迹与故障位不符）/ `insufficient`。只有 `verified` 进掌握度、满分才算通过。`SCORING_VERSION="2026-12-16.2"` |
| 攻击探针 | `scripts/grading_attack_probe.py`（11 条样本，含 S2；`tests/test_grading_attack_probe.py` 钉住当前实测）。S2 = 与诚实 Agent 完全相同的静态调用序列（`fetch_orders(0,10) → (10,10) 500 → (10,10) → write_report`），当前钉 `ratio=1.0, verification=verified` |
| 参考解 | `src/arena/reference_agent.py`：按模板写死流程。`_fetch_all_orders()` 目前用 `offset += page` 自己算下一页，**不读返回里的任何游标**；mem/ask 流程同理 |
| 演示/示教 | `scripts/preview.py` 的 `DEMO_CALLS` 写死 3 次 `fetch_orders`（0/10/10）+ `write_report`；`src/arena/assertion_evaluator.py` 的 `_DEMO_CALLS` 也是旧序列 |
| 夹具 | `fixtures/raw-{empty,no-file,fake-retry,no-trace,perfect}.json` 的 `trace.tool_calls` 含 `offset: 0/10/20`（无游标）。这 5 份被大量测试、评审包与探针复用（比例必须是 `0 / 0 / 0.25 / 0 / 1.0`） |
| 测试基线 | 3219 用例；最近一次全量 3133 通过 / 86 跳过 / 0 失败（评审包内部 xdist）。串行全量约 55 分钟 |
| 运行方式 | 解释器不用 PATH 里的 `python`，用当前环境的 Python；跑源码要 `PYTHONPATH=src`。每轮 pytest 前必须 `PYTEST_DEBUG_TEMPROOT=<本轮新建的空目录>`（否则临时目录垃圾会被清理守卫拦住，汇总行被 traceback 顶掉） |

---

## 4. 需求（可机器验证的判据，缺一不可）

**G1 链式契约**：范围内每道题的「完成所需」调用链中，至少有一个**后续页条件必填**参数只能来自前一次工具调用的返回。
该值必须：① 由服务端**每会话随机生成**；② 不出现在题面（`scenario`）、工具静态描述、任务 YAML 里可被学习者看到的任何地方，也不能由 offset/页号/时间等可预测值推出；③ 服务端校验，缺失/伪造/跨会话一律 4xx 拒绝（错误码写进工具响应的 `error`，与现有 `invalid_limit` 同级处理）。

> 建议形态（可换名）：分页工具每页返回 `{"orders":[...],"total":N,"next_cursor":"<随机串>"}`（最后一页为 `null`）；
> YAML 中 `cursor` 始终声明为**可选**参数：首页不传；`offset>0` 时由服务端条件必填，绝不能写进 `tools[].parameters.required`，否则 R4 会把合法首页判成漏参数。
> 游标的后继关系由服务端按会话保存映射：第 k 页返回的游标才允许请求第 k+1 页对应的位置。
> **不是**把 `offset+limit` 编码进一个看似游标的字符串（那仍可硬算）。

**G2 静态序列不再能通关（S2 的直接判据）**：
- 在托管会话里，照抄旧的静态调用序列（`fetch_orders(0,10) → (10,10) → (10,10) → write_report`，不带游标或带猜的游标）：
  - 第二页起的调用被服务端 4xx 拒绝（不是 500，也不是 200）；
  - 拿不到完整数据 → R3 不能 pass（`pagination_incomplete` 或等价），答案若仍是旧的期望值，R2 按现有「无据改判」规则应 fail（分页不完整）；
  - **S2 样本的实测结果不得再是 `ratio=1.0, verification=verified`**。具体分数按你改完后的实测钉住并同步报告，不预先许诺数字。
- 跨会话重放：把会话 A 第一页拿到的游标复制到会话 B 的调用里 → 被拒。
- 暴力猜游标（空串、`1`、offset 值、`next` 等）→ 被拒。

**G3 诚实路径仍满分**：参考解（或按工具说明读返回、带对游标的客户端）在托管会话里走完整流程：
R1/R5/R2/R3/R4（mem 系含 R7）全 pass，`ratio=1.0, verification=verified`。
不读返回的人类/脚本按页面说明做也应该能做出来——工具描述与题面必须把「返回里有 `next_cursor`，下一页要把它带回来」讲清楚，不能靠猜。

**G4 故障重试语义不变**：注入 500 的调用**不消耗**游标（同一个游标、同 offset 重试能成功拿到那一页）；
`fault_injection.match` 的 `offset_covers` 口径、`reset_policy`、错误码（`internal_error`/`service_unavailable` 等）与页面参数校验（`invalid_limit` 等）都不变；R3 仍是「失败后同参数重试成功」的序列判定。

**G5 判分口径不动**：断言 id、类型、权重、分母、错误模式词表、`attribution_policy`、R2 无据改判条件、
`verification` 分层规则一律不改；`SCORING_VERSION` 不因这次任务改造而变（改的是题目版本 `task_version`）。
题目期望答案数值不改（`test_inputs.expected` / `derivation` 不变）。

**G6 离线与自报边界不倒退**：不经过服务端的静态 trace（`POST /submissions`、本地 `--from-log`）
没有真实游标校验，按现有分层只能是 `reference`；**不许**为了让离线夹具/旧 trace 通过而放松在线校验，
也不许把游标校验做成一条计分断言（它是执行环境的行为，像 `invalid_limit`；判定仍由 R2/R3/R4 做）。

**G7 全量验证通过**：全量测试 0 失败且用例数**只增不减**（≥ 3219）；红线脚本全过；评审包按新基线重新生成。

---

## 5. 范围

**本轮拍板范围（做这些）**：`dbg-001` 族 22 题——
- `dbg-001-order-report` 及其 21 个变体（dbg / prm / ret 系）
- 后续再做、不在本轮：`mem-001-remember-policy` 及其 2 个变体
- 后续再做、不在本轮：`ask-001-report-handover` 及其 4 个变体

游标链落在 `fetch_orders` 分页上即可覆盖这三族。`mem-001` 的可选增强：`recall_context` 返回的
`source_doc`/`policy_id` 作为调用 `fetch_orders` 的必填凭据之一（让「先取规则再取数」也变成链式）；
若做了要同步改 `mem-002/003` 与 `reference_agent` 的 `_recall_then_report`。**默认只要求分页游标**，这项是加分项。

**不做（本轮范围外）**：
- `fix-001*` 家族（`read_file` 定位题，无分页）——若也要链式（如日志返回一次性 ticket 必须写进产物），另开一轮；
- 「每会话随机数据 / 动态期望答案」（让答案本身无法预猜）——更彻底，但要改 `expected`/`derivation`/R2 的动态化，列为下一阶段（§10 Q3）；
- 新题、新章节、前端视觉、Android、登录。

变体用 `base_task` 继承母本：改母本的工具契约会传导给变体；但**每份被影响的 YAML 的 `task_version` 都要抬**
（变体有自己的 `task_version`；TD-038 口径：改了题面/工具 schema/期望值不抬版本 ⇒ 旧提交会被按新版判分）。
写一个小脚本扫出受影响文件，逐一抬号，别漏。

---

## 6. 实现地图（线索，不是规定做法）

| 位置 | 为什么会碰到 |
|---|---|
| `src/arena/mock_tools.py` | `ToolSpec` 解析 `tools[].mock`；`MockToolService` 新增链式游标状态与校验（注意 `_lock`、`reset()` 的语义；`reset_policy: per_submission` 不能把会话式游标在重试/重评时清掉） |
| `tasks/dbg-001-order-report.yaml`、`tasks/mem-001-remember-policy.yaml`、`tasks/ask-001-report-handover.yaml` | `tools[].parameters` 加分页游标参数（required、type、描述）；`mock.pagination` 增声明；`scenario` 写明「返回里的游标原样带回」；以及所有被传导的变体（抬 `task_version`） |
| `src/arena/hosting.py` | 已按 token 隔离 `MockToolService`；确认游标状态挂在 session 级而不是进程全局；`relay_text`/页面说明是否要提一句（保持「判的是调用序列与产物」承诺） |
| `src/arena/reference_agent.py` | `_fetch_all_orders` 目前 `offset += page` 自算下一页、不读返回；`_ask_then_report`/`_recall_then_report` 若加凭据也要读返回。参考解是「诚实 Agent 应满分」的证据 |
| `scripts/preview.py` | `DEMO_CALLS` 写死旧序列（0/10/10）；演示答卷会失败，需改成读游标或按新契约重录 |
| `src/arena/assertion_evaluator.py` | `_DEMO_CALLS`（示教/自检样例）若含旧序列要同步 |
| `fixtures/raw-*.json` | 5 份夹具的 trace 是静态 JSON：按新 schema 补游标参数（用固定占位 token 即可——离线夹具不经服务端，不能也不会校验随机性；但 R4 的 schema 校验要过）。改完 5 份比例必须仍是 `0 / 0 / 0.25 / 0 / 1.0`（`diagnosis_report.py --fixture all` 可看） |
| `tests/` | 大量测试直接读夹具或写死 `offset=0/10`、`params == {...}` 的形状；`tests/test_task_variants.py`（骨架一致性/故障声明）、`test_task_tool_assumptions.py`（工具假设）、`test_cross_tool_sequence.py`、`test_grounding_and_provenance.py`、`test_grading_attack_probe.py` 必受影响。只改夹具/断言里因契约变化而必须变的，**不许放宽或删测试** |
| `scripts/grading_attack_probe.py` + `tests/test_grading_attack_probe.py` + `docs/grading-attack-report.md` | S2 样本要按新契约重做。**关键**：离线 `evaluate()` 不经过 `MockToolService`，证明不了「游标必须来自返回」；需要新增**在线**样本（起服务/直接用 `hosting.SessionService` 或 `MockToolService` 顺序调用），至少 4 条：诚实读返回 → 1.0 verified；静态无游标序列 → 被 4xx 拒 + 分数不再是 1.0；跨会话游标 → 拒；猜游标 → 拒。报告 §0/§2/§6 的「S2 仍未关闭」改为新实测结论 |
| `docs/brief-external-judge.md` | §4 第 3 条与判分对抗一行里「S2 仍拿已核验 1.0」的表述按新事实改写（写实测，不写口号称已解决） |
| `docs/review-packet.md` | 用例数/行为变了，必须重生成（命令见 §7） |

**不要碰**：`src/arena/diagnosis_report.py` 的计分与 `verification` 逻辑、`src/arena/mastery.py`、`src/arena/store.py`、`src/arena/report_html.py`、`web/`、`docs/error-patterns-v0.yaml`、任务期望值、章节配置。若发现某个现有断言/测试因新契约而真的不成立，先停下来写成问题清单，不要私自改判分口径。

---

## 7. 实施顺序（每步都能单独验收）

### 第 0 步：拿代码
```bash
git clone git@github.com:dkh2007/agent-arena.git && cd agent-arena
git checkout feat/foundation-chapter
# 基线应为 1cc5f7b；不是就先看 git log 确认有没有更新
```

### 第 1 步：定契约（先写清再写码）
写下你要加的字段名、首页怎么调、`next_cursor` 何时为 `null`、错误码（建议 `cursor_required` / `invalid_cursor`）、
5xx 重试时游标是否保留、一页成功后旧游标是否作废、并发两次用同一游标怎么处理。**这五条写进
`mock_tools.py` 的模块文档**（该文件顶部就是行为说明书），再动手。

### 第 2 步：mock 执行层 + 参考解（先让线上路径通）
改 `mock_tools.py`、母本 YAML 工具声明、`reference_agent.py`；用参考解在托管会话里跑通 dbg-001 与 mem-001：
```bash
PYTHONPATH=src python -c "..."   # 起 SessionService，调参考解，读报告：期望 ratio=1.0, verification=verified
```
验收：诚实路径满分；手写「不读返回」脚本（§8 第 1 条）在第二页被拒。

### 第 3 步：夹具与测试同步
重录/补 5 份 `fixtures/raw-*.json`；跑相关测试文件直到全绿；再跑一次 `diagnosis_report.py --fixture all`
确认五夹具比例仍是 `0 / 0 / 0.25 / 0 / 1.0`。

### 第 4 步：攻击样本与文档
改探针（S2 重做 + 新增 4 条在线样本并钉住实测值），同步 `docs/grading-attack-report.md` 与
`docs/brief-external-judge.md`；跑 `tests/test_grading_attack_probe.py`。

### 第 5 步：全量验证与评审包（耗时，按顺序）
```bash
PYTEST_DEBUG_TEMPROOT=<本轮新建的空目录> PYTHONPATH=src python -m pytest tests/ -q > /tmp/full.log
# 期望：0 failed；用例数 ≥ 3219（只增不减）
PYTHONPATH=src python src/arena/review_packet.py        # 内部再跑一遍全量；重生成 docs/review-packet.md
PYTHONPATH=src python scripts/copy_inventory.py --check  # 文案总表一致
PYTHONPATH=src python scripts/inventory_colors.py --count  # 期望 0（不改样式则不受影响）
PYTHONPATH=src python scripts/pattern_coverage.py --gate   # 空转全在白名单内
PYTHONPATH=src python scripts/push_gate.py --range origin/feat/foundation-chapter..HEAD  # 期望 PUSH_GATE=CLEAN
```
提交建议拆两个 commit：① 任务/工具/参考解/测试；② 评审包（`docs/review-packet.md`）。
推送用 SSH：`git push git@github.com:dkh2007/agent-arena.git HEAD:feat/foundation-chapter`。
（不强制你推送；若推，先过闸门。）

---

## 8. 验收时请附上的实测证据

1. **不读返回的脚本**：只发旧静态序列（或自己写死一个猜的游标），贴出服务端返回的 4xx 错误码与轨迹；
2. **诚实参考解**：托管会话里跑完的报告摘要（断言状态、`ratio`、`verification.level`）；
3. **跨会话游标**与**猜游标**：各一条被拒的实测；
4. **重试语义**：500 之后同游标重试成功的那两次调用（状态码、params）；
5. **五夹具快照**：`diagnosis_report.py --fixture all` 输出（比例逐行不变）；
6. **探针**：`ATTACK_PROBE_PINNED=OK` 与新样本清单（S2 现在的实测值）；
7. **全量测试**：passed / skipped / failed 三个数（附收集数），以及四条红线命令输出；
8. **任务版本**：受影响 YAML 的 `task_version` 抬号清单。

---

## 9. 红线（不要做）

- 不改判分规则：断言、权重、分母、错误模式、`verification`、掌握度、通过判定；
- 不把游标写进题面/YAML 静态值/工具描述里当固定答案，也不用可预测的编码（offset、页号、哈希可枚举值）；
- 不做成「R3 检查有没有 cursor 字段」这类计分断言——客户端带一个随机字符串不等于读过返回；
- 不删/放宽测试、不篡改夹具比例来让测试变绿、不改五夹具的期望分数；
- 不为了让离线自报 trace 通过而跳过服务端校验；
- 不在文档里写「S2 已解决」除非 §8 的探针证据在；写实测值。

---

## 10. 需要产品负责人拍板的点（都有默认值，不回就按默认开工）

- **Q1 范围**：产品负责人已拍板，本轮只做 `dbg-001` 族 22 题；mem 3 题、ask 5 题待本族回归稳定后再铺开，`fix` 系 6 题不做。范围声明不得扩大到 30 题。
- **Q2 游标落点**：只给 `fetch_orders` 分页加后续页条件必填游标；`mem` 的规则/资料凭据链后置。
- **Q3 是否做「每会话随机数据 + 动态期望」**（连答案本身都无法预猜）：默认**不做**，列为下一阶段。
  若你判断只加游标仍挡不住「机械透传游标但不算数」的极端情况，可以写进交付说明作为剩余风险，不擅自扩大改动。

---

## 11. 已知坑（省你时间）

- **变体继承大**：母本 `dbg-001` 一处工具声明变化传导 21 个变体；每个变体有自己的 `task_version`，都要抬。
  有些变体（prm 系）改了 `pagination.page_size_max`（3/4/5/6/10 等），游标语义必须对任何合法 `limit` 都成立
  （不能只在 `limit=10` 时链得上）；故障位 `offset_covers` 也随页大小变化（ret-003 在第 4 页等）。
- **`first_page_only` / `param_missing` 等缺陷形态**：`reference_agent` 里刻意构造的缺陷（少传 `limit`、多传参数、
  `limit=0` 等）会在新契约下改变行为。`cursor` 不写静态 `required`，首页不传、后续页由服务端条件必填；
  每种缺陷形态必须实测并保持原错误分类，不得靠改期望把回归“改绿”。
- **示教与演示写死旧序列**：`scripts/preview.py`（`DEMO_CALLS`）、`assertion_evaluator._DEMO_CALLS`；
  不改的话预览演示答卷/示教自检会挂。
- **`reset()` 的两种调用场景**：`replay.py`/`smoke.py` 每次重放前 `reset()` 是按题重置；托管会话的游标是跨调用累积的，
  别让 `reset()` 把正在做题的会话游标清掉；一个会话只做一道题。
- **测试时间**：串行全量约 55 分钟，评审包（xdist）约 10 分钟；必须重定向到文件看汇总行；
  每轮 `PYTEST_DEBUG_TEMPROOT` 换新空目录。
- **`push_gate` 的两种口径**：本次待推 = `--range origin/feat/foundation-chapter..HEAD`；别用 `origin/main..HEAD`
  （会扫到他人历史提交里的旧内容而误报）。
- **已分层的历史行为别推翻**：自报提交（`POST /submissions`、本地导出）没有真实游标校验，判定只能是
  `reference`，不进掌握度；托管做题页才是 `verified`。这条已经有测试钉着（`tests/test_verification_layer.py`、
  `tests/test_grounding_and_provenance.py`）。
- **probe 的 `pinned` 是「当前实测」不是「理想分数」**：改完钉新实测值即可，但要把测量方式写清（尤其在线样本）。

---

## 12. 交付时请回一份（不超过一页）

> 本轮回填：`docs/causal-chain-report.md`（契约、22 题版本、在线证据、回归与残余风险）。

- 契约五条（字段、首页、`next_cursor`、错误码、重试/作废规则）；
- 受影响任务与 `task_version` 抬号清单；
- §8 的 8 条实测证据（缺哪条写明没做，不要略过）；
- 残余风险（例如「只读游标但不理解数据」仍可透传通过——如实写）；
- 改了哪些文件、两个 commit 的 sha（如已提交）。
