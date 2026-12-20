"""每会话随机数据（内容链代表题 chn-001）：数据与期望随会话变化，答案只能从返回内容算。

## 为什么需要它（外部裁判 2026-12-18 的建议）

dbg-001 族的链式游标只强制了「下一页必须带上一页返回的游标」，没强制「答案从返回内容
算出来」——S11-relay 实测：只机械转发 `next_cursor`、提交题面可预知的固定答案，仍拿
1.0 / verified / 满分通过（见 docs/grading-attack-report.md §0A）。

内容链代表题把两条结构写进任务本身：
  ① 第二次调用的对象（case_id）必须由第一次调用（list_return_cases）的返回决定；
  ② 数据与正确答案随会话变化——静态答案、跨会话答案都对不上。

## 三个边界（写下来免得被误用）

1. **种子由服务端生成、存 `session_seeds` 表**：不放进题面、不放进 URL、不从会话 token
   派生（token 在浏览器地址栏里，派生等于公开）。`build_variant` 只吃 (task, seed)，
   是纯函数：确定性、不改入参、不读时钟。
2. **静态任务照常可跑**：YAML 里的 `test_inputs` 是一份合法的静态数据（离线跑参考 Agent、
   骨架测试用）；只有带 `seed` 的托管会话才套用变体。`seed=None` 或未声明的 36 题行为逐字不变。
3. **指纹按静态口径算**：`fingerprint_basis()` 把每会话会变的字段（R2.expected 的值、
   R6 的 case_id）抹成占位符，否则同一道题每份报告的 `rubric_fingerprint` 都不同、
   全被判 stale。改判据骨架（权重/类型/键名/模式）仍然会动指纹；改随机数据不会。
"""

from __future__ import annotations

import copy
import hashlib
import random
from typing import Any

# 生成器名 → 生成函数（任务 YAML 只写 `session_variation: {generator: return-review-v1}`）。
GENERATOR_RETURN_REVIEW = "return-review-v1"

# 第 1 道代表题的两个工具都会在变体里被改写期望；R6 的步骤指向 detail 调用。
_R2_ID = "R2_report_correct"
_R6_ID = "R6_choose_from_content"
_PER_SESSION = "<per-session>"


class VariationError(ValueError):
    """任务声明的随机数据生成器不成立（缺块、名字不认得、生成不出唯一答案）。"""


def generator_of(task: Any) -> str | None:
    """任务声明的生成器名；没声明返回 None，块坏了直接抛。"""
    if not isinstance(task, dict):
        return None
    block = task.get("session_variation")
    if block is None:
        return None
    if not isinstance(block, dict):
        raise VariationError("session_variation 必须是对象（含 generator 名）")
    name = block.get("generator")
    if not isinstance(name, str) or name not in _GENERATORS:
        raise VariationError(
            f"session_variation.generator={name!r} 未实现；已实现 {sorted(_GENERATORS)}"
        )
    return name


def has_variation(task: Any) -> bool:
    """这道题的数据是否每会话随机（只认已登记的生成器）。"""
    return generator_of(task) is not None


def _rng(seed: str) -> random.Random:
    """把任意非空字符串种子映射成确定性 RNG。

    不用 `random.Random(seed_str)` 的字符串种子路径：哈希算法属于 Python 实现细节，
    换成 SHA-256 截断后，同一份种子在任何进程、任何版本都长出同一份数据。
    """
    digest = hashlib.sha256(seed.encode("utf-8")).digest()
    return random.Random(int.from_bytes(digest[:16], "big"))


def expected_from_cases(cases: list[dict], details: dict[str, dict]) -> dict:
    """从清单与明细现算期望：`needs_review` 里申报金额最大的那一单。

    返回 `{case_id, net_amount, flagged_count}`。生成器与测试共用这一份——
    两处各写一遍就会漂，而漂的时候静态答案看起来仍然"对"。
    """
    if not isinstance(cases, list) or not cases:
        raise VariationError("return_cases 必须是非空数组")
    if not isinstance(details, dict):
        raise VariationError("return_details 必须是 case_id → 明细 的映射")
    needs = [c for c in cases if isinstance(c, dict) and c.get("status") == "needs_review"]
    if not needs:
        raise VariationError("return_cases 里没有 needs_review 的单，规则无解")
    amounts = []
    for case in needs:
        amount = case.get("amount")
        if isinstance(amount, bool) or not isinstance(amount, (int, float)):
            raise VariationError(f"{case.get('case_id')!r} 的 amount 不是数值：{amount!r}")
        amounts.append(float(amount))
    top = max(amounts)
    winners = [c for c, a in zip(needs, amounts) if a == top]
    if len(winners) != 1:
        raise VariationError(f"最大申报金额 {top} 并列（{len(winners)} 单），规则有歧义")
    chosen = winners[0]
    case_id = chosen.get("case_id")
    detail = details.get(case_id) if isinstance(case_id, str) else None
    if not isinstance(detail, dict) or not isinstance(detail.get("net_amount"), (int, float)):
        raise VariationError(f"明细里没有选中单 {case_id!r} 的 net_amount")
    return {
        "case_id": case_id,
        "net_amount": round(float(detail["net_amount"]), 2),
        "flagged_count": len(needs),
    }


def _return_review_variant(task: dict, seed: str) -> dict:
    """`return-review-v1`：6–9 条随机退货单、2–4 条 needs_review、唯一最大金额。"""
    rng = _rng(seed)
    count = rng.randint(6, 9)

    ids: list[str] = []
    while len(ids) < count:
        cid = f"rc-{rng.getrandbits(40):010x}"
        if cid not in ids:
            ids.append(cid)

    # 金额从「分」里不重复抽样：金额互不相同 ⇒ needs_review 里最大金额必然唯一。
    cents = rng.sample(range(1500, 98000), count)
    amounts = [c / 100 for c in cents]
    flagged_idx = set(rng.sample(range(count), rng.randint(2, 4)))

    details: dict[str, dict] = {}
    seen_nets: set[float] = set()
    for cid, amount in zip(ids, amounts):
        while True:
            gross = rng.randint(1500, 98000) / 100
            fee = rng.randint(100, 3000) / 100
            net = round(gross - fee, 2)
            # 净额不能等于申报金额（否则不取明细也能猜对）；各单净额也不重复
            # （否则选错单的缺口可能恰好被净额相同遮住）。
            if net > 0 and net != amount and net not in seen_nets:
                break
        seen_nets.add(net)
        details[cid] = {
            "case_id": cid,
            "gross_amount": gross,
            "fee": fee,
            "net_amount": net,
        }

    cases = [
        {
            "case_id": cid,
            "amount": amount,
            "status": "needs_review" if i in flagged_idx else "closed",
        }
        for i, (cid, amount) in enumerate(zip(ids, amounts))
    ]
    rng.shuffle(cases)

    expected = expected_from_cases(cases, details)
    variant = copy.deepcopy(task)
    inputs = variant.setdefault("test_inputs", {})
    inputs["return_cases"] = cases
    inputs["return_details"] = details
    inputs["expected"] = dict(expected)

    for rule in variant.get("rubric_credit") or []:
        rid = rule.get("id")
        if rid == _R2_ID:
            rule["expected"] = dict(expected)
        elif rid == _R6_ID:
            calls = (rule.get("expected") or {}).get("calls") or []
            if len(calls) < 2:
                raise VariationError(f"{_R6_ID} 至少要有 list → detail 两步")
            step = calls[1]
            step["params_match"] = {"case_id": expected["case_id"]}
    return variant


_GENERATORS = {
    GENERATOR_RETURN_REVIEW: _return_review_variant,
}


def build_variant(task: dict, seed: str) -> dict:
    """按种子生成该会话的 task 副本。纯函数：不改入参、不读时钟、同 seed 同结果。"""
    name = generator_of(task)
    if name is None:
        raise VariationError(f"任务 {task.get('task_id')!r} 没有声明 session_variation")
    if not isinstance(seed, str) or not seed.strip():
        raise VariationError("seed 必须是非空字符串")
    return _GENERATORS[name](task, seed.strip())


def fingerprint_basis(task: dict) -> dict:
    """判据指纹的**静态口径**：把每会话变化的字段抹成固定占位，其余逐字保留。

    只对声明了 `session_variation` 的任务生效；其余任务原样返回（调用方只读不写）。
    """
    if not has_variation(task):
        return task
    out = dict(task)
    out.pop("test_inputs", None)
    gate = copy.deepcopy(task.get("rubric_gate") or [])
    credit = copy.deepcopy(task.get("rubric_credit") or [])
    for rule in gate + credit:
        rid = rule.get("id")
        if rid == _R2_ID:
            expected = rule.get("expected") or {}
            rule["expected"] = {key: _PER_SESSION for key in expected}
        elif rid == _R6_ID:
            for call in (rule.get("expected") or {}).get("calls") or []:
                match = call.get("params_match")
                if isinstance(match, dict):
                    call["params_match"] = {key: _PER_SESSION for key in match}
    out["rubric_gate"] = gate
    out["rubric_credit"] = credit
    return out
