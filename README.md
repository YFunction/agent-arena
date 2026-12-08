# Agent Arena

Agent 开发学习者的自适应诊断与训练闭环（第二十届全国大学生软件创新大赛参赛项目，AI+学习方向）。

> 匿名纪律：本仓库及所有提交记录不得出现真实姓名、学校名称。协作者一律使用代号（学生A / 学生B / 评审）。

## 结构

```
docs/       数据模型、spike 结论、任务规范
tasks/      任务 YAML 定义（技能节点 + 原子 rubric + 测试输入）
src/arena/  薄服务层（评测 / 状态 / 复习 / 排程，按步逐个加入）
tests/      pytest 用例（每步验证沉淀于此）
workbench/  Streamlit 内部工作台（不进交付物）
```

## 环境

```bash
python -m venv .venv
.venv/Scripts/activate        # Windows
pip install -r requirements.txt
copy .env.example .env        # 填入 API key，勿提交 .env
```

## 看成品（`preview.bat`）

双击根目录的 `preview.bat`：起服务、开一条会话、打开浏览器。屏幕上给六个地址
（做题 / 刷题区 / 报告 / 掌握度 / 复习 / 用户须知 + 一条已交卷的演示报告），
点左侧栏就能在六页之间走；左栏底下还有一个「换配色」，在蓝白与粉白之间切，选择记在浏览器本地。

`web/dist` 已构建时，脚本还会打开 React 工作台 `/s/<token>/app`：它从路径读 Token 自动连接，
展示真实概览、报告、复习、证据与提示；领取下一题后会切到新会话，从做题页回来自动刷新。
构建方式与手机联调见 [`web/README.md`](web/README.md)。

**刷题区**（`/s/<token>/problems`）是按知识点分的题库，格局照用户给的洛谷参考：
左边导航、中间按板块列题、右边一窄栏放「今天要做的 / 我的进度 / 怎么用」。
每个板块是一张带彩色头条的卡（三组板块色只是**分类标识**，不表示状态），
板内按题单分组、组内按难度从浅到深。每题右边一个按钮：

| 按钮 | 什么情况 | 点了会怎样 |
|---|---|---|
| 开始做 | 没做过 | 开一条新链接（同一人的 `user_id`，掌握度/复习跨题累积） |
| 接着做 | 手上还有没交卷的那条 | **回原来那条**，不再新开——否则每点一次多一条并行链接 |
| 再做一遍 | 交过卷 | 开新的一条（"再做一遍"就是新的过程记录） |

开题是 **POST**（`/s/<token>/start/<task_id>`）：它会建会话（改库），GET 会被浏览器预抓、
被聊天软件预览链接时抓取，那等于"谁转了链接谁就替我开了一道题"。

```bash
python scripts/preview.py              # 同一件事，命令行版
python scripts/preview.py --no-demo    # 不预交演示答卷（报告页会空着）
python scripts/preview.py --no-open    # 只打印地址，不起浏览器
python scripts/preview.py --host 0.0.0.0   # 手机真机联调：另印局域网地址
```

三条口径：

- **库放在仓库外**（`%LOCALAPPDATA%\agent-arena\preview.db`）。它每交一次卷就变，
  放进仓库就是等哪天 `git add -A` 把它带走——`.db` 没有 ignore 规则的教训已经踩过一次。
- **演示报告是"故意做错"的那份**。报告页最值得看的是「期望 vs 实际」并排，
  交一份满分反倒只剩一句满分。源码里不写正确答案：报告页会印期望值（那是**交卷之后**
  的设计），但脚本不替人记住它，也不把它当标准答案发出去。
- **只绑 `127.0.0.1`**。这套页面没有登录，token 就是凭证，等于"谁拿到链接谁就是这个学生"。
  要让同学或老师看，是另一件事——先想清楚那条链接可以被转发。

## 跑一道题（学习者侧）

题面只写「使用工具 `fetch_orders`」——这个工具从哪来、怎么调，在这里：

```bash
python scripts/lab.py --list                        # 列任务（题号 + 标题）
python scripts/lab.py --task dbg-001-order-report   # 起本地 mock 服务，打印端点
python scripts/lab.py --show-trace report.json      # 看自己这几次到底发了什么请求
```

启动后屏幕上有服务地址、工具清单、参数签名，和一条可直接拷走的示例请求。调它用什么都行：

```bash
curl -s http://127.0.0.1:8765/tools
curl -s -X POST http://127.0.0.1:8765/tools/fetch_orders \
     -H 'Content-Type: application/json' -d '{"offset":0,"limit":10}'
```

`--show-trace` 收两种文件：平台返回的报告（`report.json`），或你提交时那份原始 JSON
（含 `trace` 即可）。它把逐次调用排成一行一条：

```
#  工具            参数                            状态
------------------------------------------------------------
1  fetch_orders  limit=10 offset=0               success
2  fetch_orders  limit=10 offset=10              error (500)
3  fetch_orders  limit=10 offset=10              success
```

四点要说清，免得误会：

- 这个服务**只按任务声明回放数据，不判对错**。本地调通 ≠ 能拿分，判分在提交之后；
- 它**不打印任何判分信息**（故障位、期望值、断言 id）。这是故意的：印出来就等于替学习者
  跳过「发现服务会失败」这一步，重试类题目会直接失效。`tests/test_lab.py` 有一条用例盯这个；
- `--show-trace` **不给返回体**，只给请求参数与状态码。返回里有几行、合计多少正是要你自己
  发现的东西——给了它，「发现异常」就退化成「读一段字」；
- 分层提示按钮还没做：它涉及「看提示要不要在掌握度上降权」，见 `docs/BACKLOG.md` B-32。

后端已提供练习领取、复习作答、证据地图、分层提示、陌生变体验证、本人数据汇总和管理端任务质量接口。
路由、JSON 形状与当前内容覆盖范围见 [`docs/learner-backend-plan.md`](docs/learner-backend-plan.md)；
Android 已有可编译的新版界面初稿，涵盖概览、证据地图、提示、迁移验证与作者质量预览；
页面结构、视觉规则和接口对应见 [`docs/android-ui-v2.md`](docs/android-ui-v2.md)。
Android 原生页尚未接线；可用的 React 工作台走同一组 HTTP 接口。
`web/` 是 React/Vite 工作台：后端直接托管 `web/dist`，`python scripts/preview.py` 会打印
`/s/<token>/app` 并从路径读 Token 自动连接；前端连接真实数据后不再回退到离线样例。
构建、开发模式与手机联调见 [`web/README.md`](web/README.md)。
Windows PowerShell 请先 `cd D:\软创\agent-arena`，
执行 `$env:PYTHONPATH='src'`，再运行
`.\.venv\Scripts\python.exe -m arena.submission_api --db arena.db --admin-token local-dev-token`。

## 没有 agent 的 AI 也能做完（粘贴版 / 双击版）

上面那节要求"助手能自己发 HTTP 请求"。网页版聊天（豆包、DeepSeek 网页）做不到——
让它"访问这个地址"，它能写一段代码，但那段代码得有人跑。所以做题页第 2 块多了一行：
**用粘贴版做题**（`/s/<token>/manual`）。

| 做法 | 学生做什么 | 什么时候用 |
|---|---|---|
| **粘贴版** | AI 说调哪个工具、参数多少，原样贴进那一页的框；服务器替它调，页面出现结果，整段贴回给 AI | 只有网页版聊天；不装任何东西 |
| **双击版** | 让 AI 把整套调用写成一个 `plan.json`，和下载的 `arena-run.bat` 放进同一文件夹，双击 | 想少来回几次；Windows 自带的东西就够，不用装 Python |

两条路走同一本账（`session_calls`，序号由**服务端**给），所以下面三条是硬边界：

- **抄错不算一次调用**：工具名不在清单、抄漏必填参数、JSON 写坏——拒掉且一次都不记。
  那是学生的手，不是 AI 的决定；记上去，他的能力账上就多一条没犯过的错。
  反过来**取值错照记**（`limit=999`）：那是 AI 写的，交卷时该由判据说它错在哪。
- **刷新不会重复扣一次调用**：`POST` 执行完立刻 303 回 `GET`，结果从库里读。
  让 POST 直接渲染结果的话，按一下 F5 就是第二次调用。
- **失败就停**：某一步返回 4xx/5xx 且不在 AI 写的 `retry_on` 里，后面的步骤不执行。
  批量执行器若"跳过失败继续跑"，就把「它会不会重试、会不会换路」这一维考掉了。

双击版文件是**纯 ASCII**（4KB）：`cmd` 默认代码页是 936/437，中文注释到别人机器上会变乱码，
最坏把一行代码变成另一行。学生看的中文说明在网页上。它自带一段 Windows 自带的脚本运行时，
双击后自己解到临时目录再跑、跑完删掉，所以不需要装 Python。

## 加一道题（内容维护侧）

任务库现在 33 道（五个家族 8/9/5/6/5，难度 1/2/3 全档覆盖；三套判分骨架）。加题**不用改测试代码**：

```bash
python scripts/new_task.py --list                      # 各家族梯度，看缺哪一档
python scripts/new_task.py --new --family retry-drill \
    --id ret-008-xxx --title "……" --rows 28 --page 10 --write
python scripts/new_task.py --check ret-008-xxx         # 只查这一道，实测 0.6 秒
```

三条口径写在代码里：

- **期望值不手抄**。生成时按任务自己声明的 `derivation` 现算（与判分侧同一条规则），
  改数据后 `--check` 会直接把正确值打出来；
- **数量不写死**。加题必须在 `docs/task-authoring-log.yaml` 写一句 `why`（这题变的是什么）——
  原来"改测试里写死的数字"这道闸是假的：改数字不需要判断；
- **家族表单一来源**。`docs/task-families.yaml` 一份，测试、脚本、文档共用。

判据仍在测试里：`--check` 报的每一条都对应 `tests/` 中一条用例；规矩与陷阱见
`docs/authoring-tasks.md`，并行开线程加题见 `docs/parallel-authoring-brief.md`。

## 今天该复习什么（提醒页数据侧）

```bash
python scripts/review_page.py                                   # 内置演示数据（不联网、不留库）
python scripts/review_page.py --db arena.db --user s1            # 读真实库
python scripts/review_page.py --at 2026-11-22T21:00:00+08:00     # 把「现在」钉死，便于对照
python scripts/review_page.py --json                             # 打成 JSON（页面接线用）
python scripts/review_page.py --at 2026-11-24T21:00:00+08:00 \
    --out android/app/src/main/assets/reminder.json              # 重生成 Android 页的数据
```

输出是页面要显示的**数据**（`src/arena/reminder.py` 的 `build_reminder`），不是页面：

```
今天 2 项要复习
  1. 工具参数校验 — 重做上次出错的那一页，逾期 2 天（订单数据核对报告（调试向））
  2. 多步任务分解 — 原题重做，今天到期（订单汇总交接（信息不全，先确认再动手））
另有 1 项排到明天——一天不塞太多，它们不会丢
```

三条口径写在代码里、也有测试盯着：每日上限来自用户设置（默认 2），看不完的项**不删**、
但必须在页面上被点名；`cap=0` 说的是「今天你设成了不复习」，跟「今天没有要复习的」是两句话；
逾期按整天算，今天到期就写「今天到期」。

Android 提醒页（`ReminderScreen.kt`）只摆位置：顺序就是这份 JSON 的顺序，页面不重排、不截断、
不改写标题。`tests/test_reminder_asset.py` 拿同一个 `at` 重算一遍逐字段对账，asset 过期或手改都会红。

## 开发流程

**给 AI Agent 的开工上下文先读 `docs/agent-guide.md`**（硬口径、已否决的外部建议、已知坑、当前该干什么）。

协作规范见 `docs/COLLABORATION.md`；开 PR 时的验收清单由 `.github/pull_request_template.md` 自动带出。

### 改完代码，一条命令（`go.bat`）

```bat
go.bat            :: 闸门 → 判评审包要不要重建 → 跑一次全量测试 → 汇总
go.bat gate       :: 只跑推送内容闸门（秒级）
go.bat docs       :: 只问「评审包还准吗」（秒级，不重跑测试）
go.bat test       :: 只跑全量测试
go.bat pack       :: 强制重生成评审包 + 自检
```

git bash / macOS / CI 里等价的是 `python scripts/one.py [stage]`；`go.bat /nopause ...` 不按键、
只靠退出码传判定（0 全绿 / 1 有红项）。

它替掉的四条手工命令，每条都带一个容易记错的细节：

| 手工命令 | 那个细节 | 记错的后果 |
|---|---|---|
| `PYTEST_DEBUG_TEMPROOT=<本轮新建的空目录> pytest tests/ -q -n 4 --dist loadfile` | **每轮换新目录**；`-n 4 --dist loadfile` 与评审包记录的口径一字不差 | 复用旧目录 → pytest 收尾删编号目录被沙箱删守卫拦下 → `SystemExit(1)`，**汇总行还被 traceback 顶掉**，看着像测试挂了 |
| `python src/arena/review_packet.py` | **只有用例数 / 代码行为 / 任务库或夹具变了才要重生成** | 纯文档改动也重生成 = 白等一次全量测试 |
| `python scripts/push_gate.py` | 必须 `PUSH_GATE=CLEAN`；`NO_COMMITS` **不是** CLEAN | 空范围当绿灯，等于什么也没验 |
| 提交 → `git push` | 闸门扫的是已提交历史，不是工作区 | 未提交时跑闸门，看不出任何东西 |

`scripts/one.py` 另外做对两件事：**整轮只跑一次全量测试**（先用 1 秒 `--check` 判包要不要重建，
要重建就由重建过程跑那一次），以及**按失败代价排序**（秒级的闸门排最前，别等十几分钟才发现推不了）。
日志每轮落在 `logs/one-<时间戳>.log`（已 gitignore，里面含本机绝对路径）。

交接说明见 `HANDOFF.md`，润色范围见 `docs/peer-brief-mvp-polish.md`。

## 测试证据（评委/评审可直接复核）

「测试全绿」这句话本身不是证据。每次全量运行都会留一份档案：

```bash
python scripts/test_evidence.py      # 跑一遍 pytest，把结果写成档案
```

中文 Windows 直接运行 pytest 时先在 PowerShell 设置 `$env:PYTHONUTF8='1'`，确保子进程输出与父进程解码一致；`verify.bat` 已自动设置。重生成评审包可运行 `python src/arena/review_packet.py --parallel`（需本地安装 `pytest-xdist`），此模式会实时输出测试进度。

产物在 `docs/test-evidence/`：

- `INDEX.md`——一行一次运行：时间、commit、通过/总数、失败数、耗时，点进去是当次全文；
- `<日期>-<sha7>.md`——结论 + 运行身份（commit / 分支 / 工作区是否干净 / Python / pytest / 依赖 pin）
  + 自校验类与变异类测试计数 + **逐文件用例数** + 失败用例（若有）+ 复现命令；
- `<日期>-<sha7>.json`——同一份数据的机器可读版。

档案由脚本生成、不手改；工作区有未提交改动时会显式标注「对应工作区状态而非干净提交树」。
判定「干净」时排除 `docs/test-evidence/` 自身——否则每份档案都会因为「要写这份档案」而自称不干净。
最近一次干净树运行：`1852 passed / 1852 total`，被测提交 `75a6e38`（见 `INDEX.md`）。

## 文案总表

页面上每一句 Android 端用户能看到的字都收在 `docs/copy-inventory.md`（195 条，带 `文件:行` 定位）。
**Web 那五页（`hosting.py` / `ui.py` 渲染的）不在表里**——这是已知缺口（BACKLOG B-96）：
提取器只扫 Android 的 Kotlin 与两个数据层模块，改 Web 文案时别去表里找，
直接改源码、靠页面判据兜。
表由脚本从源码生成、**不许手改**——手改会让表和代码脱钩，变成错的第二真相源。

```bash
python scripts/copy_inventory.py          # 改过文案后重生成
python scripts/copy_inventory.py --check  # 只校验；不同步时退出 1
```

`pytest tests/test_copy_inventory.py -q` 里还有两条额外的锁：一是**提取器不许静默空转**
（扫到的条数少于阈值就红，否则空表对空文件也会「一致」），二是**页面不许出现评价性用词**
（「不错」「加油」「满分」这类，那是「复述不判分」这条对外承诺的机器判据）。

### 跑测试到底要多久（2026-12-05 实测）

三个不同的事情，速度差三个数量级，别混着算：

| 做什么 | 花多久 | 谁在用 |
|---|---|---|
| **判一次提交**（`prepare` + `evaluate`） | **42 ms**；含落库 66 ms | 学习者每次提交，已经是 OJ 级 |
| 改一道题后自检（`scripts/new_task.py --check <id>`） | 0.6 秒/题 | 加题、改数据 |
| 评审包一致性（`src/arena/review_packet.py --check`） | 6 秒（大头是真收集一次用例数，进程内只算一次） | 收工前 |
| 单文件回归（`pytest tests/test_mock_tools.py -q`） | 0.3–30 秒 | 改哪块跑哪块 |
| **全量回归 · 并行**（`pytest tests -q -n 4 --dist loadfile`，2903 用例） | **616 秒（10 分 16 秒）**，2026-12-05 实测 | 日常 |
| **全量回归 · 串行**（`pytest tests -q`，2903 用例） | **未在 2903 用例下重测**。1912 用例时是 758 秒（12 分 38 秒），当时并行/串行约 3.2×，照此**推算**约 32 分钟——这是推算，不是实测 | 交付证据（更保守） |

洛谷那种「几秒出结果」是**判一道题**，对应第一行：我们比它快——它还要编译 + 跑测试点，
我们只读 trace 判断言。第四行以下是**给整个仓库做体检**（2903 个用例，其中一批要起子进程、
起 HTTP 服务、建 SQLite 库），性质不同。

2026-11-23 那次优化把全量从 16 分钟压到 **4 分钟（并行）/ 12.6 分钟（串行）**，当时是 1912 个用例。
用例数后来涨到 2903，同一台机器上并行现在是 **10 分 16 秒**（见上表）：优化本身仍然成立，
绝对时间随用例数涨了。账是按**逐用例计时**算的，不是猜的（junit `time` 属性）：

- 原来 **161 个用例 ≥2 秒，合计 752 秒 = 78% 的时间**（它们只占用例数的 8.5%）；
- 头号大户是 `tests/test_review_packet.py`：22 条用例共 **306 秒 = 32%**。根因不是"测试多"，
  而是每条用例各起一次 `pytest --collect-only` **收全仓**（单次 8.4 秒）来数用例数 ⇒
  同一个数字被算了 20 多遍。改成「同一份 `tests/` 快照进程内只数一次」后这个文件降到 ~60 秒；
- 次之是每次建临时库都要把当时 25 道题逐条注册（各一次事务提交 = 各一次 fsync，实测 1.7 秒/次；
  现 27 道，量级不变）。
  合并成一个事务后 1.2 秒，且**语义更严**（中途失败不再留下"前 k 条已注册"的半成品库）。

两条守卫替"提速没把测试改弱"作证（都在 `tests/test_review_packet.py` 与
`tests/test_bootstrap_atomic.py` 里，可变异验证）：

- 用例数走**两条独立路径**对账（pytest 自报的汇总行 vs 我们自己数的 nodeid 行），
  再加一条"与本次会话自己收集到的数相等"——把计数改成常量，这条立刻红；
- 库内容走 **`iterdump()` 逐行比对**（与逐条提交时相同）+ "第 k 条失败则一条都不落"。

并行与串行的等价性不是口头保证：两份 junit **逐用例比对，当时 1912 例的 outcome 集合完全相同**，
唯一差异是那条交叉校验用例在 xdist 下按设计跳过（每个 worker 各收集一遍，与会话级总数不可比）。

两点实话，免得复核时误会：

- 串行跑一次在 1912 用例下是 12~13 分钟（机器上有并发时会到 16 分钟）；涨到 2903 用例后**没有重测**，
  照当时的并行/串行比值推算约 32 分钟。**并行用于日常，串行用于交付**：
  默认 `verify.bat` 跑串行，加 `/fast` 才并行——刻意如此，否则"串行/并行一致"这件事
  再也没有人去验证；
- 跑完可能看到一段 `atexit cleanup_numbered_dir` 的 traceback——那是 pytest 收尾时删自己的临时目录，
  被本机沙箱的批量删除保护拦下了。它发生在**测试结束之后**，不影响用例结果；档案里的数字取自 junit。
  要是它把退出码改成了非 0（临时根里攒的旧目录多到被拦），`go.bat` / `scripts/one.py`
  每轮新建一个空临时根，从源头避开。
- 只改了档案模板、不想再等十几分钟时：`python scripts/test_evidence.py --rerender docs/test-evidence/<档案>.json`，
  按同一份运行数据重排 `.md`（不重算、不追加索引行）。

