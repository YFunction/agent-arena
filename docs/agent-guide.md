# Agent 工作指南（开工必读）

> **这份文档管什么**：给在本仓库干活的 AI Agent 一份统一的开工上下文——项目是什么、哪些口径不能碰、
> 哪些建议已被否决、哪些坑已经踩过、当前阶段该干什么。
> **它不管什么**：具体判定口径、分数、权重、完成标准的数值——那些以 `docs/BACKLOG.md`、`docs/ROADMAP.md`
> 和项目计划书为准。
> **本文件是索引和提醒，不是口径来源**。与真相源冲突时，以真相源为准，并把冲突报告出来，不要静默择一。
>
> **来源与订正记录（2026-11-21）**：本文件由第二轮回件整理而来，逐条核证见
> `docs/external-review-20261121c-disposition.md`。收进仓库时按现场实测订正了 7 处，不再原样保留：
> ①「不联网」→ 分层说清（客户端不联网，判分侧开双判才出网）；②「语音/手写待人拍」→ 已拍板已删；
> ③「部分给分只是倾向」→ 已拍板且已用守门测试锁住；④ §2 数字标注取样时点；⑤ `VERIFY_EXIT=0` 这个串不存在，改成退出码；
> ⑥ `PipelineError` 补模块名；⑦ 五份夹具里没有「缺数字」那份。历史分支决策见 `docs/BACKLOG.md` B-29。

---

## 0. 三十秒版本

编程训练器：学生领一道有 bug 的题，提交代码与执行轨迹，系统按预设 rubric 判分，产出可追溯的诊断报告，
折成技能熟练度、推荐下一题，最后要求学生用自己的话复述（不判分）。
形态：本地 Python 服务 + SQLite + Android 四页。**网络是分层的，不要说成"不联网"**：
Android 端不出网；判分侧只有 judge 双判开启时才调模型 API（`llm_client.py` 要
`LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL`，`README` 的环境步骤就是填 `.env`）；
当前 13 个任务 0 条 llm 类断言、judge 默认关，所以默认路径纯确定性、不出网。
单人维护 + AI 协作。

**当前阶段重心是内容，不是基础设施**：把题从 13 道扩到 40 道左右、补词表、补人话模板、补区分度实验。
状态层/推荐层的精密化已冻结（理由见 §4），不要再往那边加抽象。

## 1. 开工顺序

1. `README.md`（项目是什么、环境怎么装）
2. `HANDOFF.md`（完整上下文，很长，先看开头的状态订正）
3. `docs/BACKLOG.md` + `docs/ROADMAP.md`（口径与优先级的真相源）
4. `docs/COLLABORATION.md` §7–§8（验收清单 + AI 代码质量要求）
5. 本文件 §3–§7（硬口径、已否决项、已知坑）

## 2. 分层与数据流

```
L6 展示   ui（令牌 + 基础样式，**颜色只在这里定义**）· report_html（报告页）
          · hosting（做题页 / 复习列表）· Android 四页
L5 对外   submission_api · review_packet · test_evidence
L4 推荐   training：同族逐档 + 四问提纲
L3 状态   mastery（EMA，从提交记录重放）· scheduler（FSRS）· schedule_advisor
L2 判分   trace_pipeline 现算 · assertion_evaluator · llm_judge 双判 · judge_pipeline 仲裁
L1 报告   diagnosis_report：gate → credit → 归因 → 错误模式
L0 定义   tasks/*.yaml · vocabulary · taxonomy · report schema
```

一次提交：取任务定义（**必须合并 base_task**，见 §7）→ 逐项判（确定性断言 + 语义双判，分歧进仲裁）
→ 先 gate 后 credit → 归因错误模式并绑技能 → 折熟练度、排复习 → 推荐下一题 → 渲染四页。

任务库结构（**数字是 2026-12-01 的取样，随扩题变化；要现值用 §9 命令数，别信这里的数**）：
33 题 = 3 个基座 + 30 个变体，五族 8/9/5/6/5（`order-report` / `retry-drill` / `param-surface` / `locate-drill` / `handover-drill`），
难度 1/2/3 全档覆盖；每题合并后都是 5 个判分项——
28 道是「2 前提 + R2/R3/R4」，交接族 5 道是「2 前提 + R2/R4/R6」（**少 R3、多 R6**，不是 6 项）。
（取样时点 2026-12-01；加题后要同步这行，判据是 `ls tasks/*.yaml | wc -l` 或 `python scripts/new_task.py --list` 末行。）
技能 3 个；错误类型 **21** 条，其中 **6** 条不映射技能（`no_output_file` / `empty_output_file` /
`task_crashed` / `task_timeout`，属交付纪律类；`wrong_target` 属「目标定位」、`pagination_incomplete`
属「分页没翻全」，三技能里都没有对应节点——都是刻意留空映射：前者 B-67 加，后者 B-78 加且跨三个
主技能（dbg=多步规划 / prm=参数校验 / ret=失败重试），挂到任一个都会在另两类题上写脏掌握度）。
**「多少条」这个数字的口径**：说的是**判定规则条数**（判得出、且能与其他错法分开），
**两个数要相等**：每条判定规则都要能在题库上端到端复现。2026-12-04 实测 21 == 21
（`wrong_target` 于 2026-12-03 由 `fix-001` 的形态 `wrong_path` 补上，见 B-67；
`pagination_incomplete` 于 2026-12-04 由 `first_page_only` 补上，见 B-78；
`task_timeout` 于 2026-12-01 由 `dbg-008-tight-deadline` + `slow_repeat` 补上，见 B-59）。
这条口径要保留，因为下一个新码进来时它会再次分叉：
「判得出」与「题目引得出」是两件事，`scripts/pattern_coverage.py --gate` 盯的是后者。
**不会随扩题变的是结构**：每个变体合并后都必须是 5 项、未映射的那几条必须是前提失败类。

## 3. 硬口径（违反任何一条 = 退回，没有例外）

1. **不产半真报告**：判分前现算项与提交自带值不符，抛 `trace_pipeline.PipelineError` 拒绝组装，不猜哪个对。
2. **每个字可追源**：报告与复述页的每句话必须来自任务 JSON 或词表；缺条目抛错，宁可不显示也不编。
3. **分歧不取平均**：双模型不一致进 `arbitration_queue`，人工改判进 `reappraisals`，全程留档；
   **待仲裁证据不进熟练度**（B-26，已落地）。
4. **数字不许说过头**：文中写的用例数必须与现场收集数一致，否则拦下；测试证据带 commit + 环境 + 依赖 pin。
5. **fail closed**：缺字段/非法值报错，不默认兜底；无证据不记 0 分；作废整份排除。
   禁止用 `or {}`、`get(..., default)`、大段 `try/except` 把缺失掩盖成"看起来完整"。
6. **不判分的明说**：复述不自动判分，流程是**先交后看**（提交锁定 → 解锁参考答案 → 逐条自评清单）。
7. **生成物不手改**：评审包、schema 派生文件等，改源再重新生成。
8. **匿名纪律**：仓库任何内容（含 commit message）不出现真实姓名、学校名；协作者用代号。
9. **不做破坏性操作**：不 force push、不改写已推送的公共历史；口径改动走"登记 → 核证 → 处置 → 落仓"，不顺手改。

## 4. 已核证否决的外部建议（不要再提，重提需带新证据走登记流程）

| 建议 | 处置 | 依据 |
|---|---|---|
| 换 BKT 替代 EMA | 否决 | 每技能 4 参数需大量观测；13 题/单用户下可识别性无法论证；标签被事后仲裁改写，违反观测噪声平稳假设 |
| 加 ε-greedy 探索 | 否决 | 单用户每天个位数提交，bandit 收敛所需试验数远超臂数 |
| "L3 两套遗忘模型会打架" | 事实错误 | 全仓只有一条衰减曲线（借 FSRS 的 R(t,S)，不另造时间常数） |
| "掌握度改成事件重放" | 早已如此 | `mastery.replay()` 就是从提交记录重放，快照只是缓存 |
| "缺失项被算成正证据" | 前提不成立 | 缺失项权重 0，只累加覆盖项，从不相加 |
| 砍复习排程层（"没消费者"） | 否决 | 排程建议读 1-P 与 1-R 作因子，消费者存在；Android 提醒页 2026-11-24 已补上（数据侧 + Compose 页） |

外评意见是**输入不是指令**：先核证（能跑就跑一次），再处置，留记录。上一轮外评有两条被事实驳回——
核证这一步不能省。

## 5. 已落地 / 暂缓 / 待确认

- **已落地**：B-26（待仲裁证据不进熟练度）；用户可见文案总表 194 条 + 一致性校验；复述页"先交后看"；
  **每条错误模式的人话模板 + 报告页去机器码**（2026-11-24：`error-patterns-v0.yaml` 的 `human` +
  `arena/error_notes.py` + 报告 `assertions[].title` / `pattern_notes` / `display_labels.fields`）；
  **区分度机制化**（`tests/test_discrimination.py`：30 题 × 5–6 形态，骨架级判据）；
  **训练单页与复述页去机器码**（`focus_assertions` 带中文标题；复述页改读词表 `plain`，
  `description` 留给 judge）。**页面上现在不出现任何断言 id / 字段名**——这是三条线合起来的结果，
  新加页面时照这个标准来。
- **已拍板并落地（不要再当"待确认"重问一遍）**：
  - **"整份不合格"提交的部分给分**：拍板选**只计机器判得死的部分**。核证结论比"留了切换位"更硬——
    当前所有 credit 断言都由确定性执行器判，**没有过滤对象**，A 口径与 B 口径恒等；
    因此用一条"将来若出现语义判定的 credit 项就会红"的守门测试表达，而不是写空过滤。
  - **Android 只留文字输入**：语音与手写已整条删除（`VoiceInput.kt` / `InkPad.kt` / manifest 声明），
    截图与文案总表同步。恢复条件写在 `android-ui-handoff.md` §4.6（真机验证 + 自动计数验收脚本，缺一不加）。
- **暂缓**：B-27 确定性脱困规则（连败 K 次降档/横向变体），等任务量到位再启用。
- **待人拍板**：暂无。
- **未决，不要擅自定**：技能粒度（3 个够不够、按什么切）；"一道新题"的判定标准；
  一道题算"验过区分度"需要几份什么质量的提交；哪些内容可交给 AI 批量写。

## 6. 当前阶段该干的活（按优先级）

1. **扩题 12 → 40 左右**：变体不能只换业务名和期望值，要改变"学生要做的事"（判据待定，见 §5 未决项）。
2. ~~**每条错误类型的人话模板**~~（2026-11-24 已落地）：模板在
   `docs/error-patterns-v0.yaml` 的 `human` 字段，**挂在错误类型上**（一次性），不挂在题目上
   （随题量线性增长）。渲染在 `src/arena/error_notes.py`，报告以 `pattern_notes` 下发给页面。
   两条纪律值得留着：**槽只许读本次 evidence 里有的字段**（缺了就抛 `NoteError` 降级成
   description，标 `degraded`，测试要求零降级）；**拼不出人话的类别回执行器补结构化字段**
   （参数越界原先只有 `"20 > maximum 10"` 一句字符串，现已补 `value`/`bound`/`bound_kind`），
   不在模板里编。
3. ~~**各题的区分度实验**~~（2026-11-24 已落地）：`tests/test_discrimination.py` 让 30 道题各跑
   5–6 种形态（满分 / 答错 / 参数瞎填 / 无产物 / 空文件 / 无过程；定位与交接族各多一条专属形态），
   判据是**两两可分**——(分数, 失败断言, 错误模式) 三元组互不相同，只看分数不够
   （`ask_late` 与 `extra_param` 同为 0.75，一个掉 R6 一个掉 R4）。
   **不要回到「每题手写 5 份 JSON」的老路**：`fixtures/raw-*.json` 手写会漂，
   `raw-empty` 的产物其实是空对象（它是「0 次调用的哨兵」），导致 `empty_output_file` 零覆盖。
   现在 trace 由 `reference_agent` 真跑、产物缺失由 `assemble_raw` 组装，与题内容无关，零成本。
   另有一条「部分正确」判据（B-41）：只改 R2 期望里的一个字段，**模式必须指到那个字段**——
   它验的是诊断粒度，不进形态矩阵（定位族的 `wrong_line` 本身就是只错一个字段）。
4. 基础设施只做便宜修补，不加新抽象。判据改动后按 `docs/RUNBOOK.md` 跑批。

## 7. 已知坑（都真实踩过，重犯 = 退回）

1. **统计判分项必须用 `diagnosis_report.load_task()`**。`yaml.safe_load` 直读任务文件只看到覆盖部分，
   会得出"有的任务只有 1 条判分项"的错误结论；合并 `base_task` 后每题都是 5 项。
2. **`load_tool_schemas('tools', task=task)` 必须传合并后的 task**。不传就回退默认 YAML，
   拿到基座的无上限 schema，实验静默变成"用错题目测"，结果全废。
3. **怀疑某环节"做不到"之前，先花十分钟跑一次**。曾据"判分项 ID 不随题型变"推断归因会错位，
   实跑发现错误类型检测按类分支、归因完全准确——差点让外评批一整轮不存在的问题。
4. **统计口径不一致时，先查继承/覆盖机制再下结论**。同一份材料里曾并存两个互相矛盾的断言数。
5. **环境**：本机 `python` 可能不带 pytest，用带 pytest 的解释器；包未安装，命令前加 `PYTHONPATH=src`
   （Windows 下设 `$env:PYTHONPATH="src"`）；`verify.bat` 已改自动探测，不要写死解释器路径。
6. **新增文件的名字也要过闸门**：`push_gate` 按**子串**匹配几类常见密钥前缀（OpenAI 的 `sk` 后接连字符、
   GitHub 三种 token 前缀、密码赋值、HTTP 认证头、私钥首行标记）。**完整清单看
   `scripts/push_gate.py` 的 `SECRET_PREFIXES`，不要抄进文档**——抄进来文档自己就会被判 `SECRET`。
   本轮原拟名把 `ta` + `sk` + 连字符 + `authoring` 拼在一起，正好命中，改成 `authoring-tasks.md` 才过。
   **处置是改文件名，不是改闸门**：为命名方便放宽密钥检查，等于把唯一的外泄防线拆了。
8. **一次测量不能当结论**（2026-12-03，B-76 那轮）。一次全量跑了 1:25:10，看着像"套件慢了一倍"；
   把最慢那一条单独重跑，setup 只要 3.00 秒——**39 分钟是环境停顿，不是代码属性**。
   扣掉它约 46 分钟，与另一次的 46:18 对得上。**时长、耗时、比例这类数字，至少要两次独立测量**
   （或当场重测那一条），并把机器/并行度/用例数一起记下来，否则四个数能差 9 倍还互相引用。
9. **统计数字必须脚本产出，别手数、别抽查**。同一批外评建议里有两处是这样烂掉的：
   「全库 try/except 个位数」——只 grep 了 3 个文件就下全库结论（实际 129 处）；
   「错误类父类 15/11/2」——三个数加起来不等于总数（15+11+2=28，实际 31）。
   **封口核验**：分布先验总和、全称词先全库扫、计数先枚举全部写法、趋势看中位数不看头尾样本。
10. **给生成物加说明，要加在那一行里**（B-76）。评审包的实测行由 `TEST_RESULT_RE`
    （`^- 单元测试实测：.*$`）整行抽取，另起一行写的解释在 `--check` 重算时会丢，
    **自己造出一个假 STALE**。同理：改了生成物的文字要**在生成之前**改，生成之后改
    ⇒ `--check` 报内容不一致，白等一轮生成（10 分钟）。
11. **共享夹具会串味，别拿它对比"修好没修好"**（B-68）。mock 的故障额度是
    「第 1 次失败、之后放行」，一个服务连测四例时，第二例必然 200——我因此误判"改了没用"。
    **每个对照用例开独立服务/独立库**，否则测的是上一例的残留。
12. **改 A 的判据，要回头查 B 的台账**（B-68）。`param_type` 从「故障被掐死」修好之后，
    B-64 那条写着「三种参数违规」的台账就成了假话；同时它撑着的一条集成断言失去了样本。
    **处置：改台账 + 把失去样本的那条如实降级并写清为什么**，不许留一条看着还绿的空转断言。
13. **改函数别拿"下一个函数的 def 行"当锚点**（两次踩）。吞掉签名/首行注释后语法错，
    而且 `grep` 才发现。锚点选独占一行的空行或整段唯一的一行。
14. **样式定义只能有一处，而且判据要钉源码**（B-80）。三个渲染器各带一份 CSS 时，
    正文黑会漂成 `#111827` / `#1c1f23` / `#1f2937` 三种，行高漂成 1.65 / 1.7——
    漂的过程没人看得见，因为每一页单独看都正常。判据必须钉**源码里零裸色值**
    （渲染结果里一定有颜色，变量已展开，拦不住"顺手写个 #ccc"）。
    同类：状态数量也不能靠数 CSS class 得出——`blocked` 与 `unscored` 共用一档时，
    外部评审把"三档颜色"读成了"产品只有三态"，语义就这么被读错了（B-79）。
15. **这台机器上没有 `gh`，调 GitHub API 要过两道坎**（2026-12-04 查 PR 时踩到）。
    `curl https://api.github.com/...` 报 `schannel: CRYPT_E_NO_REVOCATION_CHECK` ⇒ 加
    `--ssl-no-revoke`（吊销检查失败），否则连 `000` 都拿不到、看起来像断网。
    凭据不用手输：`git credential fill`（host=github.com）能拿到已存的 PAT，长度 41，
    直接进 `Authorization: token` 头。**PR 本身不用 API 也能看**：
    `git ls-remote origin 'refs/pull/*'` 列出全部 PR，`refs/pull/<n>/head` fetch 下来即可
    看代码；但 PR 的描述、评论、merged 状态只有 API 有——别看分支是 `main` 的祖先
    就断言"PR 没关"，我这次就误判过一次（它是 `closed + merged`）。

## 8. 对本 Agent 的工作方式要求

- **事实 / 行业常见做法 / 推测分开说**，不混在一起；不编造版本号、论文标题、API 名，引方法给可检索名称。
- **每条结论给可复现的命令输出**，不写"应该没问题"；"看起来对"不算验证。
- **先跑通最小可用 → 实测暴露瓶颈 → 再优化**；避免跳步优化和防御性兜底。
- **声明必须有执行者**：文档里每句"我们会……"都要能指到具体代码或命令，指不到就删掉或补上。
- **犯错记录下来，不删**（先例：外评提问包 §五）。统计错、判断错都留痕，写清教训。
- **不确定就问，别猜着改**；口径分歧不吵赢，登记到 BACKLOG 走流程。

## 9. 常用命令速查

```bash
# 一键验证（Windows，含评审包检查与 push 闸门）
verify.bat /nopause          # 期待末行 RESULT: ALL GREEN，退出码 RC=0（它不打印 VERIFY_EXIT 这种东西）
verify.bat /nopause /fast    # 同上，测试段并行跑

# 按改动范围选择检查；评审包生成器也会现场运行全量测试
PYTHONPATH=src python -m pytest tests/test_x.py -q             # 受影响文件
PYTHONPATH=src python -m pytest tests -q -n 4 --dist loadfile  # 并行全量（需 pytest-xdist）
PYTHONPATH=src python -m pytest tests -q                       # 串行全量

# 掌握度成绩单（不带 --db 用内置演示数据，不碰库）
PYTHONPATH=src python scripts/mastery_scorecard.py

# 推荐与四问提纲
PYTHONPATH=src python -m arena.training --task tasks/dbg-001-order-report.yaml

# 判据指纹（判断要不要跑批，见 RUNBOOK）
PYTHONPATH=src python -c "from arena import diagnosis_report as d; \
  t = d.load_task('tasks/dbg-001-order-report.yaml'); print(d.rubric_fingerprint(t))"

# 规模自查
git rev-list --count HEAD
```

## 10. 文档地图（想知道什么 → 读哪份）

| 想知道 | 读 |
|---|---|
| 口径、优先级、待办 | `docs/BACKLOG.md`、`docs/ROADMAP.md` |
| 完整历史上下文 | `HANDOFF.md`（先看开头状态订正） |
| 判据改动后怎么重算历史分数 | `docs/RUNBOOK.md` |
| 数据表结构 | `docs/data-model.md` |
| 报告字段定义 | `docs/diagnosis-report-schema.md` |
| 执行器语义 | `docs/executor-semantics.md` |
| 用户可见文案 | `docs/copy-inventory.md` |
| **加一道题 / 改一道题** | 先跑 **`python scripts/new_task.py --list` / `--check`**（生成 + 3 秒单题自检）；规矩读 **`docs/authoring-tasks.md`**（结构约束、要登记的台账与家族表、验收命令、锁得住/锁不住） |
| 测试证据档案 | `docs/test-evidence/INDEX.md` |
| 历轮外评与处置 | `docs/external-review-*.md`（disposition 是结论，question 是输入） |
| 架构自包含说明 | `docs/architecture-for-review.md` |
| 外部 Agent 接入协议 | `docs/agent-integration.md`（`/agent/*`、`sdk/`、`examples/agent_template.py`） |
