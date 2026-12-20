"""报告页（B-48）的约束测试：给人看的那一页，不能夹带机器码。

两条硬规则（都在 `docs/android-ui-handoff.md` §4.6 定过，这里在 HTML 上再锁一次）：

1. **不出现断言 id 与引擎词**（`R2_report_correct` / `observed` / `expected`）。
   学习者要看到的是「结论是否与判据一致」，不是"哪条断言挂了"。
2. **自包含**：没有外链、没有 `<script src>`、没有 CSS 框架。
   这一页要靠微信/邮件发出去，对方双击就能看，网络条件不可控。

第三件事是转义：页面里会插入 learner 自己产出的文本（报告摘要、参数值），
一个 `<script>` 就能把整页变成注入点。
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import report_html  # noqa: E402
from arena.trace_pipeline import run_fixture  # noqa: E402


@pytest.fixture(scope="module")
def real_report() -> dict:
    """真报告：走 夹具 → 五条断言现算 → build_report → 过 schema。"""
    # 当作平台账本提交（已核验判定）——页面常态形态；自报/参考结果见 test_verification_layer
    return run_fixture("raw-fake-retry", provenance="session_ledger")


@pytest.fixture(scope="module")
def page(real_report) -> str:
    return report_html.render_html(real_report, task_title="订单数据核对报告")


def test_page_has_no_assertion_ids_or_engine_words(page):
    # 只看正文：CSS 里的 `font-weight:` 不是引擎词，但它会误命中
    body = page.split("</style>", 1)[-1]
    assert not re.search(r"\bR\d+_[a-z_]+", body), "页面上出现了断言 id"
    for word in ("observed", "expected", "pattern_notes", "trace_audit",
                 "error_patterns", "weight_lost", "rubric"):
        assert word not in body, f"页面上出现了引擎词 {word!r}"


def test_page_uses_the_human_sentences_from_the_report(real_report, page):
    """报告里每条人话都得出现在页面上——否则等于把写好的大白话丢掉了。"""
    texts = [
        note["text"]
        for assertion in real_report["assertions"]
        for note in (assertion.get("pattern_notes") or [])
        if note.get("text")
    ]
    assert texts, "这夹具本来就该带人话，没有说明上游退化"
    for text in texts:
        assert report_html.html.escape(text, quote=True) in page, f"漏了这句：{text[:20]}"


def test_page_shows_a_next_step_for_each_problem(real_report, page):
    hints = [
        note["hint"]
        for assertion in real_report["assertions"]
        for note in (assertion.get("pattern_notes") or [])
        if note.get("hint")
    ]
    assert hints, "这夹具本来就该带下一步建议"
    for hint in hints:
        assert report_html.html.escape(hint, quote=True) in page


def test_page_is_self_contained(page):
    assert "<script src" not in page.lower()
    assert "<link" not in page.lower()
    assert "http://" not in page and "https://" not in page, "有外链就不是自包含"
    assert 'name="viewport"' in page, "手机上不加 viewport 会缩成一团"


def test_page_escapes_learner_text():
    """学习者自己的文本进页面，必须转义——一个 <script> 就能毁掉这一页。"""
    report = {
        "score": {"ratio": 0.5, "by_state": {"fail": 1}},
        "assertions": [{
            "id": "R9_injected",
            "state": "fail",
            "title": "<script>alert(1)</script>",
            "pattern_notes": [{"text": "<b>加粗</b>", "hint": '<img src=x onerror="x">'}],
        }],
        "trace_view": [{"call_index": 1, "name": "fetch_orders",
                        "params": {"offset": "<script>x</script>"}, "status": "success"}],
    }
    page = report_html.render_html(report)
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page
    assert "<b>加粗</b>" not in page
    assert "&lt;img" in page


def test_missing_title_falls_back_without_leaking_the_id():
    """缺标题时退回一句普通话，**不能**拿 id 顶上——那正是要藏的东西。"""
    page = report_html.render_html({
        "score": {"ratio": 0.0, "by_state": {"fail": 1}},
        "assertions": [{"id": "R2_report_correct", "state": "fail"}],
    })
    assert "这项检查" in page
    assert "R2_report_correct" not in page


def test_score_and_states_are_readable(page, real_report):
    ratio = real_report["score"]["ratio"]
    assert f"{ratio * 100:.0f}%" in page
    assert "没过" in page and "通过" in page


def test_long_content_is_summarized_not_dumped():
    """`write_report` 的 content 是整份产物；原样铺进表格会把页面撑坏。"""
    page = report_html.render_html({
        "score": {"ratio": 1.0, "by_state": {"pass": 1}},
        "assertions": [],
        "trace_view": [{"call_index": 3, "name": "write_report",
                        "params": {"path": "/workspace/report.json",
                                   "content": "{\"k\": 1}" * 40}, "status": "success"}],
    })
    assert "内容（" in page
    assert "{\"k\": 1}" * 5 not in page


def test_cli_writes_the_file_and_refuses_bad_input(tmp_path, real_report, capsys):
    good = tmp_path / "report.json"
    good.write_text(json.dumps(real_report, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "report.html"
    assert report_html.main(["--report", str(good), "--out", str(out),
                             "--task", "dbg-001-order-report"]) == 0
    assert "订单数据核对报告" in out.read_text(encoding="utf-8"), "给了 --task 就该用题目的中文标题"

    assert report_html.main(["--report", str(tmp_path / "nope.json"),
                             "--out", str(out)]) == 2
    assert "找不到报告" in capsys.readouterr().out

    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert report_html.main(["--report", str(bad), "--out", str(out)]) == 2


def test_all_pass_page_says_what_went_right():
    """全绿也要有内容。

    第一份真实提交就是满分（学弟让 AI 写的脚本），当时页面只有五张"通过"卡片，
    等于什么都没说。这里要求它把**通过的技能**点出来，并给一句下一步。
    """
    from arena.trace_pipeline import run_fixture

    report = run_fixture("raw-perfect", provenance="session_ledger")
    page = report_html.render_html(report, task_title="订单数据核对报告")
    body = page.split("</style>", 1)[-1]
    assert "全过了" in body
    for label in ("多步任务分解", "失败重试策略", "工具参数校验"):
        assert label in body, f"没点出通过的技能：{label}"
    assert "下一步" in body
    assert not re.search(r"\bR\d+_[a-z_]+", body)


def test_failed_report_does_not_claim_everything_passed():
    """只要有一条没过，"全过了"就不能出现——这句话比分数更容易被当真。"""
    from arena.trace_pipeline import run_fixture

    page = report_html.render_html(run_fixture("raw-fake-retry"))
    assert "全过了" not in page.split("</style>", 1)[-1]


def _task():
    from arena.diagnosis_report import load_task

    return load_task(ROOT / "tasks" / "dbg-001-order-report.yaml")


def test_page_carries_training_sheet_and_recall_when_task_is_given():
    """「太简洁了」的修法不是加装饰，是把另外两页的内容也搬进来。

    报告页原来只到「诊断」——学习者看完不知道该做什么。训练单给下一步，
    复述让他把话说出来，这两块的数据本来就有（`training` / `feynman`），只是没渲染。
    """
    from arena.trace_pipeline import run_fixture

    page = report_html.render_html(run_fixture("raw-perfect"), task=_task())
    body = page.split("</style>", 1)[-1]
    assert "接下来练什么" in body
    assert "采购单金额核对报告" in body, "同族下一道没带出来"
    assert "什么算练会" in body
    assert "讲一遍（复述）" in body
    for question in ("这题要你交什么", "你这次卡在哪一步", "下次具体改哪一处"):
        assert question in body, f"复述缺了这一问：{question}"


def test_page_without_task_still_renders_but_omits_those_blocks():
    """没给任务就只出诊断部分——不能因为缺数据就崩，也不能瞎编一张训练单。"""
    from arena.trace_pipeline import run_fixture

    body = report_html.render_html(
        run_fixture("raw-perfect", provenance="session_ledger")
    ).split("</style>", 1)[-1]
    assert "接下来练什么" not in body
    assert "讲一遍（复述）" not in body
    assert "全过了" in body, "诊断部分照旧"


def test_page_never_prints_the_layered_hints():
    """「看提示要不要降权」还没拍板（B-32）。提示一律不进页面，免得先给了再收回去。"""
    from arena.trace_pipeline import run_fixture

    body = report_html.render_html(run_fixture("raw-fake-retry"),
                                   task=_task()).split("</style>", 1)[-1]
    for label in ("题目到底要几步", "把期望和实际念一遍"):
        assert label not in body, f"提示层漏进了页面：{label}"


def test_recall_box_is_a_real_textarea_without_scripts():
    """要有真输入框，系统的语音输入才有地方落字；同时这页仍然不许有脚本。"""
    from arena.trace_pipeline import run_fixture

    body = report_html.render_html(run_fixture("raw-perfect"),
                                   task=_task()).split("</style>", 1)[-1]
    assert "<textarea" in body
    assert "<script" not in body.lower(), "自包含页里加脚本，等于把可审计性卖掉了"


def _timeout_report() -> dict:
    """一份「跑到一半超时」的报告（B-61）。

    R5 的判定**由真执行器现算**，不手写证据：手写的话，哪天分类规则一变，
    这两条测试还会假装自己是绿的。其余四条沿用 `raw-fake-retry` 的原样结果——
    这里要考的是「归不到技能的失败在页面上说什么」，不是 R5 本身怎么判
    （那一块在 `tests/test_final_status.py`）。
    """
    from arena import assertion_evaluator as ae
    from arena import diagnosis_report as dr

    task = _task()
    raw = json.loads((ROOT / "fixtures" / "raw-fake-retry.json").read_text(encoding="utf-8"))
    raw["trace"]["final_status"] = "timeout"
    raw["trace_audit"]["final_status"] = "timeout"
    raw["submission"]["invoke"] = {"duration_ms": 60000, "timeout_seconds": 60,
                                   "platform_retries": 0}
    r5 = ae.evaluate_final_status(
        ae.load_r5_spec(ROOT / "tasks" / "dbg-001-order-report.yaml"),
        raw["trace"], None, task["trace_requirements"]["minimum"],
    )
    assert r5["error_patterns"] == ["task_timeout"], "夹具没真的走到超时这条分支"
    raw["assertion_results"] = [r5 if a["id"] == "R5_clean_exit" else a
                                for a in raw["assertion_results"]]
    return dr.build_report(task, raw)


def test_delivery_failure_page_says_it_costs_no_mastery_and_what_to_do():
    """超时这类失败归不到技能，页面必须把「不计入掌握度」和「下一步」都说明白。

    B-61 之前：报告 JSON 的 `unattributed_patterns` 里有这一条，页面一个字不渲染——
    学习者只看到 0 分和一张「超时」的卡片，既不知道这算不算自己不会，
    也看不出复习层其实不会因此给他推题。

    **那句事实从报告里取，不在这里写死**：2026-12-01 改 `task_timeout` 的词表措辞时，
    这条断言原来钉的是「超时被掐断」四个字，直接红了一次——测试不该跟着文案走。
    """
    report = _timeout_report()
    assert [row["patterns"] for row in report["unattributed_patterns"]] == [["task_timeout"]], \
        "这条本来就该归不到技能，否则测的不是 B-61"
    body = report_html.render_html(report).split("</style>", 1)[-1]
    assert "这几项不算能力问题" in body
    block = body.split("这几项不算能力问题", 1)[1].split("你实际发出去的过程", 1)[0]
    # 这一块自带那条断言的标题与事实句（两者都来自报告），不靠上面滚回去看
    failed = [a for a in report["assertions"] if a["id"] == "R5_clean_exit"]
    assert failed and failed[0]["pattern_notes"], "夹具该带一条人话"
    assert report_html.html.escape(failed[0]["title"], quote=True) in block
    for note in failed[0]["pattern_notes"]:
        assert report_html.html.escape(note["text"], quote=True) in block, "块里漏了那句事实"
    assert "不计入掌握度" in block
    assert "把这一步重做一遍" in block, "只有结论没有动作，等于把话说了半句"
    # 反面：不能反过来写成「已经给他记了一笔」，那是假证据
    assert "已计入掌握度" not in body
    assert not re.search(r"\bR\d+_[a-z_]+", body), "补这一块不许把断言 id 带回来"


def test_page_stays_silent_about_mastery_when_every_failure_has_a_skill(page, real_report):
    """归得到技能的失败不进这一块——每份报告都解释一遍掌握度，噪音大过信息。"""
    assert real_report["unattributed_patterns"] == []
    body = page.split("</style>", 1)[-1]
    assert "这几项不算能力问题" not in body
    assert "不计入掌握度" not in body


def test_a_broken_training_sheet_says_so_instead_of_vanishing(monkeypatch):
    """整块静默消失最坏：用户以为产品本来就没有训练单，我这边也收不到信号。"""
    from arena import training
    from arena.trace_pipeline import run_fixture

    def boom(*args, **kwargs):
        raise RuntimeError("catalog 读不动")

    monkeypatch.setattr(training, "drill_brief", boom)
    body = report_html.render_html(run_fixture("raw-perfect"),
                                   task=_task()).split("</style>", 1)[-1]
    assert "没生成出来" in body
    assert "catalog 读不动" in body, "要说清是什么坏了，别只说'出错了'"
    assert "100%" in body, "一块坏了不能连分数都不显示"


def test_a_broken_recall_block_also_says_so(monkeypatch):
    from arena import feynman
    from arena.trace_pipeline import run_fixture

    def boom(*args, **kwargs):
        raise RuntimeError("词表缺一行")

    monkeypatch.setattr(feynman, "build_prompt", boom)
    body = report_html.render_html(run_fixture("raw-perfect"),
                                   task=_task()).split("</style>", 1)[-1]
    assert "没生成出来" in body and "词表缺一行" in body
    assert "接下来练什么" in body, "另一块不受影响"


def test_page_states_which_scoring_rules_produced_the_score():
    """同一份提交在规则改前改后拿到两个分数时，学习者要能看出不是自己退步了。"""
    from arena.diagnosis_report import SCORING_VERSION
    from arena.trace_pipeline import run_fixture

    body = report_html.render_html(run_fixture("raw-perfect")).split("</style>", 1)[-1]
    assert "版判分规则" in body
    # 不写死日期：抬版本是常规动作（B-67 抬过一次），写死会变成"改口径顺带弄红一条测试"。
    assert SCORING_VERSION in body, "版本号没带到页面上"


def test_old_report_without_a_version_says_nothing_instead_of_unknown():
    """老报告没有这个字段：不写"未知版本"，也不写"v0"——那种占位话只会让人来问。"""
    from arena.trace_pipeline import run_fixture

    report = dict(run_fixture("raw-perfect"))
    report.pop("scoring_version", None)
    body = report_html.render_html(report).split("</style>", 1)[-1]
    assert "版判分规则" not in body
    assert "未知" not in body


# ── 复述框的两种形态（B-58）─────────────────────────────────────────────────

def _recall_page(**kwargs) -> str:
    from arena.trace_pipeline import run_fixture

    return report_html.render_html(run_fixture("raw-perfect"), task=_task(), **kwargs)


def test_a_served_page_puts_the_box_in_a_form_and_says_where_it_goes():
    """服务端渲染时输入框必须是个真表单——不然"写完发回给我"没有出口。

    仍然不许有脚本：浏览器原生表单就够了（这条约束从 B-48 起没松过）。
    """
    import re

    body = _recall_page(recall_action="/s/abc/report/recall").split("</style>", 1)[-1]
    assert re.search(r'<form method="post" action="/s/abc/report/recall">', body)
    assert re.search(r'<textarea name="text"', body)
    assert "<button" in body and "交上去" in body
    assert "<script" not in body.lower()
    assert "不打分" in body, "得说清它不打分，否则会被当成附加题"

    foot = body.split('<p class="foot">', 1)[1]
    assert "不会上传任何东西" not in foot, "这一页确实上传了他写的话"
    assert "复述框里写的话" in foot


def test_an_offline_page_keeps_the_copy_it_out_hint_and_the_honest_footnote():
    """导出的 .html 没有服务器可交，只能自己复制走——那时"不联网"才是真话。"""
    body = _recall_page().split("</style>", 1)[-1]
    assert "<form" not in body
    assert "发回给我" in body
    assert "不会上传任何东西" in body


def test_a_previous_retell_is_prefilled_and_flagged_as_replaceable():
    """改过一版的人打开页面，要先看见自己上次写的，并知道再交会覆盖它。"""
    body = _recall_page(recall_action="/s/abc/report/recall",
                        recall={"text": "上次讲的那一版", "updated_at": "2026-11-26T10:09:00+00:00"}
                        ).split("</style>", 1)[-1]
    assert "上次讲的那一版" in body
    assert "2026-11-26 10:09" in body
    assert "覆盖" in body


def test_the_retell_is_escaped_so_it_cannot_become_page_markup():
    """复述是他自己打的字，会原样回到页面上——不转义就等于给页面开了个注入口。"""
    body = _recall_page(recall_action="/s/abc/report/recall",
                        recall={"text": "</textarea><script>alert(1)</script>",
                                "updated_at": "2026-11-26T10:00:00+00:00"})
    assert "<script>alert(1)</script>" not in body
    assert "&lt;script&gt;" in body


def test_the_two_flashes_are_different_sentences():
    """「记下了」与「什么都没写」不能共用一个回执：前者会让人以为存上了。"""
    saved = _recall_page(recall_action="/s/abc/report/recall",
                         recall_flash="saved").split("</style>", 1)[-1]
    empty = _recall_page(recall_action="/s/abc/report/recall",
                         recall_flash="empty").split("</style>", 1)[-1]
    assert "记下了" in saved and "什么都没写" not in saved
    assert "什么都没写" in empty and "记下了" not in empty



def test_diff_table_shows_missing_as_unfilled_and_quotes_strings():
    """独立报告页的对照表：null 不写「—」，字符串与数字并排能看出类型（2026-12-20）。"""
    table = report_html._diff_table(
        [
            {"field": "offending_line", "expected": 22, "actual": None},
            {"field": "valid_count", "expected": 16, "actual": "16"},
        ],
        {"offending_line": "出错行号", "valid_count": "有效条数"},
    )
    assert "<td>22</td>" in table
    assert 'class="off"&gt;未填写' in table or '<td class="off">未填写</td>' in table
    assert "—" not in table, f"空值仍显示成破折号：{table}"
    # 字符串必须带引号，否则与数字 16 并排一模一样
    assert "&quot;16&quot;" in table, table
    assert '<td class="off">&quot;16&quot;</td>' in table, table
