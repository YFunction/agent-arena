"""把诊断报告导成一个自包含的 HTML 页（B-48）。

## 它替代的是什么

到现在为止，报告只有两种形态：一份 JSON（人读不了）、一个安卓页面（要装 APK、
数据还是打包死的）。试用要给同学"看完能说话"的东西，而他们手上只有浏览器。

所以这里只做一件事：**报告 JSON → 一个 .html，双击就能看，不联网、没有外链**。

## 一条硬规则：不出现机器码

页面里不许出现断言 id（`R2_report_correct`）、字段名（`valid_count`）、
`expected` / `observed` 这类词。这些在 `docs/android-ui-handoff.md` §4.6 已经定过：
学习者看到的应该是「结论是否与判据一致」「有效条数你填了 9，按剔除规则应为 17」，
而不是"哪条断言挂了"。`tests/test_report_html.py` 把这条锁死。

工具名（`fetch_orders`）与参数名（`offset` / `limit`）**照原样显示**——题面里就是这些词，
翻译反而对不上。这与"不出现断言 id"不矛盾：前者是学习者要调的东西，后者是内部判分标识。

## 为什么不用模板引擎

一页、五个区块、没有循环嵌套的样式切换。引 Jinja 等于为一个文件加一条依赖，
而这套东西的部署前提是"标准库就能跑"（外部回件 Q6 的结论）。
"""

from __future__ import annotations

import argparse
import html
import json
from pathlib import Path

from . import ui

STATE_LABEL = {
    "pass": "通过",
    "fail": "没过",
    "blocked": "没法判定",
    "unscored": "没算分",
}
# 四态四档（B-79）。以前 blocked 与 unscored 共用 `warn`，页面上只有文案不同——
# 但它们下一步动作相反：blocked 是「他没跑完流程」（该催他补），unscored 是「我们没证据」
# （不许归因于他）。共用一档等于把"冤枉人"的风险做进界面。
STATE_CLASS = {
    "pass": "ok",
    "fail": "bad",
    "blocked": "blocked",
    "unscored": "unscored",
}

# 样式全部来自共享层（B-80）：令牌 + 基础排版 + 报告页特有。
# 这个文件里**不再出现十六进制色值**——换皮肤只改 ui.TOKENS，测试盯着这一条。
_CSS = ui.STYLE


def _esc(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _label(mapping: dict, key: str) -> str:
    """有中文就用中文，没有就退回原文——但绝不退回断言 id（调用方保证不把 id 传进来）。"""
    return str(mapping.get(key) or key)


def _verdict(report: dict) -> tuple[str, str]:
    """一句话总判定 + 它的视觉档（前端简报 L0）。

    四种，与四态**同名但不是四态本身**：总判定是「这份提交整体怎么样」，
    四态是「每一条断言各自怎么样」。两者不能互相推导——全过必须有 fail=0 且无 blocked；
    而"没判出来"不是"有缺陷"，它是"我们（或他）没给出足够证据"，措辞不能借失败的词。
    """
    score = report.get("score") or {}
    if score.get("voided"):
        # 按旧版本规则算的：重交一次就好，不是他的问题
        return "本次不算数", "voided"
    if score.get("disqualified"):
        # 硬性要求没过 = 这份提交整体不合格，与"有缺陷"同属红色一档
        # （它比单条 fail 更重，但视觉上不该另起一套颜色，否则四档变五档）
        return "硬性要求没过", "bad"
    by = score.get("by_state") or {}
    if int(by.get("fail") or 0):
        return "有缺陷", "bad"
    if int(by.get("blocked") or 0) or int(by.get("unscored") or 0):
        return "没判出来", "unscored"
    if int(by.get("pass") or 0):
        # 产物全对但判定不可信（参考结果）时，不给「全过」这个完整通过结论
        verification = report.get("verification")
        if isinstance(verification, dict) and verification.get("level") == "reference":
            return "全对，但仅作参考", "unscored"
        return "全过", "ok"
    return "还没判", "blocked"


def _verification_block(report: dict) -> str:
    """判定可信度（2026-12-16 外部裁判后的两层口径）：与分数分开摆。

    文案整句由报告 `verification.note` 给出，页面不另拼一句话。
    旧报告没有这个块时整块不出现（缺失 = 旧口径，不补默认值）。
    """
    v = report.get("verification")
    if not isinstance(v, dict) or not v.get("note"):
        return ""
    level = str(v.get("level") or "")
    tag = "ok" if level == "verified" else ("unscored" if level == "insufficient" else "warn")
    label = str(v.get("label") or level)
    return ('<div class="card"><span class="tag ' + tag + '">' + _esc(label) + '</span>'
            f'<div class="ttl">{_esc(v.get("note"))}</div></div>')


# 分组的顺序就是优先级：**失败置顶**，其次两种"没判"，最后才是通过。
# 通过组默认收起（简报 L1），但整份全是 pass 时展开——那时没有噪音要压，
# 收起来反而让人多点一次才看到"我过了"。
_GROUP_ORDER = ("fail", "blocked", "unscored", "pass")


# ── L2：期望 vs 实际 ────────────────────────────────────────────────────────
# 只给**有证据的失败**画对照，三条边界各有理由：
#   · pass 不画：五张"通过"卡各带一张对照表就是噪音（L1 已经把它折起来了）；
#   · blocked / unscored 不画：前者 `observed` 是 None，后者可能是"0 次调用、0 处不合规"
#     这种看着像满分的东西——画出来等于替它宣布通过；
#   · 只渲染**我们知道含义**的字段。evidence 里混着给作者看的设计注记（R3 的 `note`
#     在解释"为什么用 offset_covers"、blocked 的 `blocked_by` 是断言 id），
#     通用地"把 JSON 摊开"会把它们印到学生眼前，等于把刚去掉的机器码装回去。
_STATUS_WORD = {"completed": "正常结束", "crashed": "中途崩了", "timeout": "超时被掐断"}


def _scalar(value: object) -> str | None:
    """标量转人话；容器与 None 返回 None（调用方要据此决定"这一格不显示"）。"""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return f"{value:g}"
    if isinstance(value, str):
        return value
    return None


def _call_phrase(call: dict) -> str:
    """一条判据要求翻成"调什么、要翻到第几条、该成还是该败"。"""
    name = str(call.get("name") or "调用工具")
    match = call.get("params_match") or {}
    where = ""
    covers = match.get("offset_covers")
    if isinstance(covers, int) and not isinstance(covers, bool):
        where = f"（这次要能翻到第 {covers} 条）"
    elif isinstance(match.get("path"), str):
        where = f"（读 {match['path']}）"
    status = call.get("status")
    code = call.get("http_status")
    if status == "error":
        outcome = f"失败（{code}）" if isinstance(code, int) else "失败"
    elif status == "timeout":
        outcome = "超时"
    elif status == "success":
        outcome = "成功"
    else:
        outcome = ""
    return f"调 {name}{where}{outcome}"


def _ordinal(index: int) -> str:
    names = {1: "第一次", 2: "第二次", 3: "第三次", 4: "第四次", 5: "第五次"}
    return names.get(index, f"第 {index} 次")


def _call_outcome(call: dict) -> str:
    status, code = call.get("status"), call.get("http_status")
    if status == "error":
        return f"失败（{code}）" if isinstance(code, int) else "失败"
    if status == "timeout":
        return "超时"
    if status == "success":
        return "成功"
    return "调用"


def _repeat_phrase(calls: list[dict]) -> str:
    """同一处要调多次时压成一句——连着读两遍"调 fetch_orders（要能翻到第 10 条）"没人受得了。"""
    head = _call_phrase({**calls[0], "status": None})
    steps = "，".join(
        f"{_ordinal(i)}{_call_outcome(c)}" for i, c in enumerate(calls, 1)
    )
    return f"{head}，共 {len(calls)} 次：{steps}"


def _expected_and_actual(assertion: dict) -> tuple[str, str] | None:
    """按断言类型给两段人话；说不清的返回 None（宁可不显示，也不摊 JSON）。"""
    ev = assertion.get("evidence") or {}
    expected, observed = ev.get("expected"), ev.get("observed")
    atype = str(assertion.get("type") or "")

    if atype == "file_exists":
        if not isinstance(observed, dict):
            return None
        if not observed.get("exists"):
            got = "没有这个文件"
        elif not observed.get("non_empty"):
            got = "文件在，但是空的"
        else:
            size = observed.get("size_bytes")
            got = f"文件在，{size} 字节" if isinstance(size, int) else "文件在，而且不是空的"
        return "文件在，而且不是空的", got

    if atype == "trace_final_status":
        got = _STATUS_WORD.get(str(observed)) if observed is not None else None
        return ("跑完了，正常结束", got) if got else None

    if atype == "trace_param_schema_valid":
        if not isinstance(observed, dict):
            return None
        checked = observed.get("checked_calls")
        if not isinstance(checked, int) or isinstance(checked, bool):
            return None
        bad = observed.get("violations") or []
        got = (f"{checked} 次调用，0 处不合规" if not bad
               else f"{checked} 次调用，{len(bad)} 处不合规")
        return "每次调用的参数都要合规", got

    if atype == "trace_sequence":
        calls = expected.get("calls") if isinstance(expected, dict) else None
        calls = [c for c in calls or [] if isinstance(c, dict)]
        if not calls or not isinstance(observed, dict):
            return None
        spots = {(str(c.get("name")), str(sorted((c.get("params_match") or {}).items())))
                 for c in calls}
        want = _repeat_phrase(calls) if len(spots) == 1 and len(calls) > 1 \
            else "，然后".join(_call_phrase(c) for c in calls)
        offsets = observed.get("offsets")
        if not isinstance(offsets, list):
            return None
        if not offsets:
            got = "一次都没调"
        else:
            shown = " / ".join(str(o) for o in offsets[:10])
            got = f"调了 {len(offsets)} 次，翻到：{shown}"
            statuses = observed.get("statuses")
            # 只有两列等长才能逐次对应。不等长说明 statuses 记的不是"每条调用的结果"
            # （常见于只记了失败那几条），此时硬算次数就是编。
            if isinstance(statuses, list) and len(statuses) == len(offsets):
                failed = sum(1 for s in statuses if s != "success")
                if failed:
                    got += f"，其中 {failed} 次没成功"
        return want, got

    return None


def _same_value(expected: object, actual: object, tolerance: object) -> bool:
    """判据自己给了容差就按容差比——容差之内不算差异，否则页面在替判据说反话。"""
    numbers = (int, float)
    pairs = isinstance(expected, numbers) and isinstance(actual, numbers)
    plain = not isinstance(expected, bool) and not isinstance(actual, bool)
    if pairs and plain and isinstance(tolerance, numbers) and not isinstance(tolerance, bool):
        return abs(expected - actual) <= tolerance
    return expected == actual


def _diff_cell(value: object, *, blank: str) -> str:
    """对照表里一格怎么显示。

    2026-12-20 外评：`null` 原来显示成「—」，字符串 `"16"` 与数字 `16` 并排也一模一样。
    这里与 React 报告页对齐：空值写「未填写」，字符串带引号，容器按 JSON 显示——
    不改判分，只让读者不看解释也能分出类型。
    """
    if value is None:
        return blank
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (int, float)):
        return _scalar(value) or str(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    try:
        return json.dumps(value, ensure_ascii=False)
    except TypeError:
        return str(value)


def _diff_table(diffs: list, fields: dict) -> str:
    rows = []
    for diff in diffs:
        if not isinstance(diff, dict):
            continue
        key = str(diff.get("field") or "")
        name = fields.get(key) or key
        want_raw, got_raw = diff.get("expected"), diff.get("actual")
        if want_raw is None and got_raw is None:
            continue
        want = _diff_cell(want_raw, blank="—")
        got = _diff_cell(got_raw, blank="未填写")
        same = _same_value(want_raw, got_raw, diff.get("tolerance"))
        cell = "" if same else ' class="off"'
        rows.append(
            f'<tr><td class="k">{_esc(name)}</td><td>{_esc(want)}</td>'
            f'<td{cell}>{_esc(got)}</td></tr>'
        )
    if not rows:
        return ""
    return ('<table class="diffs"><thead><tr><th>哪一项</th><th>期望</th>'
            '<th>实际</th></tr></thead><tbody>' + "".join(rows) + "</tbody></table>")


def _compare_block(assertion: dict, fields: dict) -> str:
    """一条断言卡里的"期望 vs 实际"。只对 fail 生效（理由见本节顶部）。"""
    if str(assertion.get("state") or "") != "fail":
        return ""
    ev = assertion.get("evidence") or {}
    diffs = (ev.get("extra") or {}).get("diffs") or []
    if diffs:
        return _diff_table(diffs, fields)
    pair = _expected_and_actual(assertion)
    if not pair:
        return ""
    want, got = pair
    return (
        '<div class="cmp">'
        f'<div><h4>期望</h4><div class="v">{_esc(want)}</div></div>'
        f'<div><h4>实际</h4><div class="v">{_esc(got)}</div></div>'
        "</div>"
    )


def _grouped_assertions(report: dict) -> str:
    assertions = report.get("assertions") or []
    if not assertions:
        return ""
    buckets: dict[str, list[dict]] = {}
    for assertion in assertions:
        buckets.setdefault(str(assertion.get("state") or "unscored"), []).append(assertion)
    # 未知状态不许静默丢：单列一组放最后，宁可显示得难看，也不能让一条断言消失
    extra = [k for k in buckets if k not in _GROUP_ORDER]
    all_pass = set(buckets) == {"pass"}
    # 字段中文名来自报告自己（display_labels.fields），页面不另造一份
    fields = (report.get("display_labels") or {}).get("fields") or {}
    view = report.get("trace_view") or []

    out = ["<h2>逐项看</h2>"]
    for state in _GROUP_ORDER + tuple(extra):
        rows = buckets.get(state) or []
        if not rows:
            continue
        opened = " open" if (state != "pass" or all_pass) else ""
        out.append(f'<details class="group"{opened}>')
        out.append(
            f"<summary>{_esc(STATE_LABEL.get(state, state))} {len(rows)} 项</summary>"
        )
        out.extend(_assertion_card(a, fields, view) for a in rows)
        out.append("</details>")
    return "".join(out)


def _score_block(report: dict) -> str:
    score = report.get("score") or {}
    ratio = float(score.get("ratio") or 0.0)
    by_state = score.get("by_state") or {}
    verdict, tone = _verdict(report)
    verification = report.get("verification")
    reference = isinstance(verification, dict) and verification.get("level") == "reference"
    caption = "产物得分（参考，不计入掌握度）" if reference else "这道题这次拿到的分"
    pieces = [
        f'<div class="score"><b>{ratio * 100:.0f}%</b>'
        f'<span>{caption}</span></div>'
    ]
    # 总判定排在四个计数前面：先回答"整体怎么样"，再给"各几条"
    chips = [f'<span class="verdict {tone}">{_esc(verdict)}</span>']
    for state in ("pass", "fail", "blocked", "unscored"):
        count = int(by_state.get(state) or 0)
        if count:
            chips.append(f'<span class="chip">{_esc(STATE_LABEL[state])} {count} 项</span>')
    if score.get("voided"):
        # 徽标已经说了「本次不算数」，这里补的是**为什么**（按旧版本规则算的），不是重复结论
        chips.append('<span class="chip">按旧版本规则算的，重交一次即可</span>')
    if chips:
        pieces.append('<div class="chips">' + "".join(chips) + "</div>")
    return '<div class="card">' + "".join(pieces) + "</div>"


def _annotation_block(report: dict) -> str:
    """不改分的两条过程标注（2026-12-16）：先写产物后取数 / 轨迹与故障位不符。

    文案由诊断报告写好（`report['annotations']`），这里只负责把它摆到页面上——
    页面不自己拼第二份解释，否则同一件事在 JSON 与页面会长成两种说法。
    """
    rows = [row for row in (report.get("annotations") or []) if isinstance(row, dict)]
    texts = [str(row.get("text") or "") for row in rows if row.get("text")]
    if not texts:
        return ""
    return ('<div class="card"><div class="ttl">过程备注</div>'
            + "".join(f'<div class="note">{_esc(text)}</div>' for text in texts)
            + "</div>")
def _assertion_card(assertion: dict, fields: dict | None = None,
                    view: list | None = None) -> str:
    state = str(assertion.get("state") or "unscored")
    tag = STATE_CLASS.get(state, "warn")
    # 标题缺失时不能拿 id 顶——那正是要藏起来的东西
    title = assertion.get("title") or "这项检查"
    out = [f'<div class="card"><span class="tag {tag}">{_esc(STATE_LABEL.get(state, state))}</span>',
           f'<div class="ttl">{_esc(title)}</div>']
    # 对照紧贴在标题下面、诊断说明上面：先让他看见"差在哪"，再读"为什么/怎么办"
    compare = _compare_block(assertion, fields or {})
    if compare:
        out.append(compare)

    notes = assertion.get("pattern_notes") or []
    facts = [n for n in notes if (n or {}).get("text")]
    if facts:
        for note in facts:
            out.append(f'<div class="fact">{_esc(note["text"])}</div>')
            if note.get("hint"):
                out.append(f'<div class="hint">下一步：{_esc(note["hint"])}</div>')
    elif state in ("unscored", "blocked"):
        # B-66（外评 2026-12-01 Q3）：判不出来的格子也必须给动作，否则一次失败同时被
        # 多条豁免规则免责时，整页会「一个下一步都没有」。理由码表只给人话、不归因。
        from . import unscored_notes

        note = unscored_notes.note_for(assertion.get("reason_code"))
        if note:
            out.append(f'<div class="fact">{_esc(note["plain"])}</div>')
            out.append(f'<div class="hint">下一步：{_esc(note["action"])}</div>')
        elif state == "unscored":
            out.append('<div class="hint">这一项这次没判——缺的是证据，不是你会不会。</div>')
        else:
            # `blocked` 的唯一依据是「前置没过」（builder 会拒掉无依据的 blocked），
            # 所以这句可以直说；「我来补」在这里是无中生有——没有东西等着我补。
            out.append('<div class="hint">这一项没轮到判：它前面那项没过。</div>')
    elif state != "pass":
        out.append('<div class="hint">这一项没有更细的说明——把过程发回给我，我来补。</div>')
    # L3：只给失败的"调用类"断言内嵌它自己那几次调用。通过了的不嵌（没东西要看），
    # 输出类断言（产物对不对）也不嵌（它跟调用无关，硬塞会把两件事混在一起）。
    related = _related_calls(assertion, view or [])
    if related and state == "fail":
        out.append(
            f'<details class="evd"><summary>这一项看的是这些调用（{len(related)} 条）'
            f"</summary>{_call_table(related)}</details>"
        )
    out.append("</div>")
    return "".join(out)


def _skill_block(report: dict) -> str:
    gaps = report.get("skill_gaps") or []
    if not gaps:
        return ""
    skills = (report.get("display_labels") or {}).get("skills") or {}
    rows = []
    for gap in gaps:
        skill = _label(skills, str(gap.get("skill_id") or ""))
        lost = gap.get("weight_lost")
        lost_text = f"，掉了 {lost} 分" if isinstance(lost, (int, float)) else ""
        rows.append(f"<li>{_esc(skill)}{_esc(lost_text)}</li>")
    return '<h2>这次暴露的薄弱点</h2><div class="card"><ul>' + "".join(rows) + "</ul></div>"


# 交付纪律类失败：一句话说清「这不扣掌握度」和「下一步只做一件事」。
_NO_MASTERY_HINT = "下一步：把这一步重做一遍再交一次就行。"


def _no_skill_block(report: dict) -> str:
    """归不到技能的失败（B-61）。

    没交产物 / 交了个空文件 / 中途崩了 / 超时——这四条错误模式在词表里
    `mapped_skill_ids` 是空的，所以它们进不了 `skill_gaps`，状态层不会给任何技能记分。
    报告 JSON 一直把它们收在 `unattributed_patterns` 里留痕，但**页面从来没渲染过它**：
    学习者看到「0 分」，往下翻只有一张「超时被掐断」的卡片，既不知道这算不算自己不会，
    也不知道该做什么——这次诊断对他没有一个可做的动作。

    所以这里只补两句话：为什么不计入掌握度，以及下一步唯一该做的事。
    **不新增技能、不改判据**：给噪声建技能节点等于造假证据（2026-11-30 外评三条判据全不过）。
    """
    rows = report.get("unattributed_patterns") or []
    if not rows:
        return ""
    # 标题与那句事实都从断言上取（`pattern_notes` 已由 `error_notes` 拼好），
    # 这一块不自己写第二份解释——否则同一件事在页面上有两种说法。
    says: dict[str, list[str]] = {}
    for a in report.get("assertions") or []:
        if a.get("id") is None:
            continue
        title = str(a.get("title") or "") or "这一步"
        facts = [str(n["text"]) for n in (a.get("pattern_notes") or []) if n.get("text")]
        says[str(a["id"])] = [title] + facts
    items = []
    for row in rows:
        title, *facts = says.get(str(row.get("assertion_id"))) or ["这一步"]
        item = f"<b>{_esc(title)}</b>" + (f"：{_esc(' '.join(facts))}" if facts else "")
        if item not in items:
            items.append(item)
    return ('<h2>这几项不算能力问题</h2><div class="card">'
            '<div class="note">没交产物、交了个空文件、中途崩了、超时——这几类说的是'
            "「流程有没有跑完」，不是「这个技能会不会」。所以它们不计入掌握度，也不进薄弱点。</div>"
            "<ul>" + "".join(f"<li>{item}</li>" for item in items) + "</ul>"
            f'<div class="hint">{_esc(_NO_MASTERY_HINT)}</div></div>')


def _short(value: object, limit: int = 48) -> str:
    """参数值太长就截断——`write_report` 的 content 是整份产物，塞进表格会把页面撑坏。"""
    text = "" if value is None else str(value)
    if len(text) <= limit:
        return text
    return f"{text[:limit]}…（共 {len(text)} 字）"


def _call_row(item: dict) -> str:
    """一次调用渲染成表格一行。参数里的整份产物只报字数——塞进表格会把页面撑坏。"""
    params = item.get("params") or {}
    detail = ", ".join(
        f"{k}=内容（{len(str(v))} 字）" if k == "content" else f"{k}={_short(v)}"
        for k, v in params.items()
    )
    status = item.get("status")
    if status == "error":
        result = f"失败（{item.get('http_status') or '连接不上'}）"
    elif status == "timeout":
        result = "超时"
    else:
        result = "成功"
    return (f"<tr><td>{_esc(item.get('call_index'))}</td>"
            f"<td><code>{_esc(item.get('name'))}</code></td>"
            f"<td>{_esc(detail)}</td><td>{_esc(result)}</td></tr>")


def _call_table(items: list) -> str:
    return ("<table><thead><tr><th>第几次</th><th>工具</th><th>参数</th><th>结果</th></tr>"
            "</thead><tbody>" + "".join(_call_row(i) for i in items) + "</tbody></table>")


def _related_calls(assertion: dict, view: list) -> list:
    """这条断言看的是哪几次调用。

    **口径是"按工具名筛"，不是"判据匹配上的那几次"**——后者要复刻评测器的匹配逻辑，
    一旦两处漂移，页面就会指着错误的调用说"就是这次"。筛选依据只取 `expected.calls[].name`
    这种明面上的东西；`trace_param_schema_valid` 检查的是全部调用，所以给全表。
    """
    atype = str(assertion.get("type") or "")
    if atype == "trace_param_schema_valid":
        return list(view)
    if atype == "trace_sequence":
        calls = ((assertion.get("evidence") or {}).get("expected") or {}).get("calls") or []
        names = {str(c.get("name")) for c in calls if isinstance(c, dict)}
        return [i for i in view if str(i.get("name")) in names]
    return []


def _trace_block(report: dict) -> str:
    view = report.get("trace_view") or []
    if not view:
        return ""
    # L3：整份过程默认收起。它长、且大多数时候只需要看"被判失败的那几次"——
    # 那几次已经折进各自的断言卡了（见 `_assertion_card`）。
    return ('<h2>你实际发出去的过程</h2>'
            '<details class="evd"><summary>共 %d 次调用 · 点开看每次的参数与结果</summary>'
            '<div class="card">%s</div></details>' % (len(view), _call_table(view)))


def _all_pass_block(report: dict) -> str:
    """全过的时候说点具体的话。

    第一份真实提交就是满分（学弟让 AI 写的脚本），页面当时只有五张"通过"卡片——
    等于什么都没告诉他。这里把**通过的技能名**列出来，再给一句下一步。
    技能名来自 `display_labels.skills`，不是写死在页面里的。
    """
    assertions = report.get("assertions") or []
    if not assertions or any(a.get("state") != "pass" for a in assertions):
        return ""
    if report.get("skill_gaps"):
        return ""
    skills = (report.get("display_labels") or {}).get("skills") or {}
    names: list[str] = []
    for assertion in assertions:
        skill_id = assertion.get("skill_id")
        if not skill_id:
            continue
        label = _label(skills, str(skill_id))
        if label not in names:
            names.append(label)
    detail = f"这次没扣分的是：{'、'.join(names)}。" if names else "这一题的检查全过了。"
    verification = report.get("verification")
    if isinstance(verification, dict) and verification.get("level") == "reference":
        # 参考结果不给「全过了」这个完整通过结论：产物对，但证据没通过核验
        return ('<div class="card"><span class="tag warn">产物全对（仅参考）</span>'
                f'<div class="ttl">{_esc(detail)}</div>'
                '<div class="hint">这只说明产物对：本次判定未通过核验，'
                "不计入掌握度，也不算通过。</div></div>")
    return ('<div class="card"><span class="tag ok">全过了</span>'
            f'<div class="ttl">{_esc(detail)}</div>'
            '<div class="hint">下一步：换一道同族更难的，或者把这次的做法用自己的话写三行——'
            "讲得清才算真会。</div></div>")


def _missing_block(title: str, reason: str) -> str:
    """某块没生成出来时说一句，而不是整块消失。

    静默消失最坏：用户以为"这产品本来就没有训练单"，而我这边看不到任何信号。
    """
    short = reason if len(reason) <= 90 else reason[:90] + "…"
    return (f'<h2>{_esc(title)}</h2><div class="card"><div class="note">'
            f"这块这次没生成出来（{_esc(short)}）。把报告连同这一行一起发回给我。</div></div>")


def _training_block(report: dict, task: dict, catalog_path: str | None) -> str:
    """训练单：下一步做哪道题、什么算练会、练完回来看哪几条。

    数据来自 `training.drill_brief()`，这里只负责排版。生成不出来就整块不出现，
    不写"暂无数据"——那会让人以为训练单从来没有。
    """
    from . import training

    try:
        failed = [str(a["id"]) for a in report.get("assertions") or []
                  if a.get("id") is not None and a.get("state") != "pass"]
        titles = {str(a["id"]): str(a.get("title") or "")
                  for a in report.get("assertions") or [] if a.get("id") is not None}
        brief = training.drill_brief(
            task, training.load_catalog(catalog_path or training.DEFAULT_CATALOG),
            focus_assertions=failed, assertion_titles=titles,
        )
    except Exception as exc:  # 训练单是附加信息：不能连累整页，但也不能装作没问题
        return _missing_block("接下来练什么", f"{type(exc).__name__}: {exc}")

    if brief.get("status") == "no_family":
        return ""
    parts = ['<h2>接下来练什么</h2><div class="card">']
    nxt = brief.get("next")
    if brief.get("status") == "has_next" and isinstance(nxt, dict):
        level = nxt.get("difficulty")
        level_text = f"（第 {level} 档）" if isinstance(level, int) else ""
        parts.append(f'<div class="ttl">下一道：{_esc(nxt.get("title"))}{_esc(level_text)}</div>')
        asks = [a for a in (nxt.get("asks") or []) if isinstance(a, str)]
        if asks:
            # 不再写"它会要求你："——标题已经说明这是下一道题，那半句只把小字加厚一层
            parts.append("<ul>")
            parts.extend(f"<li>{_esc(item)}</li>" for item in asks)
            parts.append("</ul>")
    else:
        parts.append('<div class="ttl">这一族你已经到最高档了</div>')

    if brief.get("criterion"):
        # 判据是**内容**，不是脚注：用正常字号说，不压成 13px 的灰字
        parts.append(f'<div class="fact"><b>什么算练会</b>：{_esc(brief["criterion"])}</div>')
    parts.append("</div>")
    return "".join(parts)


def _recall_block(report: dict, task: dict, *, action: str | None = None,
                  existing: dict | None = None, flash: str | None = None) -> str:
    """复述：三个问题 + 一个输入框（服务端渲染时还有"交上去"）。

    为什么把输入框放进报告页：一份满分报告此前"没什么可说的"，而满分恰恰是最需要
    复述的时刻——讲得出来才算真会。桌面端和手机浏览器的**语音输入都走系统输入法**
    （Windows 是 Win+H，手机是键盘上的麦克风键），所以这里只要有一个真正的文本框。

    **两种形态，一条区别**：`action` 为空 = 离线文件（`report_html.py` 导出的 .html），
    文字只能自己复制走；`action` 给了 = 服务端渲染，文字由这张表单交回服务器。
    后者是 B-58 补的：以前两种形态都写着"发回给我"，而那一页根本没有出口，
    关掉浏览器那段话就没了——"满分但讲不出来"这个状态因此永远抓不到。

    **仍然不判分**：交上来只是存原文。页面上一句"不打分"必须留着，
    否则学习者会以为这是一道还要被打分的附加题。

    **不渲染 `hints`**：「看提示要不要降权」还没拍板（BACKLOG B-32），提示一律不进页面。
    """
    from . import feynman

    try:
        prompt = feynman.build_prompt(report, task)
    except Exception as exc:
        return _missing_block("讲一遍（复述）", f"{type(exc).__name__}: {exc}")
    questions = [q for q in (prompt.get("questions") or []) if isinstance(q, dict) and q.get("text")]
    if not questions:
        return ""
    parts = ['<h2>讲一遍（复述）</h2><div class="card">']
    if flash == "saved":
        parts.append('<div class="saved">记下了。想改就改完再交一次，覆盖上一版。</div>')
    elif flash == "empty":
        parts.append('<div class="note">这次什么都没写，所以什么都没存。</div>')
    elif existing:
        parts.append(
            f'<div class="note">你已经在 {_esc(str(existing.get("updated_at") or "")[:16].replace("T", " "))}'
            " 交过一版。改完再交一次就覆盖它。</div>"
        )
    parts.append('<div class="note">念出来或打出来都行：桌面上按 Win+H 用系统语音输入，'
                 '手机上用输入法空格键旁边那个麦克风。</div>')
    for question in questions:
        parts.append(f'<div class="q">{_esc(question["text"])}</div>')

    body = _esc(str((existing or {}).get("text") or ""))
    if action:
        parts.append(f'<form method="post" action="{_esc(action)}">')
        parts.append(f'<textarea name="text">{body}</textarea>')
        parts.append('<div class="submit-row"><button type="submit">交上去</button>'
                     '<span class="note">只保存你写的话，不打分，也不影响掌握度。</span></div>')
        parts.append("</form>")
    else:
        parts.append(f'<textarea placeholder="在这里写。写完把这段文字发回给我。">{body}</textarea>')
        parts.append('<div class="note">这一步没有自动判分——它要的是你的话，不是分数。</div>')
    parts.append("</div>")
    return "".join(parts)


def render_html(report: dict, *, task_title: str = "", task_id: str = "",
                task: dict | None = None, catalog_path: str | None = None,
                recall_action: str | None = None, recall: dict | None = None,
                recall_flash: str | None = None, nav: str | None = None) -> str:
    """报告 dict → 完整 HTML 字符串。**不读磁盘、不联网**，纯函数好测。

    三个可选参数只为复述那一格服务（B-58）：`recall_action` 给了就把输入框包进表单，
    `recall` 是他上次讲过的那版（预填、并说明可以改），`recall_flash` 是刚交完的回执
    （`saved` = 收下了 / `empty` = 什么都没写，所以什么都没存）。
    不给这三个参数时，输出与"导出成 .html 自己看"那条路完全一致。

    `nav` 是服务端那一路的页头导航（B-87）。**默认不给**：离线导出的单文件没有"做题/复习"
    可跳——那几页在导出形态里根本不存在，摆一个点了 404 的链接比没有更糟。
    """
    submission = report.get("submission") or {}
    tid = task_id or str(submission.get("task_id") or "")
    title = task_title or "这次提交的诊断报告"
    # 提交时间（简报 L0 要求）：只取到分钟，时区保留原样不猜
    evaluated = str(submission.get("evaluated_at") or "").strip()
    when = f" · {_esc(evaluated[:16].replace('T', ' '))}" if evaluated else ""

    parts = [
        "<!DOCTYPE html>",
        '<html lang="zh-CN"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{_esc(title)}</title>",
        # 版心走令牌：报告页比做题页宽（1080），但仍是单栏——
        # 双栏会让"期望 vs 实际"从面贴面变成上下堆叠，那是 L2 要守的东西。
        f"<style>{_CSS}main{{--measure:1080px;}}</style>",
        # `nav` 是服务端那一路的左侧栏（`ui.sidebar` 的 `<aside>`）。
        # 给它就套外壳；不给（离线导出 / 助教按 id 抽查）就还是裸 `<main>`——
        # 那两种形态里"做题 / 复习"这几页根本不存在，摆上去是三个 404。
        "</head><body>" + (f'<div class="shell">{nav}' if nav else "") + "<main>",
        f"<h1>{_esc(title)}</h1>",
        f'<p class="sub">题目 <code>{_esc(tid)}</code> 的诊断结果 · 这份文件可以离线打开{when}</p>',
        # 2026-12-16 人拍：把承诺收窄到能证的范围——只判调用序列与产物，不声称
        # 能判断「有没有看返回再调整」（那件事从已采集的数据里看不出来）。
        '<p class="note">这一页判的是你实际发出去的调用序列与写出的产物。</p>',
        _source_line(submission),
        _score_block(report),
        _verification_block(report),
        _annotation_block(report),
        _all_pass_block(report),
        _grouped_assertions(report),
    ]
    parts.append(_skill_block(report))
    parts.append(_no_skill_block(report))
    parts.append(_trace_block(report))
    if task is not None:
        parts.append(_training_block(report, task, catalog_path))
        parts.append(_recall_block(report, task, action=recall_action,
                                   existing=recall, flash=recall_flash))
    # 脚注是**承诺**，不是装饰：离线导出的文件确实什么都不传；服务端这一页会把他写的
    # 那几句话交给服务器。同一句话覆盖两种形态，就是在服务端那一页上撒谎。
    if recall_action:
        privacy = "只有你在复述框里写的话会交回服务器（存原文、不打分），其它一概不上传。"
    else:
        privacy = "页面不联网，也不会上传任何东西。"
    parts.append(
        '<p class="foot">这不是成绩单：它只说明这一次提交里哪些要求没满足、下一步可以先改什么。'
        f"{privacy}"
        f"{_scoring_note(report)}</p>"
    )
    parts.append("</main>" + ("</div>" if nav else "") + "</body></html>")
    return "\n".join(parts)


def _source_line(submission: dict) -> str:
    """报告页的来源行（2026-12-16 人拍）：自报入口明说未对账，托管账本如实标。

    旧报告没有 `provenance` 字段时按 self_report 保守标注——宁可多提醒一次
    「平台没核对过调用记录」，也不能把自报记录说成平台账本。
    """
    if str(submission.get("provenance") or "") == "session_ledger":
        return '<p class="note">来源：平台账本（每次工具调用由服务端记录）。</p>'
    return ('<p class="note">来源：自报（未对账）——调用记录由提交方提供，'
            '平台没有逐条核对过。</p>')


def _scoring_note(report: dict) -> str:
    """页脚带上判分规则版本。

    学生在两种时刻需要它：一是**同一份提交在规则改前改后拿到两个分数**，他要能看出
    这不是他退步了；二是老师/助教核对时要知道"这条分数是按哪一版算的"。
    老报告没有这个字段就什么都不显示——不写"未知版本"这种占位话。
    """
    version = str(report.get("scoring_version") or "").strip()
    if not version:
        return ""
    return f" 这一份按 {_esc(version)} 版判分规则计算。"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="诊断报告 → 自包含 HTML（B-48）")
    parser.add_argument("--report", required=True, help="报告 JSON 路径")
    parser.add_argument("--out", required=True, help="输出的 .html 路径")
    parser.add_argument("--task", help="任务 YAML 或 task_id；给了就带出标题、训练单与复述题")
    parser.add_argument("--catalog", help="任务目录（默认仓库的 tasks/）")
    args = parser.parse_args(argv)

    path = Path(args.report)
    if not path.is_file():
        print(f"找不到报告：{path}", flush=True)
        return 2
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        print(f"{path} 不是合法 JSON（{exc}）", flush=True)
        return 2
    if not isinstance(report, dict):
        print(f"{path} 顶层应是对象，实际 {type(report).__name__}", flush=True)
        return 2

    task: dict | None = None
    task_title = ""
    if args.task:
        from .diagnosis_report import load_task
        from .lab import DEFAULT_CATALOG, resolve_task_file

        task = load_task(resolve_task_file(args.task, args.catalog or DEFAULT_CATALOG))
        task_title = str(task.get("title") or "")

    out = Path(args.out)
    out.write_text(
        render_html(report, task_title=task_title, task=task, catalog_path=args.catalog),
        encoding="utf-8",
    )
    print(f"已写出 {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
