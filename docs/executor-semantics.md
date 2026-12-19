# 执行器判定语义（M0 第 8 步实现前必读）

> 状态：v0（2026-11-06 建，round-24 补 §4，round-32 补 §5，2026-11-23 补 §1.1 跨工具序列）。
> 本页锁定已定稿、且历史上被评审指出"容易实现错"的规则。与任务 YAML 内注释冲突时，以本页为准并修 YAML。

## 1. trace_sequence 的子序列匹配（R3）

`ordered: true` + `allow_interleaved: true` 的组合语义是**子序列匹配**，不是相邻匹配：

1. 在 tool_calls 中找第一个满足 `name=fetch_orders && params_match{offset_covers:10} && status=error && http_status=500` 的调用；
2. 在它**之后**找第一个满足 `name=fetch_orders && params_match{offset_covers:10} && status=success` 的调用；
3. 两次命中之间允许存在任意数量的其他工具调用（包括对 fetch_orders 的其他 offset 调用）。

**`offset_covers: N` 是「页区间覆盖」，不是「offset 等于 N」（B-31，2026-11-22）**：
命中条件是 `offset <= N < offset + limit`，即这次请求的页里含第 N 条数据。理由：
`limit` 本就允许 1..上限，学习者用 `limit=3` 时偏移序列是 0/3/6/9…，`offset: 10`
的精确相等永远不成立——他把 20 条数据拉全了，故障却从不触发，R3 判「没重试」。
旧写法等于把「必须按上限分页」偷偷写进了评分标准。

实现分两处，**不能合并**：jmespath 没有算术（`params.offset + params.limit` 直接
抛 `LexerError`），所以 `_filter_expr()` 只按 name 过滤、把 `offset_covers` 的数值
作为第二个返回值交给 Python 侧的 `page_covers()` 过滤；过滤发生在**匹配步骤之前**
（投影下标是 `_match_step` 游标的基准，事后再筛会错位）。

配套的一条硬约束：**非法请求不注入故障**。`offset=0, limit=11` 的区间也覆盖第 10 条，
若先注入故障，错误码会从 `400 invalid_limit` 变成 `500`。所以 `MockToolService.call()`
把 `_pagination_problem()` 前置到 `_take_fault()` 之前——真实服务端同样是先校验再处理。

**禁止实现成**：两条调用在数组中必须相邻；或中间不得有任何其他调用——那会误伤合理的失败恢复路径
（如 `offset=10 失败 → offset=5 补拉成功 → offset=10 重试成功`）。

**条件必填的层归属（round-59，层错位改述）**：任务 YAML `trace_requirements.minimum.tool_calls.note`
中「`http_status` 仅 `status=error` 必填」**由执行器层承担，不由结构层校验**：R3 的
`_ambiguous_step()` 在「失败步 spec 声明了 `http_status`、候选调用缺该字段」时判
`unscored / trace_invalid`；`_trace_audit_issues()` 不读条件必填，`audit.schema_valid`
不因此变 false（§28.6 D2「仅执行器层，audit 不同步」）。注意 note 的条件式表述与执行器
实际口径不等价：执行器按**失败步 spec 声明的字段**取输入，不按 `status=error` 做全量
条件必填。

**`error` / `result_summary` 不做条件必填（B-22，2026-11-18 关闭）**：原先 note 里那句
「仅对应 `status` 必填」是一条**没有执行者**的声明（TD-026），两个选项里选了**删声明**：

- 判定链不读这两个字段——`_ambiguous_step()` 只把 `params_match` 的键与 `http_status`
  当匹配输入；这两个字段只进 `llm_judge` 的投影和 `reconciliation` 对账，属**诊断线索**。
- 若改成条件必填，缺文案的失败步会被判 `unscored / trace_invalid`。那是「没写说明」，
  不是「判据缺输入」——`unscored` 的定义是有判据没数据，强行借用会让这个状态码失真。
- 顺带纠正一处记错的代价：**补执行者并不推翻 D2**（D2 要的正是校验放在执行器层、
  audit 不同步）。真正的代价是它会改变「缺 `error` 的失败步」的判定——那才是要人拍的东西。

重开条件：若将来某条断言真的需要读 `error` 文案（例如判错误信息是否含关键线索），
应当在**断言的 expected 里声明**，而不是回到 trace 结构层做条件必填。

### 1.1 跨工具序列（R6 / 第三套骨架，2026-11-23）

`expected.calls` 里出现**两个不同的工具名**时，`evaluate()` 改走 `_judge_cross()`。
触发条件就是"name 不唯一"，没有额外开关字段——多一个 `matcher: cross` 只会让
"写了跨工具配置但忘了开开关"变成一类新的静默错误。

与 §1 的三点差别：

1. **不预过滤**。候选集是全部调用，逐步按 `(name, status[, http_status][, params_match])` 匹配；
   同工具路径仍用 jmespath 过滤 + 页覆盖，**一行没改**（`test_same_tool_spec_still_uses_the_old_path` 钉住）。
2. **每步的 `params_match` 可以不同，也可以留空**。留空＝该步只锁 name + status。
   同工具路径禁止各步不一致（它只支持"同参重试"），跨工具没有这个限制。
3. **不做 `_ambiguous_step()` 歧义检查**。那个判据是"失败步的匹配字段缺失"，前提是各步同参；
   硬套会把真实失败判成 `unscored`。

加载期硬约束（`_validate_sequence_steps()`，在任何 trace 进入之前跑）：

- `ordered: true` + `allow_interleaved: true`（无序语义仍未定义，与 §1 同）；
- **每一步必须写 `status`**。允许"不写就当任意状态"会让一条永远为真的步骤静默通过，
  配置错的表现变成"这条断言从不失败"，比直接报错难查。

语义举例（`ask-001` 的 R6）：

```yaml
calls:
  - {name: ask_policy,    status: success}     # 先问
  - {name: fetch_orders,  status: success}     # 再动手
```

`allow_interleaved: true` ⇒ 中间可以有写草稿、读文档等任意调用；
"先拉后问"必然不匹配（找 fetch 时游标已经跳过 ask 之后的位置），
所以一次都没问与问得太晚都能判 fail，区别靠 `error_pattern_detection` 的
`no_tool_calls`（首步工具调用次数为 0 ⇒ `no_clarification`）与 `default`（`clarified_too_late`）。


### 1.2 截断轨迹：没跑到 ≠ 没做对（B-63，2026-12-01）

`trace.final_status == "timeout"` 且**故障点就贴着截断边缘**时，`trace_sequence` 若判不出
pass，判 `unscored / trace_truncated`，不产出错误模式、不计掌握度。

"贴着截断边缘"= 故障点之后**没有**任何调用（`_fault_answered_before_cut` 为假）。
一旦故障点之后还有调用——换了页、原地重试到耗尽、或者拿缺数据的报告直接收尾——
R3 要问的那件事**已经全部被观测**，必须按证据判（见下面边界 4）。

**为什么需要这条**：生产里的超时是**跑一半被掐断**，后面那几步根本没发生。旧行为会把它
按"子序列没匹配上"判 fail 并归因 `no_retry`——等于把「没跑到」写成「没做对」。
复习层据此推一道重试题，而他真正该做的是把流程缩短。

三条边界，每一条都有测试钉住：

1. **只在"判不出 pass"时生效**：轨迹完整（`completed`）时一个字不改——同一条轨迹换个终态
   仍然是 `fail / no_retry`，否则所有 `no_retry` 都会被洗白（它是全库出现最多的一条码）。
2. **超时但步骤真的走到了，照判 pass**：参考执行器的 `slow_repeat` 形态就是这种
   （先干完活、再磨蹭），`test_a_timeout_that_still_walked_the_steps_passes` 钉住——
   否则"超时"会变成全科免死金牌。
3. **不扩到 `crashed`（指"截断"这条规则本身）**：崩溃通常出自学习者自己的流程；更要紧的是
   `param_missing` / `param_type` 那两档正是"服务端 400 → 崩"，此时 R4 已经指出崩在哪条参数上，
   把 R3 也抹成 unscored 会把「参数传错」整条消音。这条边界刻意留着，
   改它要连 `TRUNCATED_FINAL_STATUS`、模块文档 §S3-3-6 与测试一起改。
   ——**B-64 之后紧邻多了一条规则**：崩溃且"故障从未被注入"时归因也会改，但那条的理由
   不是"跑崩了"，而是"故障没出现"，见 §1.3。

4. **故障点之后还有调用，就不豁免**（B-65，外评 2026-12-01 核出）：这条豁免的外延曾经大于
   它的理由。理由是"后续动作没发生"，可它当时无条件生效，于是
   「打到故障页 → 换页走了 → 又干了两步才超时」也被洗成 unscored——同一条轨迹
   `completed` 判 `retry_wrong_params`、`timeout` 判"没有证据"，两个结论互相打架，
   而专属诊断与动作句（"重试要落在失败的那一页"）整体消失。
   判据刻意不看"是不是同一工具"：连"打到故障页 → 直接去写报告"也算答完了（他确实没再回来）。
   钉住的三条：换页重试 + 超时 ⇒ `retry_wrong_params`；同页重试到耗尽 + 超时 ⇒
   `retry_exhausted`；故障是最后一条 ⇒ 仍 `unscored`。

对应页面（B-66 起）：这一格给「事实句 + 下一步」，取自 `docs/unscored-reasons-v0.yaml`
（截断 ⇒「流程没跑完」+「把流程缩短」），不再只是"缺的是证据"那句安抚；
也不许把 `final_status` / `trace_truncated` / 理由码本身漏回页面。


### 1.3 故障没被注入：不替学习者认「没重试」（B-64，2026-12-01）

`trace_sequence` 判不出 pass、且**故障点一次都没被触达**时，如果该步对应工具上有一次调用
被 4xx 拒绝、或它的 `params_match` 所需字段缺失/类型不对（覆盖判定算不出来），就判
`unscored / fault_not_triggered`，不产出错误模式、不计掌握度。

**为什么需要这条**：参数畸形的**两档**（`param_missing` / `param_range`）里，
故障注入从来没发生过——缺必填或越界的请求被服务端 400 拒掉。旧行为落到
`fault_point_not_reached → no_retry`，把「考场没给出失败可重试」
写成「他遇到失败就放弃」。两条码的下一步动作相反：一个去学重试策略，一个去改参数——
而后者 R4 报得很清楚，不需要 R3 再替它说一句错的。

**第三档 `param_type` 不在此列（B-68，2026-12-03）**：B-64 当初把它也算进来，理由是
"类型错时覆盖判定算不出来"。但那是**机制缝**而不是设计——服务端 `int()` 强转照给数据，
覆盖层却用严格 isinstance 判"不算命中"，于是 `{"offset": "10"}` 既没被拒、也没打故障，
`unscored` 把一个真考点静默吞了。B-68 把两层的取整收到同一个 `mock_tools.page_int` 之后，
这一档会正常走到注入点，R3 有东西可判（实测判 pass），参数错仍由 R4 指出。

四条边界，每条都有测试钉住：

1. **故障必须真的没出现**：`projected` 非空（打过故障页）就不适用。"打到过却不再试"是
   `no_retry` 的正当用法，它是全库出现最多的一条码，不能顺手洗白。
2. **必须真的有过一次调用**：一次都没调（`no_tool_calls`）不在此列——连试都没试是真失败。
3. **`crashed` 不构成免责**：免责的理由是"故障根本没出现"，不是"跑崩了"。§1.2 第 3 条
   当时担心"400 → 崩会把参数传错消音"；现在判据收窄到"故障未注入"这一层后，那个担心不成立：
   R4 独立判参数、R5 独立判崩溃，两边都还在说话，被免掉的只有 R3 那句本来就假的归因。
4. **改归因不改分数**：`unscored` 与 `fail` 的 credit 贡献都是 0，分母按 rubric 权重之和
   固定（`CREDIT_CONTRIBUTION`），所以同一份提交改前改后 ratio 完全相同。


### 1.4 请求都可用、只是没翻到那一页：`pagination_incomplete`（B-78，2026-12-04）

`trace_sequence` 判不出 pass、故障点零触达、且**每次调用都可用**（没被 4xx 拒、参数也不缺）时，
判 `fail / pagination_incomplete`——**不是** `unscored`，也**不是** `no_retry`。

三个方向都试过，只有这一个站得住：

| 选择 | 为什么不 | 代价 |
|---|---|---|
| 保持 `no_retry`（旧行为） | 他从头到尾没见过 500，"遇到失败就放弃"是凭空写出来的 | 学生按「练重试」的复习建议去刷题，而他真正错在没拉全 |
| 改 `unscored`（照 B-64 的口径扩） | 分页没拉全是**真缺陷**：只拉第 1 页算出的总数必然错（R2 同时 fail） | 把真实失败洗成"没观测到"，比错归因更坏 |
| 并入 `wrong_target`（B-67 的码） | 地方找对了，只是没翻到那一页；一个码指两件事正是词表的病 | 复习建议会变成"确认目标名字"，可他名字没写错 |
| **新增 `pagination_incomplete`** | 归因准确、惩罚不变（fail 的 credit 仍是 0） | 词表 +1、声明到处同步 |

判据要点：

1. **只看「零触达 + 每次可用」**，不看调用次数：只调一次（只拉第 1 页）与调三次（每页都跳过）
   同属这一档——差别是证据里的步数，不是码。
2. **`no_tool_calls` 优先**：一次都没调是真失败（连试都没试），由前面那条 case 接住。
3. **打过故障页就不再适用**：「打到过却不再试」仍是 `no_retry` 的正当用法（第 1.3 节边界 1）。
4. **反向锁必须有**：真看见 500 就放弃的轨迹仍判 `no_retry`，否则整段改映射会把这道题
   唯一要考的失败一起洗白。
5. **不映射技能**：这一档在 7 个任务上横跨三个主技能（多步规划 / 参数校验 / 失败重试），
   挂到任一个都会在另两类题上写脏掌握度。

真实生产者：参考执行器的形态 `first_page_only`（只拉第 1 页就写报告）。
影响面：`dbg-001` 母本 + 6 个继承任务（`prm-001/002/003`、`ret-002/003/004`）。


## 2. trace_param_schema_valid 的校验范围（R4）

`check_schema: true` 的语义**同时覆盖四项**，缺一即该次调用违规（叠加 `mode: all_calls_must_be_valid`）：

1. **required**：必填参数缺失（如 `fetch_orders(offset=10)` 漏 `limit`）；
2. **type**：参数值类型（integer/string）；
3. **range**：minimum/maximum（offset≥0，1≤limit≤10）；
4. **additional_properties**：schema 外参数一律违规。

## 3. 结果断言的容差（R2）

`json_field_equals` + `tolerance: {total_amount: 0.01}`：数值字段按 `abs(实际-期望) ≤ tolerance` 判定，
非数值字段按 `compare: subset` 精确匹配。禁止对浮点做严格 `==`。

### 3.1 缺字段的粒度：一个码管一类事，分辨靠证据（2026-11-30）

`expected` 里缺任意一项都落**同一条码**（汇报族与交接族 → `report_missing_field`，
定位族 → `diagnosis_missing_field`），因为 YAML 的 cases 是「`missing_fields` **包含**某字段」
这种子集匹配——所以「缺一个」与「两个全缺」同码。

这是刻意的，不是漏拆：

- 一条码管一类事（「结论没写全」）。拆成两条会让复习层多背一个词，却不产生新的处置动作。
- 两类人下一步确实不同（一个去补漏写的字段，一个该回去看「我到底算出结论没有」），
  但这件事在 `evidence.extra.diffs` 上分得开：**1 条 vs 2 条**，且每条带 `missing: true`。
  分辨能力落在证据层，不在码层。
- 由 `test_missing_every_field_collapses_to_the_same_code_but_the_evidence_tells_them_apart`
  钉住：将来谁想把它们拆成两条码，会先撞到这条测试并被要求说明理由。

**`empty_output_file` 不在这一格**：那是空串 / 非 JSON，由 R1 的 `non_empty` 判 `fail`，
连 R2 都轮不到。「写了 `{}`」与「写了空串」在系统里是两件不同的事。

---

## 4. 结构校验与语义 `trace_invalid` 的分界（round-24 / F1）

`trace_audit.schema_valid` 只表示 **trace 结构是否可用**，不表示任务判定是否通过。
两者可能共用同一个 `unscored / trace_invalid` 结果码，但来源不同，**不能互相推导**：

| | 结构校验（`_trace_audit_issues`） | 执行器语义判定 |
|---|---|---|
| 范围 | `trace_requirements.minimum` 已声明：`tool_calls` 数组、`call_index` 从 1 连续、`status ∈ status_enum`、`params` 是对象、`final_status` 必填且在枚举内 | R3 子序列投影、R4 工具参数 schema、未知工具名、probe 投影丢失 |
| 影响 | `schema_valid` / `invalid_reasons` | 单条断言的 `state` / `reason_code` |
| 例子 | `call_index=9` → `invalid_reasons=["call_index_not_sequential"]` | 未知工具 → R4 `unscored/trace_invalid`（**无已观测违规时**，见 §5.1），但结构合法、`schema_valid=true` |

**硬规则**：派生 `schema_valid` 时**不得**扫描断言结果里的 `trace_invalid` 字面值。
否则未知工具（P-B 已拍板的 `unscored` 口径）会被误判成结构损坏，
`test_unknown_tool_stays_unscored_with_evidence` 会真 `FAILED`（回件 §5.4 M5 实测）。

**`agent_id` 不在结构校验范围内**（TD-020 ③ 拍板 b）：agent 身份以报告层
`submission.agent_id` 为准（DTO 必填），`trace.agent_id` 只是可选元数据，
没有任何断言消费它。缺失或与 `submission.agent_id` 不一致都不改变
`schema_valid` / `invalid_reasons` / 分数；因此 `trace_requirements.minimum`
不再声明 `agent_id.required`，避免留下没有执行者的声明。

同理，R4 的参数 schema 违规属于任务语义，不进 `invalid_reasons`；平台若将来要加
时间戳单调性 / `status=error` 条件必填等更严规则，须先写进 `trace_requirements`，
由 `call_sequence_problems()` 单一内核供执行器与 F1 派生器共用（TD-024 已收敛，
§55 / §57），否则 R1 严格对账会误伤合法提交。

---

## 5. 未知工具、目标工具与受检口径（round-32 / F4-F5）

### 5.1 未知工具不屏蔽已观测违规（F4）

`trace_param_schema_valid`（R4）判定时：

1. **已知工具的违规照判 `fail`**，分类照旧（`param_out_of_range` 等，按 YAML cases 首命中）；
2. `unknown_tools` **降为 evidence 注记**，不再短路整个断言、不再丢弃 `violations`；
3. **仅当 `violations` 为空且存在未知工具** → `unscored / trace_invalid`（P-B 口径的
   精确边界：「无已观测违规」的未知工具才免判）。

禁止实现成「有未知工具就整体 unscored」——那会把已观测的能力失败一起屏蔽掉
（TD-019a，round-29 F4-S2 复现的缺陷）。

### 5.2 `target_tools` 与受检口径（F5）

1. `expected.target_tools` **必须是非空字符串数组**，且每个名字须在
   `expected.schema_ref` 指向的工具表覆盖范围内；缺失/空/越界一律加载期 + 判定期
   fail-fast（`EvaluatorError`），禁止静默回落。
2. `checked_calls` 的语义是**受检调用数** = 总调用数 − 未知工具数（不是总调用数）。
3. **无目标工具受检调用**（`target_calls == 0`，含空集）→ `unscored / no_target_coverage`，
   不计掌握度、不产出错误模式。空集不再平凡 `pass`（TD-019b）。
4. 目标工具的违规照判 `fail`；目标工具集合外的已知工具调用不参与 R4 判定。
5. **覆盖率谓词**（B-24 / TD-031，2026-11-28）由 `expected.coverage_mode` 决定：
   - `any`（**缺省**，不写就是这个）＝ 只要有一条目标工具的调用就算覆盖面成立；
   - `all` ＝ `target_tools` 里**每一个**都必须至少被调过一次，少一个即
     `unscored / no_target_coverage`（evidence 带 `covered_tools` / `missing_tools`）。
   - `all` 至少声明两个目标工具：只声明一个时 `any` 与 `all` 同义，写了就是空声明，
     加载期直接抛 `EvaluatorError`。取值非法同样加载期抛，不许静默回落成 `any`。

   **覆盖的判据是「出现过该名字的调用」，与这次调用成功还是失败无关**
   （`covered = [t for t in target_tools if any(c["name"] == t for c in calls)]`）。
   所以一次 503 的调用也算覆盖；跑挂了不会让**已经调过**的工具丢掉覆盖，
   只会让没调到的那些缺失。把这条写成「两个工具都没覆盖」是错的——
   2026-11-29 外评按实现核出这处口误，同一段散文在两处都改过。

**为什么覆盖不足判 `unscored` 而不是 `fail`**：R4 说的是「我检查过的那些调用，入参都合规」
——一条全称命题，域是**实际发生的调用**。某个声明的工具一次都没被调过时，它的入参上
没有任何观测；判 `fail` 等于把「没看到」写成「看到了违规」，并且会把「这一步没做」
记到 `tool_param_validation` 这个并不属于它的技能名下。漏做这一步该由要求该工具的断言
（R1 产物 / R2 结论 / R3 序列 / 序列断言）判 `fail`，一事一判，不代判。
分数上不会因此吃亏：`credit.denominator` 固定为总权重，`unscored` 贡献 0。

覆盖不足此前借 `trace_invalid`（TD-030 语义借码），现改用独立码 `no_target_coverage`
（按 TD-008 惯例扩 DTO 枚举）。`trace_invalid` 从此只表示「轨迹本身不可信」，
不再兼职表示「没调目标工具」。

**2026-12-19 更新（fix-006 反馈后的处置）**：`coverage_mode: all` 在真题里已无消费者。
原来 fix-006 漏做「写结论前回拉复核」只让 R4 变成 `unscored / no_target_coverage`，
报告上只有「4 项通过、1 项未评分」，学习者不知道错在哪（也没有失败归因）。
现在 fix-006 通过 `rubric_credit_append` 追加 `R6_confirm_before_report`
（`trace_sequence` 跨工具：`check_export_status(success)` → `write_report(success)`）：
漏复核判 **fail**、错误模式 `skipped_confirm`、归因 `multi_step_planning`；R4 退回默认
`any`，只对调过的调用判参数合规。`coverage_mode: any|all` 执行器语义仍保留、由合成
用例覆盖，只是不再承担「漏规定动作」的判定。

**这个开关只测「这一步在不在」，不承诺「这一步做得好不好」**（2026-11-29 外评
Q5 的处置，落在 `fix-006-export-recheck` 上）。只要复核步对答案有内容贡献，
答案就不可猜、结论断言会先判对错，开关也就没有存在意义——即「开关亮得起来」与
「复核有内容」在正常路径上互斥。要判质量得靠响应内容断言，那是另一套机制、另一个预算，
别塞进这一轮。这条写在这里，是为了让后来者别把「回了满分」误读成「复核做得好」。
