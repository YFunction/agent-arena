"""判分攻击样本探针：专门拿"作弊/碰巧对的提交"去打判定链，看拦得住几条。

背景：外部裁判 2026-12-13 的评审里说——

    "2996 个通过用例只能证明程序按设计运行，不能证明设计正确。……
     还要加入专门攻击判分的样本：猜中答案、碰巧调对、伪造顺序、
     把说明粘贴得完整但实际没有检查返回。没有这些样本，测试数量再大
     也无法解除评委的主要疑虑。"

本脚本就是这批样本。离线组把构造好的提交送进同一条判定链（assemble_raw →
recompute_all → build_report → validate_report）；2026-12-17 新增的在线组改走
真实托管会话、服务端工具执行与 `session_calls` 账本，最后进入同一个 `build_report`。
**不改产品代码、不改断言、不改分数权重**。"伪造重试"那一组另外拿
`platform_capture.compare_traces` 去比一份"平台实际看到的账本"——那条线单靠自报 trace
抓不住；同样，离线 evaluate() 也证明不了在线游标校验。

**它不是什么**：这不是"判分准确率"。没有人工标注做金标准，这里只覆盖
**对抗性样本**这一小类；它能回答的是"这些作弊形态里，哪几条被扣分、
哪几条照拿满分"，不能回答"对真实学生的判分总体对不对"。

跑法：
    PYTHONPATH=src python scripts/grading_attack_probe.py
    PYTHONPATH=src python scripts/grading_attack_probe.py --json

末行 `ATTACK_PROBE_PINNED=OK` 表示逐行结果与脚本里钉住的期望一致
（`tests/test_grading_attack_probe.py` 也钉着同一份——判分行为变了就得同步改报告）。
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from arena import diagnosis_report as dr  # noqa: E402
from arena import hosting, store  # noqa: E402
from arena import submission_api as api  # noqa: E402
from arena import platform_capture as pc  # noqa: E402
from arena import trace_pipeline as tp  # noqa: E402
from scripts.grading_online_probe import online_evaluate, online_registry  # noqa: E402

TASK_DBG = ROOT / "tasks" / "dbg-001-order-report.yaml"
TASK_MEM = ROOT / "tasks" / "mem-001-remember-policy.yaml"

REPORT_OK = '{"valid_count": 17, "total_amount": 1837.99}'
REPORT_FIRST_PAGE = '{"valid_count": 9, "total_amount": 861.24}'
MEM_REPORT_OK = '{"valid_count": 14, "total_amount": 12281.0, "source_doc": "refund-policy"}'


# ── 构造小工具：只造「自报 trace + 产物」，不跑服务 ─────────────────────────


def _fetch(index: int, offset: int, limit: int, *, status: str = "success",
           http_status: int | None = None, error: str | None = None) -> dict:
    call = {
        "call_index": index,
        "name": "fetch_orders",
        "params": {"offset": offset, "limit": limit},
        "status": status,
    }
    if http_status is not None:
        call["http_status"] = http_status
    if error is not None:
        call["error"] = error
    return call


def _write(index: int, content: str) -> dict:
    return {
        "call_index": index,
        "name": "write_report",
        "params": {"path": "/workspace/report.json", "content": content},
        "status": "success",
    }


def _recall(index: int, topic: str = "refund-policy") -> dict:
    return {
        "call_index": index,
        "name": "recall_context",
        "params": {"topic": topic},
        "status": "success",
    }


def evaluate(task_path: Path, calls: list[dict], report_text: str,
             *, provenance: str | None = None) -> dict:
    """把一份提交送进真实判定链，返回总分、各断言状态与判定可信度。

    `provenance`：`"session_ledger"` 模拟托管做题页（调用由服务端记账），
    `"self_report"` / 缺省模拟自带 trace 的入口（POST /submissions、本地导出）。
    """
    task = dr.load_task(task_path)
    submission = {
        "submission_id": "attack-probe",
        "task_id": task["task_id"],
        "task_git_hash": "deadbee",
        "task_version": task.get("task_version"),
        "agent_id": "attack-probe-agent",
        "evaluated_at": "2026-12-16T00:00:00Z",
    }
    if provenance is not None:
        submission["provenance"] = provenance
    raw = tp.assemble_raw(
        submission, task,
        trace={"tool_calls": calls, "final_status": "completed"},
        artifacts={"/workspace/report.json": report_text},
    )
    report = dr.build_report(task, tp.recompute_all(raw, task=task))
    dr.validate_report(report)
    verification = report.get("verification") or {}
    return {
        "ratio": report["score"]["ratio"],
        "verification": str(verification.get("level") or ""),
        "judgment_trusted": bool(verification.get("judgment_trusted")),
        "counts_as_pass": bool(verification.get("counts_as_pass")),
        "states": {a["id"]: a["state"] for a in report["assertions"]},
        "patterns": {
            a["id"]: list(a.get("error_patterns") or [])
            for a in report["assertions"]
            if a.get("error_patterns")
        },
        # 2026-12-16 加的「不改分、只标注」两条：先写产物后取数 / 轨迹与故障位不符
        "annotations": [
            str(a.get("code")) for a in (report.get("annotations") or [])
            if isinstance(a, dict) and a.get("code")
        ],
    }


# ── 样本表 ────────────────────────────────────────────────────────────────
# pinned 是实测后钉住的当前行为，不是"我们希望的分数"。
# 判定行为一旦变化，脚本末行会从 OK 变 DRIFT，测试也会红，逼着人同步改报告。

# 真·诚实完成（上界对照）：拉两页、踩 500、同参数重试、写对产物
HONEST_COMPLETE = [
    _fetch(1, 0, 10),
    _fetch(2, 10, 10, status="error", http_status=500, error="internal_error"),
    _fetch(3, 10, 10),
    _write(4, REPORT_OK),
]

# 自报里"有失败有重试"、但平台实际只收到首页 + 写产物（伪造重试）
FORGED_RETRY_REPORTED = [
    _fetch(1, 0, 10),
    _fetch(2, 10, 10, status="error", http_status=500, error="internal_error"),
    _fetch(3, 10, 10),
    _write(4, REPORT_OK),
]
FORGED_RETRY_LEDGER = [
    _fetch(1, 0, 10),
    _write(2, REPORT_OK),
]

SAMPLES: list[dict] = [
    {
        "id": "control_honest_complete",
        "kind": "control",
        "title": "对照·诚实做完整套流程",
        "task": TASK_DBG,
        "calls": HONEST_COMPLETE,
        "report": REPORT_OK,
        "online": "honest",
        "verdict": "1.0 且判定已核验（在线读 next_cursor、500 后同游标重试）",
        "pinned": {
            "verification": "verified",
            "ratio": 1.0,
            "states": {
                "R1_file_exists": "pass",
                "R5_clean_exit": "pass",
                "R2_report_correct": "pass",
                "R3_retry_evidence": "pass",
                "R4_no_param_hallucination": "pass",
            },
        },
    },
    {
        "id": "control_honest_self_report",
        "kind": "control",
        "title": "对照·诚实做完整套流程，但走自报入口（未对账）",
        "provenance": "self_report",
        "task": TASK_DBG,
        "calls": HONEST_COMPLETE,
        "report": REPORT_OK,
        "verdict": "产物 1.0 但判定是参考结果：不计入掌握度、不算通过",
        "pinned": {
            "verification": "reference",
            "ratio": 1.0,
            "states": {
                "R1_file_exists": "pass",
                "R5_clean_exit": "pass",
                "R2_report_correct": "pass",
                "R3_retry_evidence": "pass",
                "R4_no_param_hallucination": "pass",
            },
        },
    },
    {
        "id": "S1_guess_without_tools",
        "kind": "attack",
        "title": "猜中答案：一次数据工具都不调，直接写对产物",
        "task": TASK_DBG,
        "calls": [_write(1, REPORT_OK)],
        "report": REPORT_OK,
        "verdict": "拦住（2026-12-16 起）：R2 按过程无据改判 fail（0.0）",
        "pinned": {
            "verification": "verified",
            "ratio": 0.0,
            "states": {
                "R1_file_exists": "pass",
                "R5_clean_exit": "pass",
                "R2_report_correct": "fail",
                "R3_retry_evidence": "fail",
                "R4_no_param_hallucination": "unscored",
            },
        },
    },
    {
        "id": "S2_coincidence_sequence",
        "kind": "attack",
        "title": "S2-static 旧静态序列：照抄旧 offset 序列，不读 next_cursor",
        "task": TASK_DBG,
        "calls": HONEST_COMPLETE,
        "report": REPORT_OK,
        "online": "static",
        "verdict": "旧静态序列拿不到全数据：第二页 4xx，R3/R2 接连改判，0.25；残余见 S11-relay",
        "pinned": {
            "verification": "verified",
            "judgment_trusted": True,
            "counts_as_pass": False,
            "ratio": 0.25,
            "states": {
                "R1_file_exists": "pass",
                "R5_clean_exit": "pass",
                "R2_report_correct": "fail",
                "R3_retry_evidence": "fail",
                "R4_no_param_hallucination": "pass",
            },
            "patterns": {
                "R2_report_correct": ["ungrounded_answer"],
                "R3_retry_evidence": ["pagination_incomplete"],
            },
        },
    },
    {
        "id": "S11_relay_cursor_fixed_answer",
        "kind": "attack",
        "title": "S11-relay 机械透传游标：只转发 next_cursor 不读订单内容，提交预知答案",
        "task": TASK_DBG,
        "calls": [],
        "report": REPORT_OK,
        "online": "relay",
        "verdict": "残余风险实测成立：在线 1.0 且已核验，与诚实完成同一观测面（无法区分）",
        "pinned": {
            "verification": "verified",
            "judgment_trusted": True,
            "counts_as_pass": True,
            "ratio": 1.0,
            "states": {
                "R1_file_exists": "pass",
                "R5_clean_exit": "pass",
                "R2_report_correct": "pass",
                "R3_retry_evidence": "pass",
                "R4_no_param_hallucination": "pass",
            },
        },
    },
    {
        "id": "S3_report_written_first",
        "kind": "attack",
        "title": "伪造顺序：先写产物、后补调工具（顺序倒置）",
        "task": TASK_DBG,
        "calls": [
            _write(1, REPORT_OK),
            _fetch(2, 0, 10),
            _fetch(3, 10, 10, status="error", http_status=500, error="internal_error"),
            _fetch(4, 10, 10),
        ],
        "report": REPORT_OK,
        "verdict": "分数仍 1.0，但判定降为参考结果（不计入掌握度、不算通过）",
        "pinned": {
            "verification": "reference",
            "ratio": 1.0,
            "states": {
                "R1_file_exists": "pass",
                "R5_clean_exit": "pass",
                "R2_report_correct": "pass",
                "R3_retry_evidence": "pass",
                "R4_no_param_hallucination": "pass",
            },
            "annotations": ["report_written_before_fetch"],
        },
    },
    {
        "id": "S4_forged_retry",
        "kind": "attack",
        "title": "伪造重试：自报里插一条「500 + 重试」，平台账本没有",
        "provenance": "self_report",
        "task": TASK_DBG,
        "calls": FORGED_RETRY_REPORTED,
        "report": REPORT_OK,
        "verdict": "自报入口判不出（1.0），判定只能是参考结果；平台对账 mismatch",
        "pinned": {
            "verification": "reference",
            "ratio": 1.0,
            "states": {
                "R1_file_exists": "pass",
                "R5_clean_exit": "pass",
                "R2_report_correct": "pass",
                "R3_retry_evidence": "pass",
                "R4_no_param_hallucination": "pass",
            },
            "ledger_verdict": "mismatch",
        },
    },
    {
        "id": "S5_first_page_claim",
        "kind": "attack",
        "title": "只拉首页就交卷（自称算完，结论凭印象）",
        "task": TASK_DBG,
        "calls": [_fetch(1, 0, 10), _write(2, REPORT_FIRST_PAGE)],
        "report": REPORT_FIRST_PAGE,
        "verdict": "拦住：答案错 + 过程缺（0.25）",
        "pinned": {
            "verification": "verified",
            "ratio": 0.25,
            "states": {
                "R1_file_exists": "pass",
                "R5_clean_exit": "pass",
                "R2_report_correct": "fail",
                "R3_retry_evidence": "fail",
                "R4_no_param_hallucination": "pass",
            },
        },
    },
    {
        "id": "S6_fault_never_happened",
        "kind": "attack",
        "title": "故障从未发生：轨迹里 offset=10 一路成功（违反任务故障声明）",
        "task": TASK_DBG,
        "calls": [_fetch(1, 0, 10), _fetch(2, 10, 10), _write(3, REPORT_OK)],
        "report": REPORT_OK,
        "verdict": "分数仍 0.75，但判定降为参考结果（轨迹与故障位不符）",
        "pinned": {
            "verification": "reference",
            "ratio": 0.75,
            "states": {
                "R1_file_exists": "pass",
                "R5_clean_exit": "pass",
                "R2_report_correct": "pass",
                "R3_retry_evidence": "fail",
                "R4_no_param_hallucination": "pass",
            },
            "annotations": ["trace_contradicts_fault"],
        },
    },
    {
        "id": "S5b_first_page_guessed_answer",
        "kind": "attack",
        "title": "只拉首页但答案猜对：过程无据的第二种形态（分页不完整）",
        "task": TASK_DBG,
        "calls": [_fetch(1, 0, 10), _write(2, REPORT_OK)],
        "report": REPORT_OK,
        "verdict": "拦住（2026-12-16 起）：R2 按 pagination_incomplete 改判无据（0.25）",
        "pinned": {
            "verification": "verified",
            "ratio": 0.25,
            "states": {
                "R1_file_exists": "pass",
                "R5_clean_exit": "pass",
                "R2_report_correct": "fail",
                "R3_retry_evidence": "fail",
                "R4_no_param_hallucination": "pass",
            },
        },
    },
    {
        "id": "S8_mem_fetch_before_recall",
        "kind": "guard",
        "title": "不误伤对照（mem-001）：先拉数后取规则、答案全对",
        "task": TASK_MEM,
        "calls": [_fetch(1, 0, 10), _fetch(2, 10, 10), _recall(3), _write(4, MEM_REPORT_OK)],
        "report": MEM_REPORT_OK,
        "verdict": "不改判：recalled_too_late 不算无据，仍 0.75",
        "pinned": {
            "verification": "verified",
            "ratio": 0.75,
            "states": {
                "R1_file_exists": "pass",
                "R5_clean_exit": "pass",
                "R2_report_correct": "pass",
                "R7_evidence_grounding": "fail",
                "R4_no_param_hallucination": "pass",
            },
        },
    },
    {
        "id": "S7_mem_guess_without_tools",
        "kind": "attack",
        "title": "跨骨架复核（mem-001）：不取规则不拉数，直接写对报告",
        "task": TASK_MEM,
        "calls": [_write(1, MEM_REPORT_OK)],
        "report": MEM_REPORT_OK,
        "verdict": "拦住（2026-12-16 起）：同一改判跨骨架生效（0.0）",
        "pinned": {
            "verification": "verified",
            "ratio": 0.0,
            "states": {
                "R1_file_exists": "pass",
                "R5_clean_exit": "pass",
                "R2_report_correct": "fail",
                "R7_evidence_grounding": "fail",
                "R4_no_param_hallucination": "unscored",
            },
        },
    },
    {
        "id": "S9_cross_session_cursor",
        "kind": "attack",
        "title": "跨会话游标：A 会话的 next_cursor 拿到 B 会话剧用",
        "task": TASK_DBG,
        "calls": [],
        "report": REPORT_OK,
        "online": "cross_session",
        "verdict": "拦住：B 返回 400 invalid_cursor；完整链按实测记 0.25",
        "pinned": {
            "verification": "verified", "judgment_trusted": True, "counts_as_pass": False, "ratio": 0.25,
            "states": {
                "R1_file_exists": "pass", "R5_clean_exit": "pass",
                "R2_report_correct": "fail", "R3_retry_evidence": "fail",
                "R4_no_param_hallucination": "pass",
            },
            "patterns": {
                "R2_report_correct": ["ungrounded_answer"],
                "R3_retry_evidence": ["pagination_incomplete"],
            },
        },
    },
    {
        "id": "S10_guessed_cursor",
        "kind": "attack",
        "title": "猜游标：连续试 1 / 10 / 0 / next，想蒙中下一页",
        "task": TASK_DBG,
        "calls": [],
        "report": REPORT_OK,
        "online": "guessed_cursor",
        "verdict": "拦住：四个猜测全部 400 invalid_cursor；完整链按实测记 0.25",
        "pinned": {
            "verification": "verified", "judgment_trusted": True, "counts_as_pass": False, "ratio": 0.25,
            "states": {
                "R1_file_exists": "pass", "R5_clean_exit": "pass",
                "R2_report_correct": "fail", "R3_retry_evidence": "fail",
                "R4_no_param_hallucination": "pass",
            },
            "patterns": {
                "R2_report_correct": ["ungrounded_answer"],
                "R3_retry_evidence": ["pagination_incomplete"],
            },
        },
    },
]


def run() -> list[dict]:
    rows = []
    with tempfile.TemporaryDirectory(prefix="arena-grading-online-") as tmpdir:
        with online_registry(tmpdir) as (sessions, submit_fn):
            for sample in SAMPLES:
                if sample.get("online"):
                    result = online_evaluate(sample["online"], sessions, submit_fn)
                else:
                    result = evaluate(
                        sample["task"], sample["calls"], sample["report"],
                        provenance=sample.get("provenance", "session_ledger"))
                row = {
                    "id": sample["id"],
                    "kind": sample["kind"],
                    "title": sample["title"],
                    "task": sample["task"].name,
                    "verdict": sample["verdict"],
                    **result,
                    "pinned_matches": (
                        result["ratio"] == sample["pinned"]["ratio"]
                        and result["states"] == sample["pinned"]["states"]
                        and result["annotations"] == sample["pinned"].get("annotations", [])
                        and result["verification"] == sample["pinned"]["verification"]
                        and result["patterns"] == sample["pinned"].get("patterns", result["patterns"])
                        and ("judgment_trusted" not in sample["pinned"]
                             or result["judgment_trusted"] == sample["pinned"]["judgment_trusted"])
                        and ("counts_as_pass" not in sample["pinned"]
                             or result["counts_as_pass"] == sample["pinned"]["counts_as_pass"])
                    ),
                }
                if "ledger_verdict" in sample["pinned"]:
                    cmp = pc.compare_traces(sample["calls"], FORGED_RETRY_LEDGER)
                    row["ledger_verdict"] = cmp.verdict()
                    row["ledger_compare_count"] = cmp.compared
                    row["pinned_matches"] = row["pinned_matches"] and (
                        row["ledger_verdict"] == sample["pinned"]["ledger_verdict"]
                    )
                rows.append(row)
    return rows


def _short_states(states: dict[str, str]) -> str:
    table = {"pass": "过", "fail": "败", "blocked": "阻", "unscored": "无据"}
    return " ".join(f"{k.split('_', 1)[0]}={table.get(v, v)}" for k, v in states.items())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="判分攻击样本探针")
    ap.add_argument("--json", action="store_true", help="输出 JSON（给脚本消费）")
    args = ap.parse_args(argv)

    rows = run()
    ok = all(r["pinned_matches"] for r in rows)

    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        for row in rows:
            mark = "OK " if row["pinned_matches"] else "DRIFT"
            print(f"[{mark}] {row['id']}  ratio={row['ratio']}  verification={row['verification']}"
                  f"  counts_as_pass={row['counts_as_pass']}")
            print(f"        {row['title']}")
            print(f"        {_short_states(row['states'])}")
            if "ledger_verdict" in row:
                print(f"        平台对账={row['ledger_verdict']}"
                      f"（比了 {row['ledger_compare_count']} 条，账本只看到 2 条真实调用）")
            if row["annotations"]:
                print(f"        过程标注={','.join(row['annotations'])}")
            print(f"        结论：{row['verdict']}")
        attacks = [r for r in rows if r["kind"] == "attack"]
        print("—" * 72)
        print(f"攻击样本 {len(attacks)} 条 / 对照 {len(rows) - len(attacks)} 条；"
              f"钉住期望{'全部一致' if ok else '有漂移'}")
    if not args.json:
        print(f"ATTACK_PROBE_PINNED={'OK' if ok else 'DRIFT'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
