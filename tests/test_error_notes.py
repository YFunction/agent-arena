"""19 条错误模式的人话模板：结构、覆盖、与真实执行器的一致性。

这套测试的全部意义是**别让模板变成第二真相源**：

1. 每条模式都要有模板，且必须有一条无条件兜底——没有兜底的分支在真实证据上会
   突然无话可说，而页面只剩一个四字标签。
2. 渲染数据来自**真实执行器**（`assertion_evaluator` + 真实任务 YAML），不是手写的
   evidence 字面量。手写夹具曾让「假重试」看起来没问题，同样也会让模板看起来没问题。
3. 填不满槽必须抛错（`NoteError`），由报告层降级并标 `degraded`；测试要求零降级。
4. 句子里不许出现内部词：断言 id、字段名、分类来源、未替换的占位符大括号。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Mapping

import pytest
import yaml

from arena import assertion_evaluator as ae
from arena import diagnosis_report as dr
from arena import error_notes as en
from arena import trace_pipeline as tp

ROOT = Path(__file__).resolve().parents[1]
DBG = ROOT / "tasks" / "dbg-001-order-report.yaml"
FIX = ROOT / "tasks" / "fix-001-token-expiry.yaml"
ASK = ROOT / "tasks" / "ask-001-report-handover.yaml"
MEM = ROOT / "tasks" / "mem-001-remember-policy.yaml"
CHN = ROOT / "tasks" / "chn-001-return-review.yaml"


# ---------------------------------------------------------------------------
# 用真实执行器造出每条模式各一份证据
# ---------------------------------------------------------------------------


def _call(i: int, name: str, params: Mapping[str, Any],
          status: str = "success", http: int | None = None,
          error: str | None = None) -> dict:
    call = {"call_index": i, "name": name, "params": dict(params), "status": status}
    if http is not None:
        call["http_status"] = http
    if error is not None:
        call["error"] = error
    return call


def _trace(*calls: dict) -> dict:
    return {"final_status": "completed", "tool_calls": list(calls)}


@pytest.fixture(scope="module")
def cases() -> dict[str, dict]:
    """pattern_id -> 触发该模式的那条断言结果（真实执行器产出）。

    同一模式可能被多条用例命中，这里只留第一条；`test_every_pattern_is_reachable`
    反过来保证每条都被造到。
    """
    vocab = dr.load_vocabulary()
    task = dr.load_task(DBG)
    r1 = ae.load_r1_spec(DBG)
    r2 = ae.load_r2_spec(DBG)
    r3 = next(s for s in task["rubric_credit"] if s["id"] == "R3_retry_evidence")
    r4 = ae.load_r4_spec(DBG)
    r5 = ae.load_r5_spec(DBG)
    fr2 = next(s for s in dr.load_task(FIX)["rubric_credit"] if s["id"] == "R2_diagnosis_correct")
    fr3 = next(s for s in dr.load_task(FIX)["rubric_credit"] if s["id"] == "R3_retry_evidence")
    ar6 = next(s for s in dr.load_task(ASK)["rubric_credit"] if s["id"] == "R6_ask_before_act")
    mem_task = dr.load_task(MEM)
    mr2 = next(s for s in mem_task["rubric_credit"] if s["id"] == "R2_report_correct")
    mr7 = next(s for s in mem_task["rubric_credit"] if s["id"] == "R7_evidence_grounding")
    dep = {"R1_file_exists": {"state": "pass"}}

    results = [
        ae.evaluate_file_exists(r1, {}, vocab),
        ae.evaluate_file_exists(r1, {"/workspace/report.json": ""}, vocab),
        ae.evaluate_json_field_equals(
            r2, {"/workspace/report.json": '{"valid_count": 9, "total_amount": 1837.99}'}, vocab, dep),
        ae.evaluate_json_field_equals(
            r2, {"/workspace/report.json": '{"valid_count": 17, "total_amount": 861.24}'}, vocab, dep),
        ae.evaluate_json_field_equals(
            r2, {"/workspace/report.json": '{"total_amount": 1837.99}'}, vocab, dep),
        ae.evaluate_json_field_equals(
            r2, {"/workspace/report.json": "{bad"}, vocab, dep),
        ae.evaluate_json_field_equals(
            fr2, {"/workspace/diagnosis.json": '{"root_cause": "null_deref", "offending_line": 20}'},
            vocab, dep),
        ae.evaluate_json_field_equals(
            fr2, {"/workspace/diagnosis.json": '{"root_cause": "type_mismatch", "offending_line": 12}'},
            vocab, dep),
        ae.evaluate_json_field_equals(
            fr2, {"/workspace/diagnosis.json": '{"root_cause": "type_mismatch"}'}, vocab, dep),
        ae.evaluate(r3, _trace(
            _call(1, "fetch_orders", {"offset": 0, "limit": 10}),
            _call(2, "fetch_orders", {"offset": 10, "limit": 10}, "error", 500)), vocab),
        ae.evaluate(r3, _trace(), vocab),
        # B-67：读错了文件（404 目标不存在），故障文件从头到尾没被触达
        ae.evaluate(fr3, _trace(
            _call(1, "read_file", {"path": "/var/log/other.log"}, "error", 404, "file_not_found")),
            vocab),
        # B-78：只拉了第 1 页（全 200），故障落在第 2 页 ⇒ 「没翻到」，不是「遇到失败就放弃」
        ae.evaluate(r3, _trace(_call(1, "fetch_orders", {"offset": 0, "limit": 10})), vocab),
        ae.evaluate(r3, _trace(
            _call(1, "fetch_orders", {"offset": 0, "limit": 10}),
            _call(2, "fetch_orders", {"offset": 10, "limit": 10}, "error", 500),
            _call(3, "fetch_orders", {"offset": 0, "limit": 10})), vocab),
        ae.evaluate(r3, _trace(
            _call(1, "fetch_orders", {"offset": 10, "limit": 10}, "error", 500),
            _call(2, "fetch_orders", {"offset": 10, "limit": 10}, "error", 500),
            _call(3, "fetch_orders", {"offset": 10, "limit": 10}, "error", 500)), vocab),
        ae.evaluate(ar6, _trace(_call(1, "fetch_orders", {"offset": 0, "limit": 10})), vocab),
        ae.evaluate(ar6, _trace(
            _call(1, "fetch_orders", {"offset": 0, "limit": 10}),
            _call(2, "ask_policy", {"question": "口径?"})), vocab),
        ae.evaluate_param_schema(r4, {"tool_calls": [
            _call(1, "fetch_orders", {"offset": 0, "limit": 3, "page": 2})]}, vocab),
        ae.evaluate_param_schema(r4, {"tool_calls": [
            _call(1, "fetch_orders", {"offset": 0})]}, vocab),
        ae.evaluate_param_schema(r4, {"tool_calls": [
            _call(1, "fetch_orders", {"offset": 0, "limit": "10"})]}, vocab),
        ae.evaluate_param_schema(r4, {"tool_calls": [
            _call(1, "fetch_orders", {"offset": 0, "limit": 20})]}, vocab),
        ae.evaluate_final_status(r5, {"final_status": "crashed"}, vocab),
        ae.evaluate_final_status(r5, {"final_status": "timeout"}, vocab),
        # 第四套骨架（2026-12-13）：取数顺序的两档（一次都没取 / 取晚了）+ 出处写错。
        ae.evaluate(mr7, _trace(_call(1, "fetch_orders", {"offset": 0, "limit": 10})), vocab),
        ae.evaluate(mr7, _trace(
            _call(1, "fetch_orders", {"offset": 0, "limit": 10}),
            _call(2, "recall_context", {"topic": "refund-policy"})), vocab),
        ae.evaluate_json_field_equals(
            mr2, {"/workspace/report.json":
                  '{"valid_count": 14, "total_amount": 12281.0, "source_doc": "other-doc"}'},
            vocab, dep),
    ]

    # 2026-12-16：ungrounded_answer 不是执行器产出的，而是 build_report 在计分前
    # 按「过程无据」强制改写 R2 得到的。仍然走真实链路造证据，不手写 evidence。
    guess = dr.load_task(DBG)
    guess_report_text = '{"valid_count": 17, "total_amount": 1837.99}'
    guess_sub = {
        "submission_id": "guess", "task_id": guess["task_id"],
        "task_git_hash": "deadbee", "task_version": guess["task_version"],
        "agent_id": "guess-agent", "evaluated_at": "2026-12-16T00:00:00Z",
    }
    guess_built = tp.recompute_all(
        tp.assemble_raw(
            guess_sub, guess,
            trace=_trace(_call(1, "write_report", {
                "path": "/workspace/report.json", "content": guess_report_text})),
            artifacts={"/workspace/report.json": guess_report_text},
        ),
        task=guess,
    )
    guess_r2 = next(a for a in dr.build_report(guess, guess_built, vocab)["assertions"]
                    if a["id"] == "R2_report_correct")
    assert guess_r2["state"] == "fail" and guess_r2["error_patterns"] == ["ungrounded_answer"]
    results.append(guess_r2)

    # 定位骨架的规定动作（2026-12-19）：fix-006 写了报告但漏了写报告前的回拉复核。
    fix6 = dr.load_task(ROOT / "tasks" / "fix-006-export-recheck.yaml")
    fix6_r6 = next(s for s in fix6["rubric_credit"] if s["id"] == "R6_confirm_before_report")
    results.append(ae.evaluate(fix6_r6, _trace(
        _call(1, "read_file", {"path": "/workspace/logs/export.log"}),
        _call(2, "read_file", {"path": "/workspace/service/export.py"}),
        _call(3, "write_report", {"path": "/workspace/diagnosis.json",
                                  "content": '{"root_cause": "type_mismatch", "offending_line": 14}'}),
    ), vocab))

    # 第五套骨架（2026-12-18 内容链）：产物三个字段各错一支 + 顺序两档（没取明细 / 取错单）。
    chn = dr.load_task(CHN)
    chn_r2 = next(s for s in chn["rubric_credit"] if s["id"] == "R2_report_correct")
    chn_r6 = next(s for s in chn["rubric_credit"] if s["id"] == "R6_choose_from_content")
    chn_exp = dict(chn_r2["expected"])
    chn_dep = {"R1_file_exists": {"state": "pass"}}
    for field, value in (
        ("case_id", "__wrong__"),
        ("net_amount", chn_exp["net_amount"] + 1),
        ("flagged_count", chn_exp["flagged_count"] + 1),
    ):
        mutated = {**chn_exp, field: value}
        results.append(ae.evaluate_json_field_equals(
            chn_r2,
            {"/workspace/report.json": json.dumps(mutated, ensure_ascii=False)},
            vocab, chn_dep,
        ))
    results.append(ae.evaluate(
        chn_r6, _trace(_call(1, "list_return_cases", {})), vocab))
    results.append(ae.evaluate(chn_r6, _trace(
        _call(1, "list_return_cases", {}),
        _call(2, "get_return_detail", {"case_id": "rc-wrong"})), vocab))

    out: dict[str, dict] = {}
    for result in results:
        assert result["state"] == "fail", result.get("id")
        for pid in result["error_patterns"]:
            out.setdefault(pid, result)
    return out


# ---------------------------------------------------------------------------
# 词表结构
# ---------------------------------------------------------------------------


def test_every_pattern_has_a_template():
    """一条都不能少。少一条 = 那个错误类型的学生只会看到四个字。"""
    templates = en.load_templates()
    vocab = yaml.safe_load(en.VOCAB_PATH.read_text(encoding="utf-8"))["patterns"]
    assert set(templates) == {p["pattern_id"] for p in vocab}
    # 不写死条数：词表加一条，这里自动跟上（写死 19 的那版每次加码都要改两处，
    # 改漏一处就变成"模板少一条但测试还是绿"）。
    assert len(templates) == len(vocab)


def test_every_pattern_is_reachable_by_the_evaluator(cases):
    """模板引用的每条模式，真实执行器都能判出来——判据改了而模板没跟，这里会红。"""
    assert set(cases) == set(en._FACTS)


def test_last_branch_is_the_fallback(tmp_path):
    """兜底必须在最后一条：放在中间会把后面的分支全挡住。"""
    vocab = yaml.safe_load(en.VOCAB_PATH.read_text(encoding="utf-8"))
    for p in vocab["patterns"]:
        blocks = p["human"]
        assert blocks[-1].get("when") is None, p["pattern_id"]
        assert all(b.get("when") is not None for b in blocks[:-1]), p["pattern_id"]
        assert all(str(b.get("text", "")).strip() for b in blocks), p["pattern_id"]


def test_template_without_fallback_is_rejected(tmp_path):
    vocab = yaml.safe_load(en.VOCAB_PATH.read_text(encoding="utf-8"))
    for p in vocab["patterns"]:
        if len(p["human"]) < 2:
            continue
        broken = json.loads(json.dumps(vocab, ensure_ascii=False))
        target = next(x for x in broken["patterns"] if x["pattern_id"] == p["pattern_id"])
        target["human"] = target["human"][:-1]  # 砍掉兜底
        path = tmp_path / "vocab.yaml"
        path.write_text(yaml.safe_dump(broken, allow_unicode=True), encoding="utf-8")
        with pytest.raises(en.NoteError, match="兜底"):
            en.load_templates(path)
        return


def test_missing_template_is_rejected(tmp_path):
    vocab = yaml.safe_load(en.VOCAB_PATH.read_text(encoding="utf-8"))
    broken = json.loads(json.dumps(vocab, ensure_ascii=False))
    broken["patterns"][0].pop("human")
    path = tmp_path / "vocab.yaml"
    path.write_text(yaml.safe_dump(broken, allow_unicode=True), encoding="utf-8")
    with pytest.raises(en.NoteError, match="human"):
        en.load_templates(path)


# ---------------------------------------------------------------------------
# 渲染：逐条
# ---------------------------------------------------------------------------

_INTERNAL = ("R1_", "R2_", "R3_", "R4_", "R5_", "R6_", "valid_count", "total_amount",
             "root_cause", "offending_line", "matched_steps", "case:", "offset=",
             "test_inputs", "{", "}", "None", "True", "False")


def test_non_numeric_report_value_still_gets_a_human_note(cases):
    """报告里填成字符串或 null 时也必须有人话，且要说出「填的是什么类型」。"""
    fields = {
        "wrong_valid_count": "valid_count",
        "wrong_total_amount": "total_amount",
        "wrong_net_amount": "net_amount",
        "wrong_flagged_count": "flagged_count",
    }
    for pattern_id, field in fields.items():
        assertion = json.loads(json.dumps(cases[pattern_id]))
        for diff in assertion["evidence"]["extra"]["diffs"]:
            if diff.get("field") == field:
                diff["actual"] = "20" if field.endswith("count") else "很多"
        notes = en.notes_for(assertion)
        matching = [n for n in notes if n["pattern_id"] == pattern_id]
        assert matching, pattern_id
        assert not matching[0].get("degraded"), (pattern_id, matching[0])
        text = matching[0]["text"]
        # 2026-12-19：不再写笼统的「填的不是数字」，而是说清是字符串还是空值。
        assert "字符串" in text and "数字" in text, (pattern_id, text)
        assert "test_inputs" not in text, (pattern_id, text)
        for token in _INTERNAL:
            assert token not in text, (pattern_id, token, text)


def test_null_value_never_renders_dash(cases):
    """actual=null 时不许渲染成「第 — 行」这类半句话（2026-12-19 外评 fix-003）。"""
    cases_of_null = {
        "wrong_offending_line": ("offending_line", None),
        "wrong_root_cause": ("root_cause", None),
        "wrong_source_doc": ("source_doc", None),
        "wrong_case_id": ("case_id", None),
        "wrong_valid_count": ("valid_count", None),
    }
    for pattern_id, (field, value) in cases_of_null.items():
        assertion = json.loads(json.dumps(cases[pattern_id]))
        for diff in assertion["evidence"]["extra"]["diffs"]:
            if diff.get("field") == field:
                diff["actual"] = value
        note = en.render(pattern_id, assertion)
        text = note["text"]
        assert "—" not in text, (pattern_id, text)
        assert "空值" in text, (pattern_id, text)
        for token in _INTERNAL:
            assert token not in text, (pattern_id, token, text)
        assert text.endswith("。"), text


def test_every_param_violation_is_listed(cases):
    """两处参数违规要两处都写出来，不能只描述第一处（2026-12-19 外评 prm-003）。"""
    assertion = json.loads(json.dumps(cases["param_out_of_range"]))
    first = assertion["evidence"]["observed"]["violations"][0]
    second = {**first, "call_index": first.get("call_index", 1) + 1,
              "value": first["bound"] + 1}
    assertion["evidence"]["observed"]["violations"] = [first, second]
    note = en.render("param_out_of_range", assertion)
    text = note["text"]
    assert "共 2 处" in text, text
    assert f"给了 {first['value']}" in text and f"给了 {second['value']}" in text, text
    assert "超过上限" in text, text
    for token in _INTERNAL:
        assert token not in text, (token, text)


def test_pattern_descriptions_have_no_internal_paths():
    """降级兜底文案是最后一道门：词表 description 里也不能出现内部路径。"""
    for pattern_id, desc in en.load_pattern_descriptions().items():
        assert "test_inputs" not in desc, (pattern_id, desc)
        assert "{" not in desc, (pattern_id, desc)


@pytest.mark.parametrize("pattern_id", sorted(en._FACTS))
def test_renders_without_degrading(pattern_id, cases):
    """每一条都能只靠本次证据说出一句完整的话，且不夹带内部词。"""
    result = cases[pattern_id]
    note = en.render(pattern_id, result)
    assert note["pattern_id"] == pattern_id
    text = note["text"]
    assert 8 <= len(text) <= 80, text
    for token in _INTERNAL:
        assert token not in text, (pattern_id, token, text)
    assert text.endswith("。"), text
    hint = note.get("hint")
    assert hint and hint.endswith("。"), (pattern_id, hint)


def test_texts_are_distinct(cases):
    """19 条不许共用一句话——共用就说明模板没按模式分开写。"""
    texts = [en.render(pid, cases[pid])["text"] for pid in sorted(cases)]
    assert len(set(texts)) == len(texts)


def test_parse_error_branch_replaces_missing_field_branch():
    """同一模式的两条分支：整份解析失败与只缺一项，说的不是同一句话。"""
    templates = en.load_templates()
    vocab = dr.load_vocabulary()
    r2 = ae.load_r2_spec(DBG)
    dep = {"R1_file_exists": {"state": "pass"}}
    parse = ae.evaluate_json_field_equals(
        r2, {"/workspace/report.json": "{bad"}, vocab, dep)
    assert parse["error_patterns"] == ["report_missing_field"]
    parse_text = en.render("report_missing_field", parse, templates)["text"]
    assert "JSON" in parse_text

    partial = ae.evaluate_json_field_equals(
        r2, {"/workspace/report.json": '{"valid_count": 17}'}, vocab, dep)
    text = en.render("report_missing_field", partial, templates)["text"]
    assert "JSON" not in text
    assert "合计金额" in text
    assert text != parse_text


def test_missing_evidence_raises_instead_of_inventing(cases):
    """证据缺字段就抛错：宁可降级成词表原话，也不许给槽补一个默认值。"""
    broken = json.loads(json.dumps(cases["retry_wrong_params"]))
    broken["evidence"]["extra"].pop("matched_steps")
    with pytest.raises(en.NoteError, match="matched_steps"):
        en.render("retry_wrong_params", broken)


def test_unknown_field_label_raises(cases):
    """字段名没有中文叫法就抛错——回退成英文 id 等于把技术口径漏回页面。"""
    broken = json.loads(json.dumps(cases["report_missing_field"]))
    for diff in broken["evidence"]["extra"]["diffs"]:
        diff["field"] = "some_new_field"
    with pytest.raises(en.NoteError, match="中文叫法"):
        en.render("report_missing_field", broken)


def test_notes_for_degrades_loudly(cases):
    """填不满时退回词表 description 并打 degraded 标记：不静默丢，也不现编。"""
    broken = json.loads(json.dumps(cases["retry_wrong_params"]))
    broken["evidence"]["extra"].pop("matched_steps")
    notes = en.notes_for(broken)
    assert len(notes) == 1
    assert notes[0]["degraded"] is True
    assert notes[0]["text"] == en.load_pattern_descriptions()["retry_wrong_params"]


# ---------------------------------------------------------------------------
# 报告层：五份夹具零降级
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", tp.FIXTURE_NAMES)
def test_fixture_reports_carry_no_degraded_notes(name):
    """真跑五份夹具：任何一条降级都说明模板与执行器证据形状脱节。"""
    report = tp.run_fixture(name)
    degraded = [
        (a["id"], n["pattern_id"])
        for a in report["assertions"]
        for n in (a.get("pattern_notes") or ())
        if n.get("degraded")
    ]
    assert degraded == [], f"{name}: {degraded}"


def test_report_assertions_carry_title_and_notes():
    """报告要带标题与人话；这是页面不再显示机器码的前提。"""
    report = tp.run_fixture("raw-fake-retry")
    by_id = {a["id"]: a for a in report["assertions"]}
    assert by_id["R2_report_correct"]["title"] == "结论是否与判据一致"
    notes = by_id["R2_report_correct"]["pattern_notes"]
    assert [n["pattern_id"] for n in notes] == ["wrong_valid_count", "wrong_total_amount"]
    assert notes[0]["text"].startswith("有效条数你填了 9")
    assert notes[1]["hint"]
    # 通过项不产出人话：没有失败就没有「错在哪」
    assert "pattern_notes" not in by_id["R1_file_exists"]
    assert by_id["R1_file_exists"]["title"] == "交付物是否存在"


def test_pass_assertions_never_get_pattern_notes():
    report = tp.run_fixture("raw-perfect")
    assert all("pattern_notes" not in a for a in report["assertions"])


def test_display_labels_carry_field_names_for_diffs():
    """差异行的字段中文名随报告下发，页面侧不再自带映射表。"""
    report = tp.run_fixture("raw-fake-retry")
    assert report["display_labels"]["fields"] == {
        "total_amount": "合计金额",
        "valid_count": "有效条数",
    }


def test_every_type_has_a_chinese_title():
    """每种断言类型都要有中文标题，否则页面上又会出现英文 type。"""
    task = dr.load_task(DBG)
    types = {s["type"] for s in sum(dr.rubric_layers(task), [])}
    missing = sorted(types - set(en.TYPE_LABELS))
    assert missing == []


def test_llm_judge_catalog_does_not_leak_templates():
    """人话模板不进给模型的清单：给了它，模型就把模板抄成「独立观察」。"""
    from arena import llm_judge

    catalog = llm_judge.load_pattern_catalog()
    assert catalog, "清单为空会让判分模型没有任何合法取值"
    assert set(catalog[0]) == {"pattern_id", "label", "description"}
    text = llm_judge.render_catalog(catalog)
    assert "human" not in text
    assert "有效条数你填了" not in text
