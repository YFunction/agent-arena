"""B-75：均值顶的可见性与平局裁决。

外评 2026-12-03 的 Q3 给了三件修复，这一组测试锁住其中两件（不需要改分数）：
**摘要第一句说破"这条截止是顶的"**、**同平手格内先看证据覆盖度**。

为什么值得单独一组：`deadline` 的权重是 8/15（最大），而它的缺失成因是**用户没填**
（行为），不是**观测未到**（数据延迟）。对"没填"做均值顶，等于告诉学生"不填也能排到
合理位置"——但直接把没填的踢到最后又是用未知去罚人。取舍是：分数照旧中性，
**话必须说清**，平手时才用覆盖度决胜。

三条边界都要有测试，否则修着修着就会变成另一种偏差：
  ① 有截止 + 没截止同批 ⇒ 顶的那条首句说破、名次让给证据齐的；
  ② 整批都没有截止 ⇒ 因子弃权，**不许**说"这条是顶的"（根本没顶）；
  ③ 全都有截止 ⇒ 一个字都不加（别把正常情况也说成缺口）。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import schedule_advisor as adv  # noqa: E402

USER = "u-vis"
AT = "2026-12-03T00:00:00+00:00"


def _item(rid: str, skill: str, due: str = AT) -> dict:
    return {"review_id": rid, "user_id": USER, "skill_id": skill, "kind": "replay",
            "due": due, "status": "pending", "task_id": None}


def _advise(items, deadlines) -> adv.Advice:
    """其他三个因子完全相同的两（三）条，只让截止不同。

    P=0.6 ⇒ 缺口 0.4；R=0.7 ⇒ 遗忘 0.3；错误计数都是 1（peak=1）⇒ 热度 1.0。
    这样两行的分数只可能因为截止不同而不同；若分数仍相同，那就是"均值顶"造成的。
    """
    return adv.advise(
        items, user_id=USER, at=AT,
        p_by_skill={it["skill_id"]: 0.6 for it in items},
        r_by_skill={it["skill_id"]: 0.7 for it in items},
        error_counts={it["skill_id"]: 1 for it in items},
        deadlines=deadlines, cap=len(items),
    )


def test_the_imputed_line_says_it_in_the_first_sentence_and_loses_the_tie():
    """有截止的那条分数更高？不，两条分数一样——但名次不该由 review_id 掷骰子决定。

    取名刻意让"没填的那条"在 review_id 序上靠前（`rv-a` < `rv-b`）：
    若不按 confidence 决胜，它会排第一，而它是"靠同批平均顶"的那条。
    """
    items = [_item("rv-a", "sk-missing"), _item("rv-b", "sk-has")]
    advice = _advise(items, {"sk-has": "2026-12-03T12:00:00+00:00"})

    by_id = {j.review_id: j for j in advice.judged}
    missing, has = by_id["rv-a"], by_id["rv-b"]
    assert missing.score == has.score, "分数必须一样——本测试要看的正是平手时的裁决"
    assert missing.confidence < has.confidence
    assert advice.order[0] == "rv-b", "同格内证据齐的应当排前"

    assert missing.summary.startswith("这条的截止是按同批平均顶的（本批 2 条里 1 条没填截止）")
    assert not has.summary.startswith("这条的截止是按同批平均顶的")


def test_no_deadline_at_all_abstains_and_says_nothing_about_imputing():
    """整批没有截止 ⇒ 因子弃权。这时**没有**"顶"这回事，不许凭空说一句。"""
    advice = _advise([_item("rv-a", "sk-a"), _item("rv-b", "sk-b")], {})
    assert "deadline" in advice.abstained
    assert all("按同批平均顶" not in j.summary for j in advice.judged)


def test_when_everyone_has_a_deadline_there_is_no_gap_to_report():
    """都有数据 ⇒ 一个字都不加，别把正常情况也说成缺口。"""
    advice = _advise(
        [_item("rv-a", "sk-a"), _item("rv-b", "sk-b")],
        {"sk-a": "2026-12-03T12:00:00+00:00", "sk-b": "2026-12-03T18:00:00+00:00"},
    )
    assert "deadline" not in advice.abstained
    assert all("按同批平均顶" not in j.summary for j in advice.judged)
    assert all("没填截止" not in j.summary for j in advice.judged)
    assert advice.judged[0].confidence == advice.judged[1].confidence == 1.0


def test_missing_deadline_still_is_not_pushed_to_the_back():
    """反过来也要防：没填的项**不许**被踢到最后——那是用"未知"惩罚人。

    两条分数一样、名次相邻；只要求"不是最后"这件事在三条里成立，
    别把测试写成"必须第二"（那是把当前实现当判据）。
    """
    items = [_item("rv-a", "sk-missing"), _item("rv-b", "sk-has"),
             _item("rv-c", "sk-has-too")]
    advice = _advise(items, {"sk-has": "2026-12-03T12:00:00+00:00",
                             "sk-has-too": "2026-12-20T00:00:00+00:00"})
    assert len(advice.order) == 3
    assert "rv-a" in advice.order[:2], "没填截止的项不该沉到最后一个"
