# 链式游标交付说明（dbg-001 族 22 题）

> 2026-12-17。范围仅为 dbg-001 母题及 21 个变体；mem/ask/fix 不在本轮。

## 契约与范围

- YAML 中 `cursor` 始终是**可选字符串**，不写进静态 `required`；首页不传，`offset>0` 时服务端条件必填。
- 每次成功翻页返回每会话随机的 `next_cursor`，末页为 `null`。游标绑会话、绑工具、绑目标页；缺失/伪造/跨会话/跨工具分别拒绝为 `cursor_required` / `invalid_cursor`，offset 不符为 `cursor_offset_mismatch`。
- 4xx/500 不消耗游标；500 后同游标、同 offset 重试仍可成功。映射只在会话内存中，`reset()` 清空，不落库。重放仅从旧账本恢复当时已签发的游标，不能让曾被 4xx 拒绝的伪造值变合法。
- 22 题的 `task_version` 均为 `2026-12-17.1`：`dbg-001`～`dbg-008`、`prm-001`～`prm-005`、`ret-001`～`ret-009`。expected、derivation、断言权重/分母与 `SCORING_VERSION=2026-12-16.2` 未改。
- R3 的 fault-not-triggered 豁免只认参数面白名单：`missing_param`、`bad_request`、`invalid_limit`、`offset_out_of_range`。凭据类、目标类、未知错误码不豁免；4xx 拒绝不计为故障触达。

## 在线证据与回归

| 验收项 | 实测 |
|---|---|
| 诚实在线链 | HTTP 200 → 500 → 同游标同参数 200；R1/R5/R2/R3/R4 全过，ratio=1.0，verified |
| S2-static 旧静态序列 | HTTP 200 → 400 `cursor_required` → 400 `cursor_required`；R3=fail/`pagination_incomplete`，R2=fail/`ungrounded_answer`，R4=pass，ratio=0.25 |
| S11-relay 机械透传游标、提交预知答案 | 200 → 500 → 200（与诚实链同序列）；R1–R5 全过，ratio=1.0，verified，满分通过=true（与诚实完成不可区分） |
| 跨会话 / 猜游标 | 跨会话为 400 `invalid_cursor`；`1 / 10 / 0 / next` 全部 400 `invalid_cursor` |
| 探针 | 11 条攻击样本 + 1 条护栏 + 2 条对照，`ATTACK_PROBE_PINNED=OK` |
| 22 题缺陷形态 | 276 passed / 77 skipped / 0 failed；`retry_from_start` 专项 20 passed / 16 skipped / 0 failed |
| 五夹具 | `raw-empty / raw-no-file / raw-fake-retry / raw-no-trace / raw-perfect` = **0 / 0 / 0.25 / 0 / 1.0**；schema 专项通过，夹具文件未改 |
| 全量与静态红线 | 串行 **3156 passed / 85 skipped / 0 failed**（3241）；评审包并行 **3155 passed / 86 skipped / 0 failed**；文案319条一致、样式计数0、模式覆盖716跑/42跳过/0失败 |

`verification` 的真实口径保持不变：S2 的平台账本结果为 `verified / judgment_trusted=true`，但非满分（`counts_as_pass=false`、`full_mark_pass=false`；2026-12-20 拆名前该字段记为 `counts_as_pass=true`，当时的含义只是「判定可信」）；没有为了迎合旧预期暗改通过判定。

## 边界与复现

本轮关闭的是 **dbg-001 族旧静态 offset 序列（S2-static）无法取全数据**。`S11-relay`（只机械转发 `next_cursor`、提交题面可预知的答案）2026-12-18 在线实测仍为 1.0 / `verified` / 满分通过，与诚实完成同一观测面——游标只强制“下一页必须带上一页签发值”，没有强制“答案从返回内容算出”。要关闭它需改任务结构（每会话随机数据 + 动态期望答案）；mem/ask 尚未接入，不能写成“所有 S2 已解决”。

复现：`PYTHONPATH=src python scripts/grading_attack_probe.py`；完整改动与证据另见 `docs/grading-attack-report.md` §0A。
