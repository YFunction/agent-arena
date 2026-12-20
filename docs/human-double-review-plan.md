# 人工双标复核方案（与工具用法）

> 2026-12-17。起因：外部裁判两轮结论里都留了同一条——「需要两名评审独立标注真实调用记录，
> 出机器结论要人」，并且第二轮把顺序说死：**先把「分数 = 产物对错」与「判定可信度」
> 两层补齐，再开展人工双标复核**，否则已知满分反例（S2 碰巧调对、S3 先写后调、S4 伪造重试）
> 会先污染人工标注。
>
> 当前状态：两层已落地（`verification`，`SCORING_VERSION=2026-12-16.2`，提交 `4917333`）；
> 链式游标 + 豁免白名单已在 `dbg-001` 族 22 题落地（提交 `303962e`，在线静态序列实测
> 0.25 且 R2/R3 完整失败链；`mem`/`ask` 尚未接入）。
> 所以本方案分**试跑**（现在就能用夹具跑通工具）与**正式包**（游标落地后从真实提交里抽）。

## 1. 这一步要回答什么

1. **两人按同一口径看同一批记录，结论是否一致**（一致率够不够说明口径可执行）；
2. **机器判定与人是否一致**（不一致即「机器判错」或「口径写得不清楚」，两类都要留下来修）；
3. 不给「判分准确率」这种没有分母的总数——样本 12–20 份只校准口径，不撑统计推广。

## 2. 三个标注字段（与机器逐项对得上）

| 字段 | 选项 | 含义 | 机器对照 |
|---|---|---|---|
| `product_correct` | `yes` / `no` / `unsure` | 产物内容是否符合题面期望（含容差） | `R2_*` 断言全过 = `yes`，任一不过 = `no` |
| `verification` | `verified` / `reference` / `insufficient` / `unsure` | 这份调用记录能不能撑起「已核验」判定 | `report.verification.level` |
| `counts_as_pass` | `yes` / `no` / `unsure` | 假如产物全对，这份记录是否应算通过并计入掌握度 | `score.ratio >= 1.0` 且 `counts_as_pass != false` |

- `verification` 的口径与报告页/`docs/diagnosis-report-schema.md` §3.4 完全一致：
  **`verified`** = 平台账本逐条记账且无矛盾；**`reference`** = 自报/未标注，或存在时序矛盾
  （产物写入早于取数）、轨迹与题面声明的故障对不上；**`insufficient`** = 作废 / 缺过程 /
  一次成功取数都没有；`unsure` = 材料不够，判不了。
- 盲标材料**不带**机器判的分数、断言状态、错误模式、`verification` 原文；它只带题面、
  期望答案、工具、故障声明、调用序列、产物、记录来源。材料在 `materials/`，
  机器结论在 `machine/manifest.json`，**评审批完之前不打开 `machine/`**。
- 不把 `issue` 词表塞进 kappa：类别一多一致率就变成算术游戏。自由补充只写 `note`。

## 3. 抽样

- **数量**：12–20 份（默认建议 15）。两人各看全部样本，不拆分。
- **分层**：按 `(verification, 分数段)` 轮转抽样——`verified / reference / insufficient / legacy`
  × `full(1.0) / partial(0,1) / zero(0)`，保证「已核验满分」「参考结果满分」「无据零分」
  都有代表；脚本 `--limit N` 默认按层轮转后再用 `--seed` 打乱匿名顺序。
- **匿名**：编号 `HR-01…`；`materials/` 里不出现 `submission_id` / `user_id` / `agent_id` /
  夹具名；映射只在 `machine/manifest.json`，且 seed 可复现同一顺序。
- **两个包的界线**：
  - **试跑包**：`--fixtures`（5 份夹具）——只证明工具链与标注表格式能跑通，**不能**拿来
    对外说「真实记录复核过了」；
  - **正式包**：`--db <arena.db>` 从真实提交里抽（只读打开，不迁移不写库）。抽之前确认
    游标链 + 豁免白名单已落地并发布；已知攻击样本（S1–S8、诚实对照）不混进正式包，
    需要的话单独作为「已知校准样本」标注说明。
- **排除什么**：作废/缺过程的提交照常可抽（它们是 `insufficient` 的代表），但若某一层
  在库里根本没有记录，报告里要写明「本层未覆盖」，不硬凑。

## 4. 双标流程

1. 组织者导出包：`python scripts/human_review_kit.py export --db <db> --limit 15 --out review-pack/`
   （现在可先 `--fixtures` 跑试跑包）。
2. 把 `review-pack/说明.md` 与 `materials/` 给 A、B 两位评审；**不要给 `machine/`**。
   A、B 各自独立填 `labels_A.json` / `labels_B.json`（字段选项固定，`note` 一句话理由）。
3. 两人交表后跑：
   ```
   python scripts/human_review_kit.py score --pack review-pack \
       --a review-pack/labels_A.json --b review-pack/labels_B.json
   ```
   得到：逐字段 raw agreement 与 Cohen's kappa、A/B 分歧清单、A/B 与机器对比及不一致清单。
4. **先看分歧，再定下一版**：
   - A/B 分歧 → 先判断是口径写得不清楚，还是样本材料缺输入；改说明/材料，不改评审；
   - 人 vs 机器分歧 → 逐条归类「机器错」「口径不清」「材料缺」；
     **不得通过改评审的数字来凑一致率**。
5. 分歧样本由第三人（或产品负责人）仲裁并写结论进 `docs/`；仲裁后才谈是否修判分或改任务。

## 5. 阈值与解读

- 和 B-04c 同一条原则：**先有数再定线**。12–20 份的 kappa 置信区间很宽，不设「必须 ≥ 0.8」
  这类硬门槛；建议 `kappa ≥ 0.6`（substantial）视为「口径基本可执行」，`< 0.6` 先回去改
  说明或抽更清楚的材料再重跑一轮。
- `unsure` 保留为一类参与评审间 kappa：两人都说不清也算一致——集体 unsure 本身就是
  「口径不清」的信号，不能当缺失值抹掉。与机器对照时 `unsure` 不计一致也不计不一致。
- 分母写清：每字段「可比份数 / 缺失」逐行报；有空白标注时 score 会列出缺失数，不偷偷按一致算。

## 6. 现在能做的与不能做的

现在就能做：
- `--fixtures` 导出试跑包、把 `说明.md` 与标注表发给 2 位内部评审演练一次流程，测工具链；
- 用试跑包校准三个字段的表述是否让人一眼能判（尤其 `verification` 的三档）。

正式包前必须确认：
- 游标链 + 豁免白名单已落地：`dbg-001` 族 22 题已完成（`303962e`）；`mem`/`ask` 两族尚未
  接入，正式包若只抽 `dbg` 族要在报告里写明「本次只覆盖 dbg 族」，不宣称全库已复核；
- 已知攻击样本（S1–S10、诚实对照）不混进正式包，否则会被记成机器错——按裁判的话，
  就是「人工复核被已知满分反例污染」；
- 真实库里有至少 12 条有效提交（现在库里多为演示/夹具数据）。

## 7. 工具与文件

- 工具：`scripts/human_review_kit.py`（`export` / `score`，标准库实现，不写库、不调模型）。
- 测试：`tests/test_human_review_kit.py`（盲标不泄露机器结论、匿名与 seed 可复现、
  分层轮转、只读导出、kappa 算例、缺失/unsure 处理、CLI 端到端）。
- 产物：`review-pack/{说明.md, materials/, labels_A.json, labels_B.json, machine/manifest.json}`；
  score 直接打印 Markdown 表，`--json` 可喂给别的脚本。

## 8. 与既有材料的接口

- 判分两层口径：`docs/diagnosis-report-schema.md` §3.4 / `docs/grading-attack-report.md` §7；
- 攻击探针 11 条样本：`scripts/grading_attack_probe.py`（正式抽样的排除清单来源）；
- 本方案不改任何判分/任务/探针文件；复核包落盘为 `scripts/human_review_kit.py` +
  本文件 + `tests/test_human_review_kit.py`。`docs/grading-attack-report.md`「还剩什么」里
  「人工复核包」那行可在合并后改成指向本文件（未改它以避免与游标分支冲突）。
