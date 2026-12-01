"""错误模式覆盖扫描：19 条词表条目里，哪些**没有真题消费者**。

## 为什么需要它

项目的核心主张是「诊断能分开不同的错法」——同一个 0 分，`no_retry` 与 `retry_wrong_params`
给学习者的下一步动作完全不同。但这句话有两层证据，强度差很远：

  A. **单元测试 / 手写夹具**：证明「执行器能判这条码」——喂一份造好的 trace，它判对了。
  B. **真题跑出来的**：让参考 Agent 在真任务上**真的犯这个错**，看它落到哪个码。

只有 B 能证明「题目能引出这种错」。A 通的条目可能全是死码：码在词表里、业务代码里有 cases，
但没有任何一道题会让学习者犯它——于是诊断报告永远写不出这一条，复习层永远推不动对应的题。

2026-11-29 第一次跑这个扫描时，19 条里只有 10 条有 B 类证据。其中
`ret-004` 的 why 写着「重试必须用同一 limit」，而 R3 的 `params_match` 只锁 offset——
那句话**没有执行者**（形态造出来之后实测：改小 limit 重试，R3 判 pass，这符合设计）。
这类"声称有考点、其实没人判"的缺口，只有把形态跑一遍才看得见。

## 它怎么算"有消费者"

对每道题，跑它所属骨架的**全部缺陷形态** ×（有故障的题再跑 `retries=1`，用来走
`retry_exhausted` 那条路），把诊断报告里的 `error_patterns` 汇总。
**只有**走参考 Agent 真跑的路算数；`assemble_raw` 造的假 trace、手写夹具都不算。

## 用法

    PYTHONPATH=src python scripts/pattern_coverage.py            # 只看报告
    PYTHONPATH=src python scripts/pattern_coverage.py --gate     # 有白名单外的空转就非 0
    PYTHONPATH=src python scripts/pattern_coverage.py --verbose  # 每条打印出处

耗时约 1 分 50 秒（32 题 × 4–5 形态）。
"""

from __future__ import annotations

import argparse
import re
import sys
import threading
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import diagnosis_report as dr  # noqa: E402
from arena import mock_tools as mt  # noqa: E402
from arena import reference_agent as ra  # noqa: E402
from arena import trace_pipeline as tp  # noqa: E402

TASKS = ROOT / "tasks"
VOCAB = ROOT / "docs" / "error-patterns-v0.yaml"

# 已知还没有真题消费者、且**当前可以接受的**条目 → 为什么可以接受 / 打算怎么补。
# 只允许"白名单内的空缺"，新增空缺会让 --gate 非 0：这样它不会悄悄变多。
# 2026-12-01：最后一条 `task_timeout` 由 B-59 方案 E 补上（`dbg-008-tight-deadline`
# + 形态 `slow_repeat`：Agent 侧收尾重拉两次第 1 页，2 秒时限下必然越界）。
# 白名单因此回到空。**机制留着不删**：下一条新码进来时空转必须显式登记理由，
# 这个空 dict 就是"当前一条都不许空转"的那句声明。
KNOWN_GAPS: dict[str, str] = {}


def _vocab_ids() -> list[str]:
    text = VOCAB.read_text(encoding="utf-8")
    return re.findall(r"^\s+- pattern_id: (\S+)", text, re.M)


def _run(task: dict, flaw: str, retries: int | None):
    srv, svc = mt.make_server(task, port=0)
    host, port = srv.server_address[:2]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        svc.reset()
        kw = {} if retries is None else {"retries": retries}
        return ra.ReferenceAgent(task, ra.ToolClient(f"http://{host}:{port}"),
                                 flaw=flaw, **kw).run()
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=5)


# `slow_repeat` 的耗时由**形态自己**决定（`2 × 1.5s` 睡眠 + 正常耗时），与题目无关。
# 于是对「时限远大于它」的题跑这一形态，得到的必然是一份和 `correct` 一模一样的结果——
# 21 道 debug 题 × 2 个预算 × 3 秒纯属白花：2026-12-01 实测把这条闸从 3.5 分钟拉到 9 分 49 秒。
# 跳过判据是**算得出来的**，不是"我觉得没意义"：睡眠总时长 + 1 秒余量仍小于时限 ⇒ 不可能超时。
# 反过来，题目的时限一旦被压到 4 秒以内，它会自动重新进扫描——不需要人记得来改这里。
SLOW_FORM_COST_S = ra.SLOW_REPEAT_FETCHES * ra.SLOW_REPEAT_SLEEP_S
SLOW_FORM_SLACK_S = 1.0


def _slow_form_cannot_time_out(task: dict) -> bool:
    limit = (task.get("execution") or {}).get("invoke_timeout_seconds")
    return isinstance(limit, (int, float)) and limit > SLOW_FORM_COST_S + SLOW_FORM_SLACK_S


def scan() -> dict[str, list[str]]:
    seen: dict[str, list[str]] = defaultdict(list)
    for path in sorted(TASKS.glob("*.yaml")):
        task = dr.load_task(path)
        flaws = ra._TEMPLATE_FLAWS[task["variant_template_id"]]
        for flaw in flaws:
            if flaw == "slow_repeat" and _slow_form_cannot_time_out(task):
                continue
            # 有连续故障的题再用预算 1 跑一遍：`retry_exhausted` 只在这条路上可达
            budgets = {None, 1} if flaw != "no_retry" else {None}
            for budget in budgets:
                run = _run(task, flaw, budget)
                sub = {"submission_id": "scan", "task_id": task["task_id"],
                       "task_git_hash": "deadbee", "task_version": task["task_version"],
                       "agent_id": ra.AGENT_ID,
                       "evaluated_at": "2026-11-29T00:00:00Z"}
                built = tp.recompute_all(
                    tp.assemble_raw(sub, task, trace=run.trace, artifacts=run.artifacts),
                    task=task,
                )
                tag = f"{path.stem}/{flaw}" + (f"/r{budget}" if budget else "")
                for a in dr.build_report(task, built)["assertions"]:
                    for p in (a.get("error_patterns") or []):
                        seen[p].append(tag)
    return seen


def main() -> int:
    ap = argparse.ArgumentParser(description="错误模式 × 真题覆盖扫描")
    ap.add_argument("--gate", action="store_true", help="白名单外还有空转就非 0")
    ap.add_argument("--verbose", action="store_true", help="每条打印一个出处")
    args = ap.parse_args()

    ids = _vocab_ids()
    seen = scan()
    gaps = [p for p in ids if p not in seen]

    print(f"词表 {len(ids)} 条；有真题消费者 {len(ids) - len(gaps)} 条；空转 {len(gaps)} 条\n")
    print("有消费者的（真题能引出来）：")
    for p in ids:
        if p in seen:
            extra = f"   例 {seen[p][0]}" if args.verbose else ""
            print(f"  {p:24s} {len(seen[p]):4d} 次{extra}")

    print("\n没有真题消费者的：")
    for p in gaps:
        mark = "已知" if p in KNOWN_GAPS else "**新增**"
        print(f"  [{mark}] {p:24s} {KNOWN_GAPS.get(p, '没有登记理由——要么补形态，要么写进白名单')}")

    unexpected = [p for p in gaps if p not in KNOWN_GAPS]
    if unexpected:
        print(f"\n白名单外的空转 {len(unexpected)} 条：{unexpected}")
        return 1 if args.gate else 0
    print("\n空转全在白名单内。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
