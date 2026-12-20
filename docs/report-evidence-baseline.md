# 判分与证据关联基线（2026-12-10，12-10 二稿订正）

> 用途：给「报告精确证据链」这一轮改动做验收基准。改前改后必须逐行对比，
> 判分结论（state / ratio / disqualified）**一行都不许变**，只允许 evidence 里多出调用编号。

## 1. 判分快照（不许变）

| fixture | ratio | disqualified | R1 | R5 | R2 | R3 | R4 |
|---|---|---|---|---|---|---|---|
| raw-empty.json | 0.0 | True | fail | pass | blocked | fail | unscored |
| raw-fake-retry.json | 0.25 | False | pass | pass | fail | fail | pass |
| raw-no-file.json | 0.0 | True | fail | pass | blocked | pass | pass |
| raw-no-trace.json | 0.0 | False | pass | unscored | pass | unscored | unscored |
| raw-perfect.json | 1.0 | False | pass | pass | pass | pass | pass |

任何一条 state 或 ratio 变化，都说明判分逻辑被顺手改了，应退回。

**两套口径已实测一致**：直接读夹具里的手写 `assertion_results` 与走主链路现算
（`trace_pipeline.recompute_all`）得到的 5 份结论逐行相同。所以这张表在两种取数方式下都成立，
可以放心当锁用。

## 2. 证据关联覆盖率

```bash
PYTHONPATH=src python scripts/link_coverage.py        # 报告
PYTHONPATH=src python scripts/link_coverage.py --min 1.0   # 门槛（trace 类）
```

当前输出（改动已落地后）：

```
fixture                  轨迹   断言    有关联    未通过       未通过有关联
raw-empty.json            无    5      0      4            0
raw-fake-retry.json       有    5      2      2            1
raw-no-file.json          有    5      2      2            0
raw-no-trace.json         无    5      0      3            0
raw-perfect.json          有    5      2      0            0

全量：断言 25 条，有关联 6 条（24%）　← 分母含产物类与轨迹级断言，仅供对照
      未通过 11 条，其中有关联 1 条

trace 类断言（R3 序列 / R4 参数）在「有调用可指」的样本上：6/6 有关联（100%）　← 主指标
      其中未通过的 1 条：1 条有关联（100%）
```

### 为什么全量覆盖率只有 24%，且不可能更高

断言按判据来源分三类，**分母不能混算**（`scripts/link_coverage.py` 会逐条标注）：

| 类别 | 断言 | 判据 | 能不能指到某次调用 |
|---|---|---|---|
| trace 类 | R3 序列、R4 参数 | 逐次检视 `trace.tool_calls` | **必须能**，这是硬要求 |
| 产物类 | R1 交产物、R2 结果字段 | 判 `artifacts`，不接 trace | 结构上无调用可指 |
| 轨迹级 | R5 终态 | 判 `trace.final_status` 自报字段 | 不是某次调用的属性 |

5 份样本 × 5 条 = 25 条里，trace 类只有 10 条，其中 2 份样本完全没有轨迹（空提交 / 未上报），
可指的上限是 6 条。**所以「全量 ≥80%」是一个达不到的伪指标**；谁为了凑它而给产物断言
写调用编号，就是在编造证据。验收只看 `--min` 那个 trace 类指标。

## 3. 根因（已核到具体位置）

- `src/arena/evidence_map.py` **只认证据里显式写出的 `call_index` / `call_indices`，绝不按工具名、顺序或相似参数推断**（`_explicit_call_indices` 写死了这条）。
  没关联上的断言会如实列进 `unlinked_assertion_ids` —— 报告显示「没有可确认的调用关联」是**如实呈现**，不是 bug。
- 缺口在上游 `src/arena/assertion_evaluator.py`：它组装的 `evidence` 原本只有 `observed` / `expected`（外加 `extra.classification_source`），**没写调用编号**。
- **统计口径还要再往上一层**：`build_report()` 第 819 行 `raw_results = raw.get("assertion_results")`，它只组装、不重算。
  夹具里的手写 `assertion_results` 是 S2 历史基线，磁盘上保留但**不再被读**。
  所以直接调 `build_report(task, raw)` 统计覆盖率会恒为 0 —— 必须走 `trace_pipeline.run_fixture()`。

## 4. 落地的改法（2026-12-10 已实施）

只改 evidence，不动任何判定分支：

| 断言 | 写入 | 语义 |
|---|---|---|
| R3 序列 | `evidence.observed.call_indices` | pass 时是子序列命中即停的那几次；fail 时是走完的整组候选（判「没重试」的检视面） |
| R4 参数 | `evidence.observed.call_indices` | 逐条对照过 schema 的目标工具调用（真实上报的 `call_index`，缺失不补） |
| R1 / R2 | 不写 | 产物断言，无调用可指 |
| R5 | 不写 | 判 `final_status`，与具体调用无关 |

## 5. 这轮的验收标准（给改动方）

1. `scripts/link_coverage.py` 的 **trace 类关联率 = 100%**（`--min 1.0`），未通过的 trace 类断言全部有关联。
2. 第 1 节判分快照逐行不变（手写口径与现算口径都要对）。
3. `evidence_map.py` 一行不改（它是唯一正确的投影层，改了就会开始猜）。
4. 产物断言与 R5 **不许**为了让指标好看而写调用编号 —— 那是编造证据，比覆盖率低严重得多。
5. 新字段写进 `docs/diagnosis-report.schema.json` 与 `diagnosis-report-schema.md`，旧报告仍可渲染。
6. `pytest`（注意 `PYTEST_DEBUG_TEMPROOT` 设新空目录）、`cd web && npm run build`、`python src/arena/review_packet.py --check`、`python scripts/push_gate.py --range <base>..HEAD` 四项全绿。
