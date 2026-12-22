# Agent Arena —— Beta 版程序与源代码

> 面向 Agent 开发学习者的自适应诊断与训练闭环。
> 本项目提交的是**可运行程序 + 完整源代码**：解压后按下面三步即可在本机启动，看到与线上一致的界面与判分结果。

## 一分钟启动

环境：Python 3.11+（Windows / macOS / Linux 均可）。

```bash
# 1. 安装依赖（仅 4 个运行库，版本已钉死）
python -m pip install -r requirements.txt

# 2. 启动（Windows 可直接双击 preview.bat）
python scripts/preview.py
```

启动后脚本会自动建一条演示会话并打开浏览器。终端会打印若干地址，最关键的是：

- `http://127.0.0.1:<port>/s/<token>/app` —— 学习工作台（首页 / 题库 / 练习 / 复习 / 报告）
- `http://127.0.0.1:<port>/s/<token>/guide` —— 新手指南（服务端兜底页；站内顶栏「新手指南」为同内容文档页）

> 演示数据库放在系统临时目录，**不在源码目录内**；脚本带 `--no-demo` 可不预先交演示答卷，
> 带 `--no-open` 只打印地址。完整参数见 `scripts/preview.py --help`。

## 目录结构

```
README.md              本文件
requirements.txt       运行依赖（fsrs / jmespath / jsonschema / pyyaml）
preview.bat            Windows 一键启动
src/arena/             后端（Python 标准库 HTTP 服务 + SQLite + 断言/诊断/复习/排程）
tasks/                 37 道任务 YAML（题面、工具 schema、断言、评分、错误模式）
web/                   React 18 + Vite + TypeScript 前端（web/dist 为已构建产物）
  src/                 页面、组件、样式与接口封装
  dist/                构建产物（后端直接托管）
sdk/                   外部 Agent 接入薄客户端（ArenaAgentClient，纯标准库）
examples/              Agent 接入模板（agent_template.py）
docs/                  技术文档（数据模型、诊断报告 schema、错误模式词表、Agent 协议等）
  agent-integration.md     外部 Agent 接入协议与端点说明
  agent-guide.md           架构与判分口径速查
  data-model.md            数据结构（21 张表、字段与约束）
  diagnosis-report-schema.md / .json   诊断报告结构与字段语义
  error-patterns-v0.yaml   错误模式词表（31 种，含人话解释与下一步提示）
  executor-semantics.md    断言执行器语义
  task-families.yaml / skill-taxonomy-v0.yaml   题型家族与技能体系
  learner-appearance.md    学习页外观与操作
scripts/               运行与演示脚本（preview.py / lab.py / accounts.py / new_task.py 等）
```

## 产品一分钟看懂

1. **题库**：37 道任务，覆盖 7 个题型家族、4 个学习章节、3 个技能维度（多步任务规划 22 题、失败重试 9 题、工具参数校验 5 题、1 道先问口径的综合题）。支持搜索、章节/难度/状态筛选。
2. **做题**：左侧「题目 / 评分标准 / 接入 Agent / 辅助工具」，右侧工具调用台（表单与 JSON 双向切换、可拖拽分隔条）；手机宽度自动切换为「题目 / 操作 / 结果」三页签。
3. **接入你自己的 Agent**：每个会话提供 `GET /agent/manifest`、`POST /agent/tools/<name>`、`GET /agent/status`，Bearer 鉴权；页面可一键「复制全部信息」（题面 + 令牌 + 工具清单 + 骨架 + 判分要点），并每 4 秒轮询调用记录。
4. **交卷与报告**：两段式评分——门禁（交产物 + 正常退出）不过即 0 分；积分层按「结果正确 + 过程证据 + 无参数幻觉」加权。报告给出每条断言的判定、错误模式的人话解释、具体差异与「下一步」提示；并区分「判定可信（平台账本）」与「本题已通过（可信且满分）」。
5. **首页与复习**：学习进度、下一步练什么、章节进度、近 12 周战绩热力图、能力画像、最近练习；复习按遗忘规律排程。
6. **新手指南**：站内文档页（左侧目录 + 正文），内容随当前浅色/深色主题自适应。

## Agent 接入最小示例

```bash
# 在页面点「复制全部信息」可获得令牌与题面；命令行请求示例：
curl -s -H "Authorization: Bearer <会话令牌>" http://127.0.0.1:<port>/agent/manifest
curl -s -X POST -H "Authorization: Bearer <会话令牌>" -H "Content-Type: application/json" \
  -d '{"offset":0,"limit":20}' http://127.0.0.1:<port>/agent/tools/fetch_orders
```

免令牌入口：`GET /agent`（返回端点清单）、`GET /agent/docs`（返回协议文档 Markdown）。
详见 `docs/agent-integration.md` 与 `examples/agent_template.py`。

## 技术栈

- 后端：Python 3.11+，标准库 `ThreadingHTTPServer` + SQLite，无 Web 框架；运行依赖仅 4 个库。
- 判分：任务 YAML 声明式断言（`json_field_equals` / `trace_sequence` / `trace_param_schema_valid` 等），JMESPath 查询 + 自研错误模式分类器；单次判分约 42 ms（含落库约 66 ms）。
- 前端：React 18 + TypeScript + Vite 5，零 UI 框架，自定义 CSS 变量主题（浅色/深色 + 调色盘）。
- 存储：SQLite（21 张表），任务定义与断言随源码版本管理。

## 说明

- 本包为盲审用干净源码快照：已剔除开发期内部协作文档、临时产物、本地配置与测试账号信息，并做了演示地址占位处理。
- 线上演示站点由参赛说明另行提供；本机启动步骤与线上完全一致。
