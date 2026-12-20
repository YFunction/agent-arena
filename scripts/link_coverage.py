"""量「断言 → 具体调用」的关联覆盖率（报告证据链的可信度指标）。

为什么要有：报告里说「这次失败是因为第 2 步调错了」，前提是这条断言真的能指到
那一次调用。指不到就只能写「没有可确认的调用关联」——诚实，但对学生和评委都没用。

口径（2026-12-10 订正）：
- 走**主链路** `trace_pipeline.run_fixture()`：读夹具 → 五条断言由执行器现算
  （`recompute_all`）→ `build_report` → schema 校验。夹具里手写的 `assertion_results`
  是 S2 历史基线，磁盘上保留但**不再被读**，用它统计会把覆盖率恒算成 0。
- 样本 = fixtures/raw-*.json（标准提交形状：空提交 / 假重试 / 缺文件 / 缺轨迹 / 满分）。
- 「有关联」= 该断言的 call_indices 非空（evidence_map 只认证据里显式写出的编号，不猜）。
- 另单列「未通过的断言里有多少能关联」——这才是学生要看的"为什么错"。
- 产物断言（R1 交产物 / R2 结果字段）不判 trace，天然无调用可指认；它们拉低的是
  总覆盖率，不是缺陷。判断达标请用 `--min` 配合本文件的分类输出一起看。

用法：
    PYTHONPATH=src python scripts/link_coverage.py
    PYTHONPATH=src python scripts/link_coverage.py --min 0.6   # 覆盖率低于门槛则退出 1
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import diagnosis_report as dr  # noqa: E402
from arena import evidence_map, trace_pipeline  # noqa: E402

TASK = ROOT / "tasks" / "dbg-001-order-report.yaml"
FIXTURES = sorted((ROOT / "fixtures").glob("raw-*.json"))

# 断言的判据来源决定它「能不能」指到某次调用，这决定了分母，不能混算：
#   trace 类（R3 序列 / R4 参数）逐次检视调用 ⇒ 有关联是硬要求；
#   产物类（R1 交产物 / R2 结果字段）判 artifacts，从不接 trace ⇒ 结构上无调用可指；
#   轨迹级（R5 终态）判 trace.final_status 这个自报字段 ⇒ 不是某次调用的属性。
TRACE_LEVEL_IDS = ("R3_retry_evidence", "R4_no_param_hallucination")


def _kind(assertion_id: str) -> str:
    if assertion_id in TRACE_LEVEL_IDS:
        return "trace"
    if assertion_id == "R5_clean_exit":
        return "final_status"
    return "artifact"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--min", type=float, default=None,
                    help="trace 类断言（R3/R4）在 trace 可用样本上的最低关联率；低于则退出 1")
    args = ap.parse_args(argv)

    task = dr.load_task(TASK)
    rows = []
    by_id: dict[str, list[int]] = {}
    # trace 类分母只算「报告里真的有调用可指」的样本：没有轨迹的提交谈不上关联。
    traceable = [0, 0]          # [可判条数, 有关联条数]
    issue_traceable = [0, 0]    # 同上，限未通过

    for path in FIXTURES:
        report = trace_pipeline.run_fixture(path, task=task)
        m = evidence_map.from_report(report)
        usable = bool(m["trace_available"]) and bool(m["calls"])

        for a in m["assertions"]:
            hit = 1 if a["call_indices"] else 0
            by_id.setdefault(a["id"], [0, 0])
            by_id[a["id"]][0] += 1
            by_id[a["id"]][1] += hit
            if _kind(a["id"]) == "trace" and usable:
                traceable[0] += 1
                traceable[1] += hit
                if a["state"] != "pass":
                    issue_traceable[0] += 1
                    issue_traceable[1] += hit

        issues = [a for a in m["assertions"] if a["state"] != "pass"]
        rows.append((
            path.name,
            "有" if usable else "无",
            len(m["assertions"]),
            sum(1 for a in m["assertions"] if a["call_indices"]),
            len(issues),
            sum(1 for a in issues if a["call_indices"]),
        ))

    print(f"{'fixture':22} {'轨迹':>4} {'断言':>4} {'有关联':>6} {'未通过':>6} {'未通过有关联':>12}")
    for name, usable, total, linked, issues, issue_linked in rows:
        print(f"{name:22} {usable:>4} {total:>4} {linked:>6} {issues:>6} {issue_linked:>12}")

    total = sum(r[2] for r in rows)
    linked = sum(r[3] for r in rows)
    issues = sum(r[4] for r in rows)
    issue_linked = sum(r[5] for r in rows)

    print()
    print(f"全量：断言 {total} 条，有关联 {linked} 条（{linked / total if total else 0:.0%}）"
          "　← 分母含产物类与轨迹级断言，结构上不可能指到调用，仅供对照")
    print(f"      未通过 {issues} 条，其中有关联 {issue_linked} 条")
    print()
    rate = traceable[1] / traceable[0] if traceable[0] else 0.0
    print(f"trace 类断言（R3 序列 / R4 参数）在「有调用可指」的样本上："
          f"{traceable[1]}/{traceable[0]} 有关联（{rate:.0%}）　← 主指标")
    if issue_traceable[0]:
        irate = issue_traceable[1] / issue_traceable[0]
        print(f"      其中未通过的 {issue_traceable[0]} 条：{issue_traceable[1]} 条有关联（{irate:.0%}）")
    print()
    print("按断言：出现次数 / 有关联次数（判据来源）")
    for aid, (n, hit) in sorted(by_id.items()):
        print(f"  {aid:26} {n:>3} / {hit:<3}  [{_kind(aid)}]")

    if args.min is not None and rate < args.min:
        print(f"\nFAIL：trace 类关联率 {rate:.0%} < 门槛 {args.min:.0%}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
