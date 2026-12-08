# PR 已读记录

**用法**：看 PR 之前先扫这张表。远端 head 与表里记的 sha **相同 → 已读过**，直接看「结论」列，不重读；
**不同 → 只读 `旧sha..新sha` 的增量**，不要从头再读一遍。

机器判：`python scripts/pr_log.py --check`（拉远端 head 与这张表对比，输出 NEW / UPDATED / READ）。

| PR | 作者 | 分支 | 已读到的 head | 读的时间 | 结论 | 处置 |
|---|---|---|---|---|---|---|
| #1 | dkh2007 | docs/ruleset-codeowner-note | `6727b1d` | 2026-12-08 15:00 | 删 code owner 提示，单文件文档改动 | **已合并**（11-19），无需再看 |
| #2 | YFunction | （fork） | `e4101f6` | 2026-12-08 15:00 | 1 个独有提交：`web/` 移动端视觉原型 + 4 张截图 | 被 #4 的对应实现取代，**建议关闭** |
| #3 | YFunction | （fork） | `c5c4e9b` | 2026-12-08 15:00 | 1 个独有提交：`web/` 原型 + 素材 | 同上，**建议关闭** |
| #4 | YFunction | feat/react-workbench-live | `e62d921` | 2026-12-08 22:05 | **27 提交 / 98 文件，+8455 −307；main 独有 5 笔 ⇒ 需真合并（`merge-tree` 干净）**。本轮 +6 提交主题一致——**不拿默认值冒充缺失**：hints/transfer 失败改 `null` 并显式提示；`review` 区分「数据不可用」与「今天没有」；`report_attribution.counts_toward_mastery=false` 时 web 与安卓都明写「不计入掌握度」（`e62d921` 补上安卓：分数色调转中性、「未获得」改「未计入得分」、门槛项说明去掉 gate 内部术语）；安卓解析 `opt*`→`get*` 严格化，缺名显示「无数据」；页面清掉 `taskId` 与 `assets/xxx.json` | **仍未修**：① `submission_api.py:806` 兜底页裸色值，`test_ui_layer` 实测 1 failed / 9 passed；② 安卓新增的「不计入掌握度」分支**在内置样例里走不到**（样例 `counts_toward_mastery=true`），建议加一份全 `unscored` 样例，否则该分支等于没验；③ 合入后重跑评审包。CORS `*` 仍在 `submission_api.py:885`。安卓与 web 均未在本机编译 |
| #5 | YFunction | （fork） | `5efae74` | 2026-12-08 15:30 | **零独有提交**——它的 head 就是 #4 历史里的一个 merge commit | **建议关闭**，内容已被 #4 覆盖 |

## 下次重读的触发条件

只有这三种情况需要重读，其余一律跳过：

1. 远端 head **不等于**表里的 sha（对方又推了新提交）→ 只读增量 `旧sha..新sha`；
2. 表里没有的 **新 PR 号**；
3. 我们这边的基础变了（例如 main 的 schema 版本、路由形状改了），需要复核旧结论是否还成立。

## 为什么要有这张表

已经发生过一次代价：同一批 PR 读了四遍（#4 的 15 个提交、#5 的重复、CORS 那条被搜错范围），
每次都要重新拉分支、重新数文件。**PR 的 head sha 就是版本戳**，和评审包的 `snapshot-sha` 同一个道理：
有戳就不用重算，只算增量。
