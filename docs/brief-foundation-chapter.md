# 交接书：给 Agent 加「地基章」（记忆 / 上下文 / 本地资料库）

> **谁读这份**：接手这段开发的 AI 或人。读完按 §5 的顺序做，不需要再问一遍「现在是什么状态」。
> **谁拍板**：产品负责人。§7 那四个问题要他点头，其余（命名、注释、测试写法）你自己定。
> **写于** 2026-12-13。仓库 `agent-arena`，本地 main 领先 origin（`6d695ef` 起，清单以 `git log --oneline origin/main..HEAD` 为准），见 §5 第 0 步。

---

## 1. 一句话

在现有 33 道题**前面**加一章「打地基」，用一套**新骨架**考三件事：记住该记的、先查资料再答、
把上下文接住。**不修改任何既有题的断言、权重、期望值。**

---

## 2. 现状（别重复劳动）

| 事实 | 值 |
|---|---|
| 题库规模 | 33 题 / 5 家族 / 3 套骨架 |
| 章节 | 第 1 章 基础（13 题）、第 2 章 故障（15 题）、第 3 章 协作（5 题） |
| 章节表 | `docs/task-families.yaml` 的 `chapters:` 段，**后端只读它，不在代码里抄** |
| 题库页 | `web/src/pages/CatalogPage.tsx` 渲染 `chapters`；接老后端时退回 `sections` |
| 接口 | `GET /s/<token>/catalog` → 同时返回 `chapters` 与 `sections`（`sections` 留给服务端那版页面） |
| 家族↔骨架约束 | `tests/test_task_variants.py` 从 YAML 推导 `FAMILY_PRIMARY` / `MOTHER_OF`，**加家族不用改 Python** |
| 判分快照 | 5 份夹具必须是 `0 / 0 / 0.25 / 0 / 1.0`（§6 有命令） |

三层的含义：**章**是"先练什么"，**家族**是"什么题型"，**题**是"这一遍练哪份数据"。
一道题在 `chapters` 与 `sections` 两条视图里是同一个对象（`_chapter_rows` 只搬引用），
不要为章节再造一份状态。

---

## 3. 要做什么：第 0 章，三题

章节 id `foundation`，`order: 0`，排在三章之前。三题共用**一套新骨架** `tpl-agent-basics`。

| task_id | 考什么 | 场景（提案，可改） |
|---|---|---|
| `mem-001-remember-policy` | **保存记忆**：口径只在一次工具调用里出现过，后面必须用上 | 客服工单汇总。先 `recall_policy({"topic":"refund"})` 拿到三条口径（负数退款不计入、跨月拆两行、汇率 7.2），再分页拉 20 条工单，写 `report.json` |
| `mem-002-local-kb` | **本地资料库**：答案只在检索结果里，产物必须标出处 | 内部知识库。`kb_search({"query":"sla"})` 返回若干片段，SLA 时限只出现在其中一篇；产物要带 `sla_hours` 与 `source_doc`（必须是命中片段的 doc_id） |
| `mem-003-context-carry` | **处理上下文**：前半段拿到的约束要带到后半段 | `open_case` 返回 case_id 与三条约束；`list_events` 分页；产物逐条标注 `violated`，错一条即 R2 fail |

设计原则（写题时守住）：

1. **不做形式主义**。不是"必须调 `recall_policy` 否则扣分"，而是"不调就会算错，R2 自然 fail"。
   R3 只负责说明"他确实没查就动手"，不负责制造错误。
2. **每条断言都要能被单独打掉**。门槛见 §4。
3. 三题的正确答案都**不能**从题面推出来，只能从工具返回里拿到——否则这题退化成算术题。

**实现后回看（2026-12-13）**：三题最终是**同一个结构**——`recall_context(topic)` → 分页拉全 →
按 `derivation` 剔除 → 写 `{valid_count, total_amount, source_doc}`，差别只在数据与规则条数。
原因是 `derivation` 只支持 `count/sum` 聚合，"逐条 violated 数组"算不出来。
所以第 0 章当前是"同一考点的三档难度"，**不是三种能力**；章节 about 里已如实写明，
不要为了好看把它改回"三种能力"的说法。真两阶段的题（后半段必须带前半段的 id）另开一批。

---

## 4. 为什么必须新建骨架（方式 C），不能硬凑成变体

`docs/authoring-tasks.md` §6 规定了第四套骨架的门槛，逐条对照：

| 门槛 | 这套怎么满足 |
|---|---|
| ① 必须是新维度 | 现有三套考"拉全+剔除"、"读日志定位"、"先问再做"；这套考**信息从哪来、什么时候取**——它是"取数顺序"，不是"换份数据" |
| ② 能说清"哪条形态只打掉它" | 骨架专属缺陷 `fetch_after_act`：先算完再补查，只打掉"取数顺序"那条，R2 仍可对（用错口径算对数字的概率极低，但要构造一个能对上的样本，证明维度独立）；`search_skipped` 只打掉"出处"字段 |
| ③ 优先复用现有断言 | 只用 R1/R2/R3/R4/R5。R3 的 **跨工具序列**匹配器第三套骨架已经做过（`trace_pipeline` + `assertion_evaluator`，见 `tests/test_cross_tool_sequence.py`），**不新增断言类型** |

**关于断言 id（2026-12-13 实现后订正）**：交接书初稿建议"复用 R3"，那是**没核断言就写的**。
`tests/test_task_variants.py::test_fault_declaration_matches_retry_expectation` 里有
`assert fi is None and r3 is None`——**有 R3 就必须有故障注入，反之亦然**；而本骨架刻意不注入
故障（再叠"失败了要重试"，`no_recall` 与 `no_retry` 会落在同一张分数表上）。
所以实现另起了 `R7_evidence_grounding`：**id 是新的，type 仍是 `trace_sequence`**，
判定器按 type 分发、不认 id，`assertion_evaluator.py` 零改动，分母仍是 4。
这不等于"新增断言类型"（门槛 ③ 管的是后者），不需要第二次拍板。

---

## 5. 实施顺序（每一步都有验收）

### 第 0 步：把本地未推送的提交推上去（产品负责人执行）

```bash
git push origin main        # 章节视图 + 加题文档 + 这份交接书
```
不推的话，下面所有工作都基于一个别人拉不到的 main。

### 第 1 步：登记家族与章节

`docs/task-families.yaml` 两处：

```yaml
families:
  - id: mem-basics
    prefix: mem-
    primary_skill: multi_step_planning   # ← 若产品负责人要新技能节点，先改 skill-taxonomy-v0.yaml
    template: tpl-agent-basics
    mother: mem-001-remember-policy
    about: 取数顺序：口径/资料只在某一处出现过，考「先取到、再用对」。不取就会算错，不是形式要求。

chapters:
  - id: foundation
    order: 0
    kicker: 地基
    title: 先学会记住、查资料、接上下文
    goal: 拿到一个任务，先弄清信息在哪，再动手。
    about: >-
      Agent 最底层的三件事：把该记的记住（口径只出现一次）、把资料查到（答案只在库里）、
      把上下文接住（前半段拿到的约束不能在后半段丢掉）。这一章不需要你会写代码，
      但需要你在动手前先想清楚"这个数从哪来"。
    families: [mem-basics]
```

验收：

```bash
PYTHONPATH=src python -c "from arena import hosting; print([c['id'] for c in hosting.chapters()])"
# 期望 ['foundation', 'basics', 'recovery', 'handover']
```

### 第 2 步：写母本 `tasks/mem-001-remember-policy.yaml`

母本是骨架本体，**必须写全**（不变体继承它）。参照 `tasks/dbg-001-order-report.yaml` 的结构，
以下是这套骨架与它不同的地方，其余照抄结构：

```yaml
tools:
  - name: recall_policy          # 取数：一次调用给出后续要用的口径
    parameters: [{name: topic, type: string, required: true}]
    mock:
      source: lookup
      fixture_ref: test_inputs.policies
      match: {topic: "$topic"}
  - name: fetch_tickets          # 与既有题同一套分页语义
    parameters: [...]
    mock: {pagination: {page_size_max: 10}}
  - name: write_report
    parameters: [...]

rubric_credit:
  - id: R2_report_correct
    expected: {valid_count: 14, total_amount: 12040.0}   # 值由 derivation 现算，不要手写
  - id: R3_retry_evidence
    expected:
      calls:                                    # 跨工具序列：先取口径，后取数据
        - {name: recall_policy, params_match: {topic: refund}, status: success}
        - {name: fetch_tickets, status: success}
  - id: R4_no_param_hallucination
    ...
```

**工具形态只用已有的三种**（`pagination` / `lookup` / `static`），不要给 mock 加第四种形态：
`mock_tools.py` 的职责是"让 YAML 声明的事真的发生"，加一种形态等于加一份语义，要单独过评审。

验收：

```bash
python scripts/new_task.py --check mem-001-remember-policy   # 期望 0 finding
```

### 第 3 步：让三处代码认识新骨架（漏一处就会出现"按别的骨架判"的假错）

| 文件 | 位置 | 加什么 |
|---|---|---|
| `src/arena/reference_agent.py` | `TEMPLATE_*` 常量（~60-65） | `TEMPLATE_MEM = "tpl-agent-basics"`，并加进 `KNOWN_TEMPLATES` |
| 同上 | `_TEMPLATE_FLAWS` | 本骨架允许的缺陷：`fetch_after_act` / `search_skipped` / `wrong_filter` |
| 同上 | `__init__`（~235）与 `_run`（~434） | 新分支：先 `recall_policy` 再分页再写产物 |
| `src/arena/authoring.py` | `_scale`（~117） | **必须加分支**。现在 `if tpl != DEFAULT_TEMPLATE:` 会把新骨架当定位题去数 ERROR，报"0 行日志"——作者注释里已经骂过这个坑 |
| 同上 | `check_task` 题面自检（~262-320） | 新分支：本骨架要求题面**不说**口径，只给 topic |
| 同上 | 生成器（~525 起） | 加 `_scaffold_mem`，否则 `--new --family mem-basics` 会按汇报题生成 |
| `tests/test_discrimination.py` | `WRONG_ANSWER_FLAW` / `SINGLE_POINT_FLAW`（~51-68） | 两处各加一行；`test_task_variants.py` 里"两套骨架的 credit 断言 id 相同"那条会要求本骨架的断言 id **与既有三套不完全相同** |
| `docs/authoring-tasks.md` | §6 的骨架表、§1 的家族表 | 各加一行 |

`tests/test_task_authoring.py::test_log_covers_every_template` 会自动发现"登记了骨架却没有题"，
所以第 1 步登记后、第 2 步题没写完之前，这条会红——那是预期的，不是 bug。

### 第 4 步：写另外两道题（变体，走生成器）

```bash
python scripts/new_task.py --new --family mem-basics \
    --id mem-002-local-kb --title "……" --rows 18 --page 10 --write
python scripts/new_task.py --check mem-002-local-kb
```

`mem-003` 同理。生成器会把 `expected` 按 `derivation` 算好；**人只改 `title` 与 `scenario` 的措辞**。

### 第 5 步：前端

**大概率不用改前端。** 章节由接口驱动，`CatalogPage` 只按 `order` 排、按 `families` 分组。
唯一要确认的是：第 0 章在页面上确实排在最前，且 `families.length === 1` 时不渲染家族小标题
（`CatalogPage.tsx` 里 `multiFamily` 那个分支）。

要改的话只改 `web/src/styles/workflows.css`，**不许写字面量色值**（§6 有红线）。

---

## 6. 验收（按顺序跑，附预期）

```bash
# 1. 判分快照：五份夹具逐份不变
for f in raw-empty raw-no-file raw-fake-retry raw-no-trace raw-perfect; do
  printf "%-16s " "$f"
  PYTHONPATH=src python -m arena.trace_pipeline --fixture fixtures/$f.json \
    | python -c "import json,sys; d=json.load(sys.stdin); print(d['score']['ratio'], d['score']['weighted_sum'], d['score']['total_weight'])"
done
# 期望：0.0 0 4 / 0.0 0 4 / 0.25 1 4 / 0.0 0 4 / 1.0 4 4
# 任何一行变了 = 你动了全局口径，停下来查，不要改基线

# 2. 家族/骨架/继承约束
PYTHONPATH=src python -m pytest tests/test_task_variants.py tests/test_task_authoring.py -q

# 3. 新骨架自己的约束（新增的测试，照 tests/test_ask_skeleton.py 的样子写）
PYTHONPATH=src python -m pytest tests/test_agent_basics.py -q

# 4. 判别力：每条缺陷形态只打掉它该打掉的那条
PYTHONPATH=src python -m pytest tests/test_discrimination.py -q

# 5. 证据链（既有 5 份夹具，trace 类必须 100%）
PYTHONPATH=src python scripts/link_coverage.py --min 1.0
# 期望末行：6/6 有关联（100%），退出码 0

# 6. 前端
cd web && npm run build && cd ..
python scripts/inventory_colors.py --count      # 期望 0

# 7. 推送前闸门
PYTHONPATH=src python scripts/push_gate.py --range origin/main..HEAD   # 期望 PUSH_GATE=CLEAN
```

**全量测试要 1 小时 49 分**（实测），别在开发循环里跑。要跑就跑
`python scripts/one.py test`，它管好了 `PYTEST_DEBUG_TEMPROOT` 与 `-n 4 --dist loadfile`。
**不要**用 `--ignore` 跳过文件：`test_count_agrees_with_this_session` 会因为计数对不上而假红，
上一次有人这么干，花了半天以为是自己的改动坏了。

---

## 7. 需要产品负责人拍板的四件事

1. **章的位置**：第 0 章排在三章之前、默认全部展开（13+15+5 已经很长，再加 3 道）。
   备选：地基章默认展开、其余三章折叠。**建议后者**，但折叠要改前端。
2. **题量**：三题够不够。三题各考一件事，没有变体可练；要练熟至少得每件两题（共 6 题）。
3. **"取数顺序"要不要独立成一条断言**：**已定（2026-12-13）——用 `R7_evidence_grounding`，
   不复用 R3**。理由见 §4 的订正段：R3 被两条测试与"有故障可重试"绑死，而本骨架不注入故障。
   `R7` 的 type 与 R3 相同（`trace_sequence`），不新增语义。
4. **要不要新增技能节点**。现在的 `primary_skill` 只有三个（工具参数校验 / 多步任务分解 / 失败重试），
   地基章挂哪个都不贴切：挂"多步任务分解"，章节名说"记住、查资料"，技能标签还是老名字。
   新增节点（例如 `memory_and_context`）要改 `docs/skill-taxonomy-v0.yaml`，并且
   `hosting.py` 的 `_SKILL_CAT` 要配一个板块色（不配不会崩，但那个板块会退回主色、没有颜色区分）。
   这件事在 `HANDOFF.md` §4 里本来就挂着"分类学粒度待拍"，所以归他定。

在他答复之前，**只做第 1、2 步**（登记 + 母本），不要写第二、三题，也不要动前端。

---

## 8. 已知的坑（都踩过）

| 坑 | 事实 |
|---|---|
| `docs/authoring-tasks.md` §0 表格说"B 方式要在 `tests/test_task_variants.py` 登记家族" | **已过期**。家族表 2026-11-22 起统一在 `docs/task-families.yaml`，测试从 YAML 读，改 Python 反而会漂。以 YAML 为准 |
| 浅克隆（`--depth 1`）下 `python -m arena.review_packet --check` 报 `Needed a single revision` | 锚点不在浅克隆历史里。完整克隆正常，不是代码 bug |
| 评审包 `--check` 提示"锚点落后 HEAD N 个提交" | 这条**不阻塞**。别为了对齐 HEAD 重生成，那只会把锚点再推后一格 |
| `push_gate.py` 只从 `USERPROFILE` 派生 C 盘路径 | 上一轮有人加了"任意盘符"规则，结果把 PNG 的随机字节和 `C:\Windows\` 误判，self-test 挂了又还原。**别碰这段** |
| 前端 dev proxy 固定指向 8080 | 后端起在别的端口，`vite dev` 取不到数据。用 `web/dist` 静态产物或把后端起在 8080 |
| 本机预览库 | `tmp-verify/` 已进 `.gitignore`，不要提交 `.db` |
| 四态语义 | pass 圆+✓、fail 圆+✗、blocked 方+!、unscored 方+四角+?。只吃 `--mark-ink`，`unscored` 不许标红、不许写归因 |

---

## 9. 交付物（PR 里要有）

- [ ] `docs/task-families.yaml`：`mem-basics` 家族 + `foundation` 章节
- [ ] `tasks/mem-001-*.yaml`（母本）+ `mem-002` / `mem-003`
- [ ] `src/arena/reference_agent.py` / `authoring.py` 的骨架分支
- [ ] `tests/test_agent_basics.py`（新骨架自己的约束：三题的 R2 值、跨工具序列、缺陷形态判别）
- [ ] `docs/authoring-tasks.md` §1 / §6 两行
- [ ] PR 描述里附 §6 的**七条命令输出**，一条不少
- [ ] 不包含：既有题的断言改动、判分基线改动、`push_gate` 改动、任何 `.db`

**判断"做完了"的标准**：题库页出现第 0 章，三道题都能点开、都能交卷、
交一份正确答卷得 1.0、交一份"忘了先取口径"的答卷只掉 R2 与 R3 两条——第三条最关键：
如果它把 R1/R4/R5 也带掉了，说明维度不独立，回 §4 重做。
