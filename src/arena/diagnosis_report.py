"""诊断报告 DTO 的组装器（评测层出口，见 docs/diagnosis-report-schema.md）。

设计原则（四条，都是踩过的坑换来的）：
1. **只装可判定的观测，不装推断**：复习建议、掌握度都在状态层产生，进了报告就是两套口径。
2. **契约自解释**：报告自带 attribution_policy 与 denominator_policy，状态层不必回读 YAML 才知道怎么算。
3. **宁可报错也不静默降级**：A2E 的教训是「读不到 trace 就静默给满分」，所以 trace 不可用时强制
   把轨迹断言改写成 unscored，reasons 写进 trace_audit；任何不自洽直接抛 ReportError，不产出报告。
4. **门禁只管分数，不管观测**：gate 失败时 credit 断言照常判定并记录（诊断信息不因 0 分而丢弃），
   只是不计入分数。反过来，若 gate 失败就把 credit 全标 blocked，等于用评分逻辑吞掉诊断数据。

两段式计分（P6 拍板）：
    rubric_gate    R1 交产物 / R5 正常退出    —— 不计分，任一门禁 fail ⇒ disqualified，ratio=0
    rubric_credit  R2 / R3 / R4              —— 分母恒为 credit 权重之和（本任务 4）

调用关系：执行器（S3）逐条跑断言拿到 assertion_results -> build_report() 组装 -> validate_report() 过 schema。
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import jsonschema
import yaml

try:  # 作为包被 import
    from . import error_notes
except ImportError:  # 作为独立脚本运行（python src/arena/diagnosis_report.py）
    import error_notes  # type: ignore[no-redef]

STATES = ("pass", "fail", "blocked", "unscored")
GATE, CREDIT = "gate", "credit"
TRACE_TYPE_PREFIX = "trace_"
REPORT_VERSION = "v2"
# 判分规则版本（B-52）。**任何影响分数或断言状态的东西改了都要升它**：rubric 权重、
# 门禁口径、状态判定、错误模式映射、分母策略。不升的后果不是"少个字段"，是
# 「同一份 trace 在改前改后判出两个分数，而库里两份记录长得一模一样」，事后无法解释。
# 与 `task_git_hash`（题目版本）是两件事：题目没动、规则动了，也要能看出来。
SCORING_VERSION = "2026-12-19.1"   # fix-006：漏做回拉复核改由 R6 判 fail；R4 退回纯参数合规
# 判据指纹的算法版本（B-04e）。换定义必须升这个串——否则"改了归一化规则"和
# "改了判据"在库里长得一模一样，历史指纹会集体失真且无从发现。
FINGERPRINT_VERSION = "rubric-fp-v1"
# 单条规则指纹的算法版本（B-04g）。**与整份指纹各升各的**：两者的失效模式不同，
# 绑在一个串上会让"只改了单条算法"看起来像"判据整体变了"。
RULE_FINGERPRINT_VERSION = "rubric-rule-fp-v1"
DENOMINATOR_POLICY = "fixed_at_credit_total_weight"
# TD-034 (C)：评分策略声明必须与 builder 硬编码一致，见 _check_scoring_policy()。
# 只锁影响分数的 5 组；score.formula 与 gate.source / credit.source 是纯说明字段，不参与判定。
GATE_DISQUALIFIED_IF = "any_gate_failed"
GATE_DISQUALIFY_RATIO = 0
GATE_ON_UNSCORED = "do_not_disqualify"
CREDIT_CONTRIBUTION = {"pass": "weight", "fail": 0, "blocked": 0, "unscored": 0}
# 报告层强制改写产生的错误模式（2026-12-16 人拍，见 docs/grading-attack-report.md）。
# 不写进任务 YAML：往母本 rubric 里加一条要抬 6 个母本 + 33 个任务的 task_version
# 与规则指纹，而这条口径对所有 R2 一致、与题目数据无关，放报告层单点生效。
GROUNDED_PATTERN = "ungrounded_answer"
REPORT_LAYER_PATTERNS = frozenset({GROUNDED_PATTERN})

# 判定可信度分层（2026-12-16 外部裁判结论后的「最该先做的一件事」）：
# 分数只回答「产物对不对」（score.ratio，一个字不动），`verification` 回答
# 「这份判定可不可信、能不能拿去做通过/掌握度的依据」。两者必须分开：
#   已核验 = 平台账本 + 时序无矛盾（可计入掌握度；是否「通过」另看 score.ratio 是否满分）；
#   参考结果 = 自报未对账 / 时序矛盾 / 轨迹与故障位不符（分数照算，但不计入掌握度、不算通过）；
#   证据不足 = 本次根本没评上或不算数（作废 / 缺过程 / 没取到证据）。
VERIFICATION_LEVELS = ("verified", "reference", "insufficient")
VERIFIED, REFERENCE, INSUFFICIENT = VERIFICATION_LEVELS
VERIFICATION_LABELS = {
    VERIFIED: "已核验判定",
    REFERENCE: "参考结果",
    INSUFFICIENT: "证据不足",
}
# 触发「参考结果」的过程标注（与 _process_annotations 的 code 一一对应）。
REFERENCE_ANNOTATIONS = frozenset({"report_written_before_fetch", "trace_contradicts_fault"})
VERIFICATION_REASON_TEXT = {
    "self_reported_trace": "调用记录是提交方自己报的，平台没有逐条核对过",
    "report_written_before_fetch": "调用记录里，写产物发生在第一次成功取数之前",
    "trace_contradicts_fault": "调用记录与题目声明的运行环境对不上（该失败的位置没有失败）",
    "task_version_mismatch": "提交针对的任务版本与当前不一致，本次不算数",
    "process_missing": "题目要求提交过程，这次没有收到过程记录",
    "evidence_unreachable": "平台没取到任何证据，这次没有评上",
}

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT / "docs" / "diagnosis-report.schema.json"
VOCAB_PATH = ROOT / "docs" / "error-patterns-v0.yaml"
TAXONOMY_PATH = ROOT / "docs" / "skill-taxonomy-v0.yaml"


class ReportError(ValueError):
    """报告不自洽——必须停下来修，不允许产出一份"看起来像报告"的坏数据。"""


# 变体继承（B-05；采纳项见 review-response-v1.md 第 1 节第 3 行「基础任务 + 补丁」）
#
# 10 个任务各写完整 YAML，重复配置会超过一半，而且改一处口径要改十处、漏一处就漂移。
# 所以变体只写**差异**：`base_task: dbg-001-order-report` + 要改的字段，加载时深合并。
#
# 合并规则只有三条，都能一眼说清（规则越"聪明"，越没人敢用）：
#   1. 字典：递归合并。子文件写了的键覆盖，没写的继承。
#   2. rubric_gate / rubric_credit（键是 `id`）、tools（键是 `name`）：**按键合并**——
#      子文件只写要改的那一条断言/工具，其余从母本继承。出现母本没有的 id ⇒ 报错，
#      不让一个拼错的 id 静默变成"新增了一条断言"。
#   3. 其余列表（如 `test_inputs.orders_fixture`）：**整体替换**。测试数据不做元素级合并——
#      两份数据按下标混起来，期望值就对不上了，而且没人能一眼看出结果是什么。
#   4. `tools_append` / `rubric_credit_append`：**只能新增**，不能改已有条目
#      （2026-11-29 / B-24；2026-12-19 补 rubric_credit_append）。
#      规则 2 原来的报错写着"要新增就整份替换这个列表"，但 `tools` / `rubric_credit`
#      在 `_ID_MERGE_KEYS` 里、按键合并是无条件的——那句话根本做不到。变体想给骨架
#      加一个工具（定位题加"回拉复核"通道）时无路可走，只好去新建骨架；2026-12-19
#      fix-006 要为漏做复核补一条专门的断言 R6_confirm_before_report，同理不能改母本
#      （母本 6 道题里只有它声明了复核步）。所以两个入口都做成显式的、只能加不能改：
#      名字与已有条目重复即报错（拼错名字仍会在原列表里报错，不会静默变成新增）。
_ID_MERGE_KEYS = {"rubric_gate": "id", "rubric_credit": "id", "tools": "name"}
_APPEND_KEYS = {"tools_append": "tools", "rubric_credit_append": "rubric_credit"}


def _find_task_file(task_id: str, folder: Path) -> Path:
    """按 task_id 找同目录下的任务文件（先按同名约定，再退化为扫目录）。"""
    direct = folder / f"{task_id}.yaml"
    if direct.exists():
        got = yaml.safe_load(direct.read_text(encoding="utf-8")).get("task_id")
        if got != task_id:
            raise ReportError(
                f"{direct.name} 的文件名暗示 task_id={task_id}，但文件里写的是 {got!r}"
                "——两者不一致时按谁走都会有歧义"
            )
        return direct
    for cand in sorted(folder.glob("*.yaml")):
        if yaml.safe_load(cand.read_text(encoding="utf-8")).get("task_id") == task_id:
            return cand
    raise ReportError(f"base_task={task_id} 在 {folder} 下找不到")


def _merge_by_id(base_list: list, patch_list: list, id_key: str, trail: str) -> list:
    index = {item[id_key]: i for i, item in enumerate(base_list) if isinstance(item, dict) and id_key in item}
    out = copy.deepcopy(base_list)
    for item in patch_list:
        if not isinstance(item, dict) or id_key not in item:
            raise ReportError(f"{trail} 的补丁项必须带 {id_key}，否则无法判断它在改哪一条：{item!r}")
        key = item[id_key]
        if key not in index:
            if id_key == "name":
                hint = "要新增工具请写 tools_append（只能加、不能改）"
            elif trail.endswith("rubric_credit"):
                hint = "要新增积分断言请写 rubric_credit_append（只能加、不能改）"
            else:
                hint = "这条只能改、不能新增"
            raise ReportError(
                f"{trail} 里没有 {id_key}={key}。补丁只改已有条目——{hint}；"
                "也先确认一下是不是拼错了"
            )
        i = index[key]
        out[i] = _merge_dict(out[i], item, f"{trail}[{key}]")
    return out


def _merge_dict(base: dict, patch: dict, trail: str) -> dict:
    out = dict(base)
    for key, val in patch.items():
        if key in _APPEND_KEYS:
            continue                      # 下一段单独处理：它只新增，不参与合并
        here = f"{trail}.{key}" if trail else str(key)
        if key in out and isinstance(out[key], dict) and isinstance(val, dict):
            out[key] = _merge_dict(out[key], val, here)
        elif key in _ID_MERGE_KEYS and isinstance(out.get(key), list) and isinstance(val, list):
            out[key] = _merge_by_id(out[key], val, _ID_MERGE_KEYS[key], here)
        else:
            out[key] = copy.deepcopy(val)
    for key, target in _APPEND_KEYS.items():
        if key not in patch:
            continue
        items = patch[key]
        if not isinstance(items, list):
            raise ReportError(f"{trail}.{key} 必须是列表（只新增，不合并）")
        id_key = _ID_MERGE_KEYS[target]
        have = {t.get(id_key) for t in (out.get(target) or []) if isinstance(t, dict)}
        for item in items:
            name = item.get(id_key) if isinstance(item, dict) else None
            if not isinstance(name, str) or not name:
                raise ReportError(f"{trail}.{key} 的每一项都必须带 {id_key}：{item!r}")
            if name in have:
                raise ReportError(
                    f"{trail}.{key} 想新增 {id_key}={name}，但 {target} 里已经有它——"
                    f"改已有条目请写进 {target}（按 id 合并），别写进 {key}"
                )
            out.setdefault(target, []).append(copy.deepcopy(item))
            have.add(name)
    return out


def load_task(path: str | Path, *, _chain: tuple[Path, ...] = ()) -> dict:
    """读任务 YAML；带 `base_task` 时先加载母本再深合并（见上方三条规则）。

    `_chain` 只为检测循环继承（A 继承 B、B 又继承 A），外部调用不要传。
    """
    p = Path(path).resolve()
    raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ReportError(f"{p.name} 不是一个 YAML 映射（顶层写成了 {type(raw).__name__}）")
    base_id = raw.get("base_task")
    if not base_id:
        return raw
    if p in _chain:
        raise ReportError(f"变体继承成环：{' -> '.join(x.name for x in (*_chain, p))}")
    base = load_task(_find_task_file(str(base_id), p.parent), _chain=(*_chain, p))
    if base.get("task_id") == raw.get("task_id"):
        raise ReportError(
            f"{p.name} 的 task_id 与母本相同（{raw.get('task_id')}）——"
            "注册表按 task_id 索引，同 id 会互相覆盖"
        )
    patch = {k: v for k, v in raw.items() if k != "base_task"}
    merged = _merge_dict(base, patch, "")
    merged["base_task"] = base_id          # 保留来源，便于审计"这个变体继承了谁"
    if "rubric_credit_append" in patch:
        # 追加进 credit 的断言会改变权重和；变体不许重申整个 `scoring:` 骨架块
        # （`authoring` 与 `test_task_variants` 都会红），所以这里按实际权重把派生的
        # total_weight 重新算一遍（其余评分口径仍继承母本，见 test_scoring_and_execution_blocks_agree）。
        credit = ((merged.get("scoring") or {}).get("score") or {}).get("credit")
        if isinstance(credit, dict):
            credit["total_weight"] = sum(
                r.get("weight", 0) for r in (merged.get("rubric_credit") or [])
                if isinstance(r, dict)
            )
    return merged


def load_vocabulary(path: str | Path = VOCAB_PATH) -> set[str]:
    return {p["pattern_id"] for p in yaml.safe_load(Path(path).read_text(encoding="utf-8"))["patterns"]}


def load_pattern_skills(path: str | Path = VOCAB_PATH) -> dict[str, tuple[str, ...]]:
    """`pattern_id -> mapped_skill_ids`（B-06 / ROADMAP R-2）。

    词表里 `mapped_skill_ids` 自第 6 轮评审起就写好了，但 `src/` 长期没有消费者：
    报告里的 `skill_gaps` 走的是断言自带的 `skill_id`（能一对一，不能一对多）。
    本函数把词表变成代码可查的映射，供 `build_report()` 在断言**未声明** skill_id 时兜底。
    """
    out: dict[str, tuple[str, ...]] = {}
    for pattern in yaml.safe_load(Path(path).read_text(encoding="utf-8"))["patterns"]:
        out[pattern["pattern_id"]] = tuple(pattern.get("mapped_skill_ids") or ())
    return out


def load_pattern_labels(path: str | Path = VOCAB_PATH) -> dict[str, str]:
    """`pattern_id -> 中文 label`。词表头写明「label：中文展示名，可改」，可改的前提是只此一份。"""
    out: dict[str, str] = {}
    for pattern in yaml.safe_load(Path(path).read_text(encoding="utf-8"))["patterns"]:
        label = (pattern.get("label") or "").strip()
        if not label:
            raise ReportError(f"错误模式 {pattern['pattern_id']} 在词表里没有 label，界面会只能显示机器码")
        out[pattern["pattern_id"]] = label
    return out


def load_skill_labels(path: str | Path = TAXONOMY_PATH) -> dict[str, str]:
    """`skill_id -> 中文 name`。技能词表用 `name` 而不是 `label`，字段名不同但语义相同。"""
    out: dict[str, str] = {}
    for skill in yaml.safe_load(Path(path).read_text(encoding="utf-8"))["skills"]:
        name = (skill.get("name") or "").strip()
        if not name:
            raise ReportError(f"技能 {skill['skill_id']} 在词表里没有 name，界面会只能显示机器码")
        out[skill["skill_id"]] = name
    return out


def _display_labels(
    skill_ids: set[str],
    pattern_ids: set[str],
    skill_labels: dict[str, str] | None = None,
    pattern_labels: dict[str, str] | None = None,
    field_ids: set[str] | None = None,
) -> dict[str, dict[str, str]]:
    """把本报告实际用到的 id 翻成中文，随报告一起下发。

    为什么放在报告里而不是让前端读词表：前端读词表就意味着前端要带一份 YAML 解析器和
    「词表在哪」的知识；一旦词表改路径或改字段，坏的不是一处而是各处。让产的这一侧翻一次，
    消费侧就永远只有"读字符串"一个动作。

    只翻**用到的** id，不整本下发：报告是逐份归档的，塞进全量词表会让历史报告看起来像
    「当时就有这些标签」，而实际新增标签的时间点会被抹掉。
    """
    skill_labels = load_skill_labels() if skill_labels is None else skill_labels
    pattern_labels = load_pattern_labels() if pattern_labels is None else pattern_labels

    missing_skills = sorted(skill_ids - set(skill_labels))
    if missing_skills:
        raise ReportError(
            f"技能 {missing_skills} 出现在缺口里，但 {TAXONOMY_PATH.name} 里没有对应的 name"
        )
    missing_patterns = sorted(pattern_ids - set(pattern_labels))
    if missing_patterns:
        raise ReportError(
            f"错误模式 {missing_patterns} 出现在断言里，但 {VOCAB_PATH.name} 里没有对应的 label"
        )
    out = {
        "skills": {k: skill_labels[k] for k in sorted(skill_ids)},
        "patterns": {k: pattern_labels[k] for k in sorted(pattern_ids)},
    }
    # 报告字段名（valid_count / offending_line …）的中文叫法，同理下发：
    # Android 侧原先自己带了一份 fieldLabel 映射表，与 error_notes.FIELD_LABELS
    # 是第二处真相源。键集合 = 本份报告 diffs 里出现的字段（没出现的不下发）。
    if field_ids:
        unknown = sorted(set(field_ids) - set(error_notes.FIELD_LABELS))
        if unknown:
            raise ReportError(
                f"字段 {unknown} 出现在差异里，但 error_notes.FIELD_LABELS 里没有中文叫法"
            )
        out["fields"] = {k: error_notes.FIELD_LABELS[k] for k in sorted(field_ids)}
    return out


def _clean_number(value: float) -> int | float:
    """整数值收成 int：报告是给人看的，别让 1 变 1.0，也免掉逐字比对时的浮点噪声。"""
    value = round(float(value), 6)
    return int(value) if value == int(value) else value


def _split_weight(weight: int | float, n: int) -> int | float:
    return _clean_number(weight / n) if n else weight


def _attribute(
    assertion: dict, pattern_skills: dict[str, tuple[str, ...]]
) -> tuple[list[str], str]:
    """一条失败断言 -> (归因到的技能列表, 归因来源)。

    来源只有两种，且**互斥**：`assertion`（断言自己声明了 skill_id）/
    `mapping`（没声明，靠词表兜底）。断言声明了就不查词表 —— 这是 Q10=A 的边界，
    否则「按 spec.skill_id 归因」就变成了「按词表归因」（TD-001 未销项）。

    词表里查不到该 pattern 时**报错**而不是返回空：返回空会把兜底悄悄变成
    "这条失败没有技能归属"，映射表失效却没有任何报错，正是 TD-001 想避免的那类静默。
    """
    declared = assertion.get("skill_id")
    if declared:
        return [declared], "assertion"
    mapped: list[str] = []
    for code in assertion["error_patterns"]:
        if code not in pattern_skills:
            raise ReportError(
                f"{assertion['id']}: 错误模式 {code} 不在归因映射里——兜底归因会静默失效，拒绝产出报告"
            )
        for skill_id in pattern_skills[code]:
            if skill_id not in mapped:
                mapped.append(skill_id)
    return mapped, "mapping"


def load_schema(path: str | Path = SCHEMA_PATH) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def validate_report(report: dict, schema: dict | None = None) -> None:
    """过 JSON Schema。schema 只管结构；语义不自洽由 build_report 内的断言负责。"""
    schema = schema or load_schema()
    try:
        jsonschema.Draft202012Validator(schema).validate(report)
    except jsonschema.ValidationError as exc:
        raise ReportError(f"报告不符合 schema：{exc.message}（路径 {'/'.join(map(str, exc.path))}）") from exc


# ---------------------------------------------------------------------------
# rubric 分层
# ---------------------------------------------------------------------------


def _policy_value_matches(value: Any, want: Any) -> bool:
    """严格比较：0 与 False 不能混过对账（bool 是 int 子类，== 会漏）。"""
    if isinstance(want, dict):
        return (
            isinstance(value, dict)
            and set(value) == set(want)
            and all(_policy_value_matches(value[k], want[k]) for k in want)
        )
    return type(value) is type(want) and value == want


def _check_scoring_policy(task: dict) -> None:
    """TD-034 (C)：YAML 评分策略声明 vs builder 硬编码，逐项对账，不一致即拒绝。

    放在 rubric_layers 这道公共门：执行器、CLI、未来的 API 都必经，改了 YAML 不改
    builder 会立刻得到可读错误，不会悄悄漂移。builder 对应实现见 build_report()：
    disqualified = bool(disqualifying)、不合格 ratio 固定 0、gate unscored 不拦、
    credit_total = sum(weight)、分子只累加 state == "pass"。
    本函数不改任何分数；不读 formula 与两个 source（纯说明字段，锁了误报高，见 §38.5）。
    """
    score = (task.get("scoring") or {}).get("score") or {}
    gate_cfg = score.get("gate") or {}
    credit_cfg = score.get("credit") or {}
    expected = (
        ("scoring.score.gate.disqualified_if", gate_cfg.get("disqualified_if"), GATE_DISQUALIFIED_IF),
        ("scoring.score.gate.disqualify_ratio", gate_cfg.get("disqualify_ratio"), GATE_DISQUALIFY_RATIO),
        ("scoring.score.gate.on_unscored", gate_cfg.get("on_unscored"), GATE_ON_UNSCORED),
        ("scoring.score.credit.denominator", credit_cfg.get("denominator"), DENOMINATOR_POLICY),
        ("scoring.score.credit.contribution", credit_cfg.get("contribution"), CREDIT_CONTRIBUTION),
    )
    drift = [
        f"{path}={value!r}（builder 固定为 {want!r}）"
        for path, value, want in expected
        if not _policy_value_matches(value, want)
    ]
    if drift:
        raise ReportError(
            "YAML 评分策略与 builder 硬编码不一致：" + "；".join(drift)
            + "——改评分规则须同步改 builder 与本节常量（见 review-response-v1.md §38）"
        )


def _check_rubric_item_shapes(task: dict) -> None:
    """TD-033 第 4 子项：rubric 条目必须是映射，坏条目在加载期给可读错误。

    抽成公共函数：执行路径与后续可能接入的生成路径共用同一份判据，
    避免把形状规则复制成第二真相源（round-39 / §41 同源口径）。
    """
    for layer in (GATE, CREDIT):
        rows = list(task.get(f"rubric_{layer}") or [])
        for idx, row in enumerate(rows, 1):
            if not isinstance(row, dict):
                raise ReportError(
                    f"rubric_{layer} 第 {idx} 条断言不是映射"
                    f"（实际 {type(row).__name__}: {row!r}）：条目必须是含 id / type / depends_on 的对象"
                )


def _check_dependency_order(gate: list[dict], credit: list[dict]) -> None:
    """TD-035 ② 案 A：被依赖项必须在全局 gate+credit 序列里排在引用方之前。

    契约依据（仓内）：docs/diagnosis-report-schema.md「先 gate 后 credit，与执行顺序一致」、
    trace_pipeline.py「gate 在前，R1 一定先于 R2 算出」、review-response-v1.md §6.2
    「断言数组顺序 = 执行顺序」。执行器按数组顺序累积 dependency_results，后置断言
    尚未算出，会出现报告层 ratio=1.0 与执行器 blocked 结论相反；本校验在唯一配置入口
    挡住非法配置（见 review-response-v1.md §44 / §46）。

    边界：① 引用不存在 / 自依赖 / 类型不支持由 Step1 先报，未知 dep 在此跳过，
    不抢错误优先级；② 只做 index 比较，环检查由 tests/test_task_yaml.py 静态负责，
    不在此重复实现（§45.4 同源口径）。
    """
    order = [r["id"] for r in gate + credit]
    position = {rid: i for i, rid in enumerate(order, 1)}
    for idx, r in enumerate(gate + credit, 1):
        for dep in r["depends_on"]:
            at = position.get(dep)
            if at is None:
                continue  # Step1 已报「引用不存在」
            if at >= idx:
                raise ReportError(
                    f"{r['id']}: depends_on 引用了后置断言 {dep!r}"
                    f"（全局 gate+credit 顺序：{r['id']} 第 {idx} 条，{dep} 第 {at} 条）"
                    "——执行器按数组顺序执行，被依赖项必须先算出"
                )


def rubric_layers(task: dict) -> tuple[list[dict], list[dict]]:
    """取出 (gate, credit) 两个断言数组，并校验分层本身成立。

    分层校验放在这里而不是测试里：任何调用方（执行器、脚本、未来的 API）都过这道门，
    不会出现"测试过了但线上用了旧结构"。
    """
    if "rubric" in task:
        raise ReportError("任务仍用单数组 rubric：已改为 rubric_gate + rubric_credit（见 review-response-v1.md §6）")

    gate = list(task.get("rubric_gate") or [])
    credit = list(task.get("rubric_credit") or [])
    if not gate:
        raise ReportError("rubric_gate 为空：没有门禁的提交无从判断任务是否完成")
    if not credit:
        raise ReportError("rubric_credit 为空：没有积分断言的分数恒为 0，评分无意义")

    _check_rubric_item_shapes(task)
    gate_ids = [r["id"] for r in gate]
    credit_ids = [r["id"] for r in credit]
    dup = set(gate_ids) & set(credit_ids)
    if dup:
        raise ReportError(f"断言同时出现在 gate 与 credit：{sorted(dup)}（一条断言只能属于一层）")
    for layer, ids in ((GATE, gate_ids), (CREDIT, credit_ids)):
        repeated = sorted({i for i in ids if ids.count(i) > 1})
        if repeated:
            raise ReportError(f"{layer} 层断言 id 重复：{repeated}（同一层内 id 必须唯一）")

    known = set(gate_ids) | set(credit_ids)
    for r in gate + credit:
        if "depends_on" not in r:
            raise ReportError(f"{r['id']}: 缺 depends_on（无依赖也要写 []）")
        deps = r["depends_on"]
        if not isinstance(deps, list) or any(not isinstance(d, str) or not d for d in deps):
            raise ReportError(f"{r['id']}: depends_on 必须是非空字符串数组（当前 {deps!r}）")
        for dep in deps:
            if dep == r["id"]:
                raise ReportError(f"{r['id']}: depends_on 自依赖")
            if dep not in known:
                raise ReportError(f"{r['id']}: depends_on 引用不存在的断言 {dep!r}")
        if deps and r["type"] != "json_field_equals":
            raise ReportError(
                f"{r['id']}: type={r['type']!r} 不支持 depends_on"
                "（当前只有 json_field_equals 执行依赖折叠）"
            )
    _check_dependency_order(gate, credit)
    for r in gate:
        if r.get("weight", 0) != 0:
            raise ReportError(f"{r['id']} 是门禁，不允许带权重 {r.get('weight')!r}——门禁不计分")
        if r.get("on_fail") != "disqualify":
            raise ReportError(f"{r['id']} 是门禁但 on_fail 不是 disqualify：门禁失败必须给出明确后果")
    for r in credit:
        if not isinstance(r.get("weight"), (int, float)) or r["weight"] <= 0:
            raise ReportError(f"{r['id']} 在 credit 层，权重必须为正数（当前 {r.get('weight')!r}）")
    _check_scoring_policy(task)
    return gate, credit


def rubric_fingerprint(task: dict) -> str:
    """判据指纹：把「这份任务现在按什么标准判」压成一个 sha256（B-04e）。

    **为什么需要它**：B-04d 的护栏要求「标准改完后批量回溯重算」，但报告里没有任何字段
    能回答「这份提交当时按哪版判据判的」。没有指纹，判据一改就只有两条路——全库重跑
    （成本 = 提交数 × 断言数），或凭记忆猜范围（漏掉的永远不会被重评）。

    **覆盖范围＝整个 gate + credit 数组，不做字段白名单**。理由是代价不对称：
      漏算一个字段 ⇒ 标准改了、指纹没变、这批提交永远不进重评范围 ⇒ **静默错误**；
      多算一个字段 ⇒ 只是多跑一次重评 ⇒ 浪费一点算力。
    归因字段（`skill_id` / `error_patterns` / `error_pattern_detection`）**必须算进去**：
    它们不动 `score.ratio`，但会改技能的掌握度 P（P 按技能聚合）。漏算等于认可
    "分数没变所以不用重评"——而这正好是 B-04d 要防的那种"改了标准却没回溯"。

    **唯一不计入的是 YAML 的 `#` 注释**：它不是数据，加载器根本不读，天然进不来。
    这不属于"我们决定忽略某个字段"，所以不需要额外的白名单来维护。

    **已知三处边界（都是假阳性，方向安全）**：
      - `weight: 2` 与 `weight: 2.0` 指纹不同（JSON 里 `2` ≠ `2.0`）；
      - 断言改名（`R2` → `R2b`）指纹不同，即使判分逻辑一字未动；
      - 键顺序 / 缩进 / 引号风格不影响（`sort_keys=True` 把等价写法归一）。

    **数组顺序敏感**：执行器按数组顺序执行，`depends_on` 也要求前置先算，
    所以调换两条断言的位置是有语义的改动，指纹必须跟着变。

    **不截断**：64 位十六进制全给。截一半省不下什么，却要多论证一遍碰撞概率。

    调 `rubric_layers()` 顺带把分层校验也过一遍——指纹只允许在**合法的 rubric** 上算，
    否则"给一个本身不成立的标准起了个名字"。
    """
    rubric_layers(task)   # 先在原任务上校验；下面只对「会随会话变化的字段」做静态化
    try:
        from . import session_variation as sv
    except ImportError:  # 作为独立脚本运行
        import session_variation as sv  # type: ignore[no-redef]

    gate, credit = rubric_layers(sv.fingerprint_basis(task))
    payload = json.dumps(
        {"version": FINGERPRINT_VERSION, GATE: gate, CREDIT: credit},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def rubric_rule_fingerprints(task: dict) -> dict[str, str]:
    """单条规则级别的判据指纹：`规则 id -> sha256`（B-04g）。

    **它回答的问题与 `rubric_fingerprint()` 不同，两者不能互相替代**：

    | 函数 | 回答 | 用途 |
    |---|---|---|
    | `rubric_fingerprint` | 这份任务**整体的**判据变了吗 | 决定"要不要重评"（范围） |
    | 本函数 | **哪一条**规则的判据变了 | 决定"重评之后谁真的受影响"（解释面） |

    为什么需要后者：整份指纹只能给出"这个任务所有提交都该重评"，而实际需要
    向学生解释的人，只是"当年那次判定真的用到了被改的那条规则"的那部分。拿整份
    指纹去设计交代方案，等于为一个还不知道多大的群体拍板（B-04g 的外部意见第 1 步）。

    **三条边界，都写成判据了**：
      - **规则换位置不会改单条指纹**（换位置只改整份指纹）。所以单条指纹**不能**
        拿来决定要不要重评——`depends_on` 的执行顺序、数组顺序都有语义。
      - **规则改名 = 一删一增**（id 进了 payload）。这是刻意的：改名后"这条规则还是不是
        原来那条"没有机器能回答，当新增处理比当同一体更安全（新增会被算进"影响不可排除"）。
      - **id 必须全局唯一**（gate 与 credit 之间也不许重名）。这一条由 `rubric_layers()`
        先把关（同层重复、跨层重复都抛），本函数不再重复校验——重名时"哪条规则变了"
        没有确定答案，而两处各写一遍校验只会让报错口径分叉。
        也刻意**不加 layer 前缀**糊过去：前缀会让两个消费方（报告里的断言、任务里的规则）
        各用一套键，对齐错误更难查。

    不做字段白名单，与整份指纹同一理由：漏算一个字段 ⇒ 规则改了但指纹没变 ⇒ 这批提交
    永远不会被解释；多算 ⇒ 多解释几个人。代价不对称。
    """
    rubric_layers(task)
    try:
        from . import session_variation as sv
    except ImportError:  # 作为独立脚本运行
        import session_variation as sv  # type: ignore[no-redef]

    gate, credit = rubric_layers(sv.fingerprint_basis(task))
    out: dict[str, str] = {}
    for layer, rules in ((GATE, gate), (CREDIT, credit)):
        for rule in rules:
            rid = rule.get("id")
            if not isinstance(rid, str) or not rid:
                raise ReportError(f"{layer} 里有规则缺 id，无法给它起指纹：{rule!r}")
            payload = json.dumps(
                {"version": RULE_FINGERPRINT_VERSION, "layer": layer, "rule": rule},
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            out[rid] = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return {rid: out[rid] for rid in sorted(out)}


def _check_result_consistency(rid: str, spec: dict, result: dict, vocab: set[str]) -> None:
    """单条断言的语义校验：状态与错误模式必须自洽，模式必须在 YAML 声明 + 词表登记范围内。"""
    state = result["state"]
    if state not in STATES:
        raise ReportError(f"{rid}: 非法状态 {state!r}")

    patterns = list(result.get("error_patterns") or [])
    declared = set(spec.get("error_patterns") or [])
    if str(rid).startswith("R2_"):
        declared |= REPORT_LAYER_PATTERNS

    if state == "fail":
        if not patterns:
            raise ReportError(f"{rid}: state=fail 但没有给出错误模式（诊断就断在这里）")
        unknown = set(patterns) - declared
        if unknown:
            raise ReportError(f"{rid}: 错误模式 {sorted(unknown)} 未在本断言 error_patterns 中声明")
        unregistered = set(patterns) - vocab
        if unregistered:
            raise ReportError(f"{rid}: 错误模式 {sorted(unregistered)} 未登记进 error-patterns 词表")
    elif patterns:
        raise ReportError(f"{rid}: state={state} 不允许产出错误模式（只有 fail 才有证据）")

    if state in ("blocked", "unscored") and not result.get("reason_code"):
        raise ReportError(f"{rid}: state={state} 必须给 reason_code，否则下游只能猜")


def _assertion_item(
    rid: str,
    spec: dict,
    layer: str,
    result: dict,
    trace_ok: bool,
    trace_audit: dict,
    results: dict,
    vocab: set[str],
) -> dict:
    """单条断言 -> 报告条目。trace 强制改写与依赖折叠都发生在这里。"""
    state = result["state"]
    error_patterns = list(result.get("error_patterns") or [])
    reason_code = result.get("reason_code")

    # 强制改写：trace 不可用时，轨迹类断言一律 unscored——不管调用方填了什么
    if not trace_ok and str(spec["type"]).startswith(TRACE_TYPE_PREFIX):
        state = "unscored"
        error_patterns = []
        reason_code = "trace_not_reported" if not trace_audit["reported"] else "trace_invalid"

    # 依赖折叠：前置断言未通过时，本断言只能是 blocked 或 pass
    if state == "blocked":
        deps = spec.get("depends_on") or []
        unsatisfied = [d for d in deps if results[d]["state"] != "pass"]
        if not unsatisfied:
            raise ReportError(f"{rid}: 标了 blocked，但前置 {deps} 全部通过——blocked 无依据")

    item = {
        "id": rid,
        "layer": layer,
        "type": spec["type"],
        "weight": spec.get("weight", 0) if layer == CREDIT else 0,
        "state": state,
        "skill_id": spec.get("skill_id"),
        "error_patterns": error_patterns,
        "evidence": result.get("evidence") or {"observed": None, "expected": None},
    }
    if reason_code:
        item["reason_code"] = reason_code
    if result.get("note"):
        item["note"] = result["note"]
    _check_result_consistency(rid, spec, item, vocab)
    return item


def _task_version_mismatch(task: dict, raw: dict) -> str | None:
    """TD-038：提交针对的任务版本与当前任务不一致时，返回作废原因码；一致或缺省返回 None。

    缺省不比对（向后兼容）：老客户端不带 task_version 时行为与改动前完全一致，
    五夹具因此保持原分数。这个"缺省即放过"是已知的宽松口，登记为 TD-038 的残留，
    M1 接 API 时改为必填后再收紧（见 review-response-v1.md §60）。
    """
    expected = task.get("task_version")
    submission = raw.get("submission") or {}
    got = submission.get("task_version")
    if not expected or not got:
        return None
    return None if str(got) == str(expected) else "task_version_mismatch"


def _process_fact(task: dict, raw: dict, trace_ok: bool) -> dict:
    """P2 / Q5-D1：这份提交「要不要过程」以及「有没有交」。

    `submitted` 的判据是「有可用的过程证据」：trace 通过结构校验，或提交里写了一段
    非空的 `process_note`（人拍板口径：「写了『不会/没思路』也算交了步骤」）。
    **不把「步骤」等同于「工具调用」** —— 一道题可能只要求写下思路，不要求调工具。

    题目类型由任务 YAML 的 `submission_requirements.requires_process` 决定，
    代码里不写第二份分类表；缺省 false（= 只交答案即可），保持既有任务行为不变。
    """
    cfg = task.get("submission_requirements") or {}
    required = bool(cfg.get("requires_process"))
    submission = raw.get("submission") or {}
    note = submission.get("process_note")
    declared = isinstance(note, str) and bool(note.strip())
    submitted = bool(trace_ok or declared)
    return {"required": required, "submitted": submitted,
            "missing": bool(required and not submitted)}


def suppression_reasons(report: dict) -> list[str]:
    """这份报告是否「本次不算数」，以及为什么（B-08 的第一个跨模块消费者）。

    `build_report()` 内部有一个局部量 `suppressed = disqualified or voided or missing_process`，
    它决定 `weighted_sum` / `ratio` 是否归零，但**没有作为字段写进报告**——
    于是下游（复习调度）要判断"这份提交算不算一次有效复习"，只能自己再把三项拼一遍。
    这个函数就是那个拼接处，放回唯一知道这三个分量含义的模块里，
    并**加测试锁住它与 `build_report` 内部口径一致**（改一处不改另一处会红）。

    **不等于** `report_attribution.counts_toward_mastery`：
    后者是「能力证据是否计入」，按现行 A 口径（门禁只管分数、不管观测），
    一份门禁不合格的提交仍然是 `True`（白卷能抬高 P 就是这条推出来的）。
    而这里问的是「本次算不算数」——门禁不合格、任务版本不一致、缺过程，三者都算"不算数"。
    两个问题不同，所以两个字段都得能读；混用会让"白卷抬高 P"与"白卷推进复习间隔"绑在一起。
    """
    score = report.get("score") or {}
    reasons: list[str] = []
    if score.get("disqualified"):
        reasons.append("disqualified")
    if score.get("voided"):
        reasons.append("voided")
    if (report.get("process_fact") or {}).get("missing"):
        reasons.append("process_missing")
    return reasons


def _report_attribution(policy: dict, by_state: dict, suppressed: bool) -> dict:
    """整份报告的归因开关（派生值）。

    存在两个理由：① 作废报告必须"不计能力短板"，而这句如果只写在 notes 文案里就
    没有执行者（用户要求：作废时不能只靠文案）；② 下游只读一个布尔，不必自己
    把 attribution_policy 与 by_state 再算一遍。

    它是 attribution_policy 的**派生汇总**，不是第二真相源：任何时刻都可由
    policy + by_state + suppressed 重算出来（测试锁住这一点）。

    `suppressed` = 本次报告不作为能力证据（作废 / 缺过程 / 门禁不合格之外的抑制条件）。
    """
    if suppressed:
        return {"counts_toward_mastery": False, "emit_error_patterns": False}
    return {
        "counts_toward_mastery": any(
            policy[s]["counts_toward_mastery"] and by_state[s] > 0 for s in STATES
        ),
        "emit_error_patterns": any(
            policy[s]["emit_error_patterns"] and by_state[s] > 0 for s in STATES
        ),
    }


# ---------------------------------------------------------------------------
# B-32 第 1 层：把「你实际调了哪几次」交给学习者
#
# 报告原本只给断言级结论（`R3 fail / no_retry`），学习者看不到自己发了哪些请求。
# 这是 B-26 / B-31 的另一面：**把「没看到」记成「不会」**——判分说他没重试，
# 他却不知道自己第二页到底返回了 500 还是返回了空。
#
# 一条刻意的边界：**不含返回体**。`result_summary` 里写的是「10 orders」「total=37」，
# 那正是这类题要学习者自己发现的答案（数据里几行无效、该不该重试）。给了它，
# 题目就从"发现异常"退化成"读一段字"。状态码留着——它回答的是请求成没成，
# 不是数据长什么样。
# ---------------------------------------------------------------------------

TRACE_VIEW_PARAM_CHARS = 120


def _short_param(value: Any, limit: int = TRACE_VIEW_PARAM_CHARS) -> Any:
    """长字符串截断，并如实标出原长。不静默丢字：学习者要能看出"这里被截了"。"""
    if isinstance(value, str) and len(value) > limit:
        return f"{value[:limit]}…(原 {len(value)} 字符)"
    return value


def trace_view_items(trace: dict | None) -> list[dict]:
    """trace → 逐次调用的可读序列（`call_index / name / params / status / http_status`）。

    条目字段是白名单取值，不是整条 copy：trace 里将来多一个字段（比如某天有人把
    `payload` 写进来），白名单能保证它不会顺着这份报告漏到学习者眼前。
    """
    if not isinstance(trace, dict):
        return []
    calls = trace.get("tool_calls")
    if not isinstance(calls, list):
        return []
    items: list[dict] = []
    for call in calls:
        if not isinstance(call, dict):
            continue
        params = call.get("params")
        item = {
            "call_index": call.get("call_index"),
            "name": call.get("name"),
            "params": (
                {k: _short_param(v) for k, v in params.items()}
                if isinstance(params, dict) else {}
            ),
            "status": call.get("status"),
        }
        if isinstance(call.get("http_status"), int):
            item["http_status"] = call["http_status"]
        items.append(item)
    return items


def _report_trace_view(trace: dict | None, trace_audit: dict) -> list[dict]:
    """报告里要不要带这段，取决于 trace 是否**结构合法**。

    不是合法 trace 就不带：半截序列会让人以为"我只调了这么几次"，
    而真实情况可能是编号乱序、参数类型不对——那种情况下缺省比残缺更诚实
    （`trace_audit.invalid_reasons` 已经写明原因）。
    """
    if not trace_audit.get("schema_valid"):
        return []
    return trace_view_items(trace)


def format_trace_view(items: list[dict]) -> str:
    """把序列排成给人看的表。空列表也给一行话，不留空白让人猜。"""
    if not items:
        return "（这次没有任何工具调用记录）"
    header = ("#", "工具", "参数", "状态")
    rows = []
    for it in items:
        params = it.get("params") or {}
        rendered = " ".join(f"{k}={params[k]}" for k in sorted(params))
        status = str(it.get("status") or "?")
        if it.get("http_status") is not None:
            status = f"{status} ({it['http_status']})"
        rows.append((str(it.get("call_index", "?")), str(it.get("name") or "?"),
                     rendered or "-", status))
    widths = [max(len(header[i]), *(len(r[i]) for r in rows)) for i in range(3)]
    lines = ["  ".join(header[i].ljust(widths[i]) for i in range(3)) + "  " + header[3]]
    lines.append("-" * (sum(widths) + 2 * len(widths) + len(header[3])))
    for r in rows:
        lines.append("  ".join(r[i].ljust(widths[i]) for i in range(3)) + "  " + r[3])
    return "\n".join(lines)



# ---------------------------------------------------------------------------
# 过程无据改判（2026-12-16 人拍）与过程标注
# ---------------------------------------------------------------------------
# 外部裁判 2026-12-13 第 3 条：测试只证明"程序按设计运行"，攻击样本实测 S1
# 「猜中答案、一次取数都不调」拿了 0.5（R2 权重 2 照给）。修法不是加门禁
# （门禁一失败就整份 0，会把"诚实只拉一页"的 0.25 一起清零），而是**在计分前
# 把 R2 改判 fail**：分母不动（仍为 credit 权重和），不新增权重，任务 YAML 一个字不改。


def _tool_sets(task: dict) -> tuple[set[str], set[str]]:
    """取数工具 vs 写产物工具。按 YAML 的 `mock` 字段分，不按名字硬编码：
    有 mock 的是可回放的数据/交互工具，没有的是产物写入（当前全库都是 write_report）。"""
    data: set[str] = set()
    writers: set[str] = set()
    for tool in task.get("tools") or []:
        if isinstance(tool, dict) and tool.get("name"):
            (data if "mock" in tool else writers).add(str(tool["name"]))
    return data, writers


def _trace_calls(raw: dict, trace_ok: bool) -> list[dict]:
    if not trace_ok:
        return []
    trace = raw.get("trace")
    calls = trace.get("tool_calls") if isinstance(trace, dict) else None
    return [c for c in calls if isinstance(c, dict)] if isinstance(calls, list) else []


def _call_order(call: dict, pos: int) -> int:
    """按 call_index 排序；缺失/非法（结构合法性已被前置校验挡掉）时退回数组位置。"""
    ci = call.get("call_index")
    if isinstance(ci, int) and not isinstance(ci, bool):
        return ci
    return 10 ** 9 + pos


def _first_success(calls: list[dict], names: set[str]) -> tuple[int, dict] | None:
    hits = [
        (_call_order(c, pos), c)
        for pos, c in enumerate(calls)
        if str(c.get("name")) in names and c.get("status") == "success"
    ]
    return min(hits, key=lambda pair: pair[0]) if hits else None


def _build_verification(submission: dict, annotations: list[dict], *,
                        insufficient_reason: str | None,
                        ratio: float = 0.0) -> dict:
    """判定可信度分层：把「产物对不对」与「这份判定可不可信」拆成两层。

    只读三样已存在的事实，不新增任何断言、不改任何分数：
      · `submission.provenance`（平台账本 / 自报；缺省按自报，保守口径）；
      · 过程标注里与证据可信度相关的两条（先写产物后取数 / 轨迹与故障位不符）；
      · 本次是否根本没评上或不算数（作废 / 缺过程 / 没取到证据）。

    `judgment_trusted` / `enters_mastery` 表示「这份判定可信、可计入掌握度」；
    `counts_as_pass` 表示「本题已通过」——判定可信且 score.ratio 满分。2026-12-20 外评：
    旧版把 `counts_as_pass` 当成「判定可信」的同义词（verified 恒为 true），
    与「尚未通过」并存时会被读成「也算通过」；现拆名，非满分 verified 时为 false。
    """
    source = "session_ledger" if str(submission.get("provenance") or "") == "session_ledger" \
        else "self_report"
    reasons: list[str] = []
    if insufficient_reason is not None:
        level = INSUFFICIENT
        reasons.append(insufficient_reason)
    else:
        if source != "session_ledger":
            reasons.append("self_reported_trace")
        for row in annotations:
            code = str(row.get("code") or "")
            if code in REFERENCE_ANNOTATIONS and code not in reasons:
                reasons.append(code)
        level = REFERENCE if reasons else VERIFIED
    label = VERIFICATION_LABELS[level]
    if level == VERIFIED:
        # 2026-12-20 外评：note 原来只说「已核验」，满分/未满分都写「也可算通过」，
        # 与同一页「有缺陷、没过 N 项」直接打架。已核验只说明来源可信，
        # 本题是否通过仍由 score.ratio 是否满分决定——两句话分开写。
        if float(ratio) >= 1.0:
            note = "来源可信，本题已通过。"
        else:
            note = "来源可信，可以计入掌握度，但本题尚未通过，原因是以下项目未满足。"
    elif level == REFERENCE:
        why = "；".join(VERIFICATION_REASON_TEXT.get(r, r) for r in reasons)
        note = f"{why}。分数只反映产物对不对，不计入掌握度，也不算通过。"
    else:
        why = VERIFICATION_REASON_TEXT.get(reasons[0], reasons[0])
        note = f"{why}。本次不形成判定，不计入掌握度，也不算通过。"
    trusted = level == VERIFIED
    return {
        "level": level,
        "label": label,
        "source": source,
        "reasons": reasons,
        "judgment_trusted": trusted,
        "enters_mastery": trusted,
        "counts_as_pass": trusted and float(ratio) >= 1.0,
        "note": note,
    }


def _apply_grounding_rewrite(assertions: list[dict], by_id_spec: dict[str, dict],
                             task: dict, raw: dict, trace_ok: bool,
                             vocab: set[str]) -> None:
    """R2 判 pass、但过程侧「无据」时改判 fail（不碰门禁、不动分母）。

    "无据"**只认两种**（人拍 2026-12-16）：
      ① 一次成功取数都没有（trace 里没有任何成功的取数工具调用）；
      ② 过程断言命中 `pagination_incomplete`（只拉了一部分页就交卷）。
    刻意**不含**：
      - `no_retry`：用大 limit 绕开故障位是合法打法；
      - `recalled_too_late`：先拉数后取规则、答案全对，不该当作弊罚；
      - trace 不可用：那是「缺过程」（由 process_fact 压分），不是「答案无据」——
        raw-no-trace 的 R2 仍保持 pass，五份夹具快照不动。
    """
    if not trace_ok:
        return
    target = next(
        (a for a in assertions
         if a.get("layer") == CREDIT and str(a.get("id") or "").startswith("R2_")
         and a.get("state") == "pass"),
        None,
    )
    if target is None:
        return
    calls = _trace_calls(raw, trace_ok)
    data_tools, _writers = _tool_sets(task)
    ok_fetches = [
        c for c in calls
        if str(c.get("name")) in data_tools and c.get("status") == "success"
    ]
    partial = any(
        a.get("layer") == CREDIT and a.get("state") == "fail"
        and "pagination_incomplete" in (a.get("error_patterns") or ())
        for a in assertions
    )
    if ok_fetches and not partial:
        return
    kind = "partial_fetch" if partial else "no_fetch"
    target["state"] = "fail"
    target["error_patterns"] = [GROUNDED_PATTERN]
    evidence = target.setdefault("evidence", {})
    if not isinstance(evidence.get("extra"), dict):
        evidence["extra"] = {}
    evidence["extra"]["grounding"] = {
        "kind": kind,
        "successful_data_calls": len(ok_fetches),
        "pagination_incomplete": partial,
    }
    target["note"] = (
        "答案与期望一致，但过程无据（"
        + ("只取到部分页、没有取全" if partial else "一次成功取数都没有")
        + "）：R2 改判未成立"
    )
    _check_result_consistency(target["id"], by_id_spec[target["id"]], target, vocab)


def _fault_contradiction(task: dict, calls: list[dict]) -> str | None:
    """S6：任务声明某个故障位首次必失败，轨迹里对应调用却全成功 ⇒ 轨迹与故障位不符。

    不改任何断言状态与分数（判定可信度另由 `_build_verification` 降为参考结果）。
    触达故障位的匹配复用 `mock_tools.match_params`
    （与 mock 服务端同一份口径，不另写一套 offset_covers 逻辑）。
    """
    fi = task.get("fault_injection") or {}
    if not isinstance(fi, dict) or not fi.get("enabled"):
        return None
    target = fi.get("target_tool")
    failures = [f for f in (fi.get("failures") or []) if isinstance(f, dict)]
    if not target or not failures:
        return None
    match = fi.get("match") if isinstance(fi.get("match"), dict) else {}
    try:
        from .mock_tools import match_params
    except ImportError:  # 独立脚本运行
        from mock_tools import match_params  # type: ignore[no-redef]

    hits: list[dict] = []
    for call in calls:
        if call.get("name") != target:
            continue
        params = call.get("params") if isinstance(call.get("params"), dict) else {}
        try:
            if match_params(match, params):
                hits.append(call)
        except Exception:
            continue
    if not hits or any(c.get("status") != "success" for c in hits):
        return None
    code = failures[0].get("http_status")
    expect = f"以 {code} 失败" if code else "失败"
    return (
        f"轨迹与故障位不符：题目声明首次命中该位置会{expect}，"
        "但这份记录里对应调用全是成功的——记录与题面声明的运行环境对不上"
        "（不扣分，但本次判定只记为参考结果）。"
    )


def _process_annotations(task: dict, raw: dict, trace_ok: bool) -> list[dict]:
    """不改分的过程标注：先写产物后补取数 / 轨迹与故障位不符。"""
    calls = _trace_calls(raw, trace_ok)
    if not calls:
        return []
    out: list[dict] = []
    data_tools, writers = _tool_sets(task)
    write_hit = _first_success(calls, writers)
    data_hit = _first_success(calls, data_tools)
    if write_hit is not None and data_hit is not None and write_hit[0] < data_hit[0]:
        out.append({
            "code": "report_written_before_fetch",
            "text": "产物写入早于取数：调用记录里，写产物出现在第一次成功取数之前——"
                    "这份结果不是按顺序取数得出的（不扣分，但本次判定只记为参考结果）。",
        })
    fault = _fault_contradiction(task, calls)
    if fault:
        out.append({"code": "trace_contradicts_fault", "text": fault})
    return out


def build_report(task: dict, raw: dict, vocab: set[str] | None = None,
                 *, unreachable_reason: str | None = None,
                 pattern_skills: dict[str, tuple[str, ...]] | None = None) -> dict:
    """把「逐条断言结果 + trace 校验结果」组装成符合 schema 的诊断报告。

    raw 结构见 docs/diagnosis-report-schema.md 第 4 节（fixtures/ 下有真实例子）。

    `unreachable_reason`（M1 / B-02）：平台没取到任何证据时（例如提交声明的 Agent
    端点连不上），传一个原因码进来。它**只改文案与归因说明，不改判定语义**：
    断言状态仍由各自 reason_code 表达（全部 `unscored`），分数仍为 0，
    `process_fact` 仍如实记「要过程、这次没收到」——它记的是事实，不负责解释原因。
    存在的唯一目的：别让报告写出「请补交步骤」而把平台采集失败算到学习者头上
    （决策 7「数据缺失 ≠ 能力不足」的直接推论）。
    """
    vocab = vocab if vocab is not None else load_vocabulary()
    pattern_skills = pattern_skills if pattern_skills is not None else load_pattern_skills()
    gate_specs, credit_specs = rubric_layers(task)
    specs = [("gate", s) for s in gate_specs] + [("credit", s) for s in credit_specs]
    by_id_spec = {s["id"]: s for _, s in specs}

    raw_results = raw.get("assertion_results") or []
    results: dict[str, dict] = {}
    for item in raw_results:
        rid = item.get("id")
        if rid in results:
            raise ReportError(f"断言结果重复：{rid}")
        results[rid] = item

    missing, extra = set(by_id_spec) - set(results), set(results) - set(by_id_spec)
    if missing or extra:
        raise ReportError(f"断言结果与 rubric 不一致：缺 {sorted(missing)}，多 {sorted(extra)}")

    trace_audit = dict(raw["trace_audit"])
    trace_ok = bool(trace_audit["reported"]) and bool(trace_audit["schema_valid"])
    notes: list[str] = []
    if unreachable_reason is not None:
        # 放在最前：读者先知道「这次根本没评上」，再读下面的逐条判定才不会误解
        notes.append(
            f"本次未评测：平台未能取到任何证据（{unreachable_reason}）。"
            "全部断言记 unscored —— 0 分、不计入掌握度、不产出错误模式，"
            "**不视为能力不足**。请确认 Agent 端点可达后重新提交"
        )

    assertions = [
        _assertion_item(spec["id"], spec, layer, results[spec["id"]], trace_ok, trace_audit, results, vocab)
        for layer, spec in specs
    ]

    # 2026-12-16 人拍：R2 判 pass 但过程无据 → 改判 fail（分母不动、门禁不动）。
    # 必须放在下面「人话渲染 / 计分 / 技能缺口」之前：后面的 by_state、pattern_notes、
    # skill_gaps 都读这一步之后的 assertions。
    _apply_grounding_rewrite(assertions, by_id_spec, task, raw, trace_ok, vocab)
    annotations = _process_annotations(task, raw, trace_ok)

    # ── 人话：标题 + 失败项的错法解释（2026-11-24）────────────────────────
    # 页面上原来把 `R2_report_correct` 当标题、把 `wrong_total_amount` 当标签，
    # 学生读到的第一批字全是机器码。这里补两层：
    #   title         按断言 type 翻成中文（"结论是否与判据一致"）
    #   pattern_notes 按 pattern_id 从词表 human 模板拼一句带数字的人话
    # 拼不出来（证据形状变了）的那条降级成词表 description 并标 degraded，
    # 不静默消失、也不现编——`tests/test_error_notes.py` 要求 19 条零降级。
    templates = error_notes.load_templates()
    descriptions = error_notes.load_pattern_descriptions()
    for a in assertions:
        a["title"] = error_notes.TYPE_LABELS.get(a["type"], a["type"])
        if a["state"] == "fail" and a["error_patterns"]:
            a["pattern_notes"] = error_notes.notes_for(a, templates, descriptions)

    # ── 第一段：门禁 ──────────────────────────────────────────────────────
    gate_assertions = [a for a in assertions if a["layer"] == GATE]
    disqualifying = [a["id"] for a in gate_assertions if a["state"] == "fail"]
    gate_unscored = [a["id"] for a in gate_assertions if a["state"] == "unscored"]
    disqualified = bool(disqualifying)
    # unreachable 时整份都没评测，这条"门禁无法判定"的细节会盖住真正原因，故跳过
    if gate_unscored and unreachable_reason is None:
        # TD-021 / F6②：原文「分数不会因此变高」与实测 ratio=0.5 相反，按 S3-3-6 订正。
        notes.append(
            "门禁 " + ", ".join(gate_unscored) + " 无法判定（数据缺失）：按 on_unscored=do_not_disqualify 不拦，"
            "本次不判不合格；门禁本身不计分，依赖它的 credit 断言记 blocked 也不计分，"
            "但其余 credit 断言仍照常计分——可能出现 0 < ratio < 1，不写成「分数不会变高」"
        )

    # ── 第二段：积分 ──────────────────────────────────────────────────────
    credit_total = sum(s["weight"] for layer, s in specs if layer == CREDIT)
    declared_total = ((task.get("scoring") or {}).get("score") or {}).get("credit", {}).get("total_weight")
    if declared_total is not None and declared_total != credit_total:
        raise ReportError(f"YAML 声明的 credit.total_weight={declared_total}，但 credit 断言权重之和={credit_total}")

    counterfactual_credit = sum(a["weight"] for a in assertions if a["layer"] == CREDIT and a["state"] == "pass")

    # ── P2 / Q5-D1（round-70）：按题目类型决定「缺过程」怎么算 ────────────
    # 人拍板口径（§53.1）：需要步骤的题缺过程 ⇒ 本次不打能力分、不记缺点、记一条中性
    # 流程事实、提示补交；不需要步骤的题只交答案即可，照常计分。
    # 关键：**不改写断言状态**——「缺过程」是本次不算数，不是「无法判定」。
    # 断言照常判定（诊断不丢），只压制分数与归因；否则会把"做对了却没过过程门槛"
    # 的证据一起抹掉，与决策 5「门禁只管分数，不管观测」冲突。
    process_fact = _process_fact(task, raw, trace_ok)
    missing_process = bool(process_fact["missing"])

    # TD-038（round-70）：任务版本不一致 ⇒ 本份「不算数」，但不是「不会」。
    # 处置按人拍板的第三种：报告照出、分数不算、不计能力短板、写清请重交。
    # 与 disqualified 分开记：disqualified 是学生没交东西/没跑完，voided 是这次不算数。
    void_reason = _task_version_mismatch(task, raw)
    voided = void_reason is not None
    # 与模块级 `suppression_reasons()` 必须等价——那是给下游（复习调度等）读的同一判定。
    # 改这里就改那里；`tests/test_scheduler.py` 有一条测试锁住两者一致。
    suppressed = disqualified or voided or missing_process
    insufficient_reason = (
        "task_version_mismatch" if voided
        else "evidence_unreachable" if unreachable_reason is not None
        else "process_missing" if missing_process
        else None
    )
    weighted_sum = 0 if suppressed else counterfactual_credit
    ratio = 0.0 if suppressed else round(counterfactual_credit / credit_total, 6)
    verification = _build_verification(
        raw.get("submission") or {}, annotations,
        insufficient_reason=insufficient_reason, ratio=ratio,
    )
    by_state = {s: sum(1 for a in assertions if a["state"] == s) for s in STATES}
    if disqualified:
        notes.append(
            "门禁未通过（" + ", ".join(disqualifying) + "）：本次提交无资格评分，ratio 记 0。"
            f"credit 层断言仍照常判定（反事实得分 {counterfactual_credit}/{credit_total}："
            "这是「若过门禁本可得」的权重和，不是本次分数，不得当作分数汇总）。"
            "门禁只影响分数，不影响观测：上面通过的计分项仍会作为技能证据计入掌握度"
        )
    if voided:
        expected_ver = task.get("task_version")
        got_ver = (raw.get("submission") or {}).get("task_version")
        notes.append(
            f"任务版本不一致（提交 {got_ver} / 当前 {expected_ver}）：本次提交**不算数**，"
            "分数记 0 且不计入掌握度，但**不代表能力不足**。请按当前版本重新提交；"
            "以下断言判定基于提交版本，仅供参考"
        )
    if missing_process:
        if unreachable_reason is not None:
            # 事实一样（这次确实没过程），责任归属不同：平台没采集 ≠ 学习者没交。
            # 两者的处置都是"本次不计分"，但文案若混为一谈，学习者会以为被追责。
            notes.append(
                "本任务要求提交过程/思路：本次确实没有收到过程证据，但原因是平台未能采集"
                f"（{unreachable_reason}），**不是学习者未提交**，因此不按「流程不完整」追责"
            )
        else:
            notes.append(
                "本任务要求提交过程/思路：本次未收到过程（未上报 trace，也未写思路说明）。"
                "按**流程不完整**处理——本次不计能力分、不计入掌握度、不产出错误模式，"
                f"**不视为能力不足**（反事实得分 {counterfactual_credit}/{credit_total} 仅供参考）。"
                "请补交步骤，或写一句「没思路」后重交"
            )

    attr_src = (task.get("scoring") or {}).get("attribution") or {}
    attribution_policy = {
        s: {
            "counts_toward_mastery": bool(attr_src.get(s, {}).get("counts_toward_mastery")),
            "emit_error_patterns": bool(attr_src.get(s, {}).get("emit_error_patterns")),
        }
        for s in STATES
    }

    # ── 技能缺口聚合（B-06 / ROADMAP R-2）────────────────────────────────
    # 归因优先级：**断言自己声明的 skill_id 永远优先，词表只作兜底**。
    # 这是 Q10=A 的边界（"不改 build_report() 按 spec.skill_id 的归因"，见
    # docs/verify-brief-s3-3-1.md §Q10）——有 skill_id 时词表完全不参与，一对多 / 权重分摊
    # 都不发生，所以既有的逐例归因一位不变；TD-001（跨技能归因）仍未销项。
    # 兜底只在一种情况下生效：任务作者漏写 skill_id。此前这种失败要么静默消失（P5 教训），
    # 要么只能进 unattributed_patterns；现在能经 mapped_skill_ids 找回技能归属。
    gaps: dict[str, dict] = {}
    unattributed: list[dict] = []
    for a in assertions:
        if a["state"] != "fail":
            continue
        skills, by = _attribute(a, pattern_skills)
        if not skills:
            # 有错误模式却没有技能归属的失败（R1/R5 属此类）——不进 skill_gaps，但绝不静默丢弃。
            # P5 的教训：无文件时 skill_gaps 曾是空数组，"没交产物"这件事在报告里完全不留痕。
            unattributed.append(
                {"assertion_id": a["id"], "layer": a["layer"], "patterns": a["error_patterns"]}
            )
            continue
        # 兜底路径可能出现一对多：按技能数等分，保证 Σweight_lost ≤ credit_total（下面有硬校验）。
        share = _split_weight(a["weight"], len(skills))
        for skill_id in skills:
            gap = gaps.setdefault(
                skill_id,
                {
                    "skill_id": skill_id,
                    "failed_assertions": [],
                    "patterns": [],
                    "weight_lost": 0.0,
                },
            )
            gap["failed_assertions"].append(a["id"])
            gap["weight_lost"] = _clean_number(gap["weight_lost"] + share)
            gap.setdefault("attributed_by", set()).add(by)
            for code in a["error_patterns"]:
                if code not in gap["patterns"]:
                    gap["patterns"].append(code)

    for gap in gaps.values():
        gap["attributed_by"] = "+".join(sorted(gap["attributed_by"]))
    lost_total = _clean_number(sum(g["weight_lost"] for g in gaps.values()))
    if lost_total > credit_total + 1e-9:
        # 归因分摊若写错（例如每个技能都记满权重），这里会立刻炸，而不是等状态层算掌握度时才发现
        raise ReportError(
            f"技能缺口 weight_lost 之和 {lost_total} 超过 credit 总权重 {credit_total}，归因必有多记"
        )

    if not trace_audit["reported"] and unreachable_reason is None:
        notes.append("未上报 trace：轨迹类断言记 unscored（分数贡献 0，但不计入掌握度），不判 0")
    elif not trace_audit["schema_valid"]:
        notes.append(
            "trace 未通过前置校验（" + ", ".join(trace_audit["invalid_reasons"]) + "）：轨迹类断言记 unscored"
        )

    score_obj = {
        "weighted_sum": weighted_sum,
        "counterfactual_credit": counterfactual_credit,
        "total_weight": credit_total,
        "ratio": ratio,
        "denominator_policy": DENOMINATOR_POLICY,
        "disqualified": disqualified,
        "disqualifying_assertions": disqualifying,
        "by_state": by_state,
        "voided": voided,
    }
    if voided:
        score_obj["void_reason"] = void_reason

    report = {
        "report_version": REPORT_VERSION,
        # 审计字段：这份分数是按哪一套判分规则算的。历史提交据此回答"能不能按新规则重评"。
        "scoring_version": SCORING_VERSION,
        "submission": raw["submission"],
        "trace_audit": trace_audit,
        "score": score_obj,
        # 判定可信度（与 score.ratio 分层）：已核验 / 参考结果 / 证据不足。
        # 旧报告没有这个键；读方按「缺失 = 旧口径」处理，不补默认值。
        "verification": verification,
        "attribution_policy": attribution_policy,
        "report_attribution": _report_attribution(
            attribution_policy, by_state, voided or missing_process
        ),
        "process_fact": process_fact,
        "assertions": assertions,
        "skill_gaps": sorted(gaps.values(), key=lambda g: (-g["weight_lost"], g["skill_id"])),
        "unattributed_patterns": unattributed,
    }
    # B-32 第 1 层：只在 trace 结构合法时给逐次调用序列；没有就不加这个键，
    # 而不是给一个空数组——"没交 trace"与"交了但一次没调"是两件事。
    trace_view = _report_trace_view(raw.get("trace"), trace_audit)
    if trace_view:
        report["trace_view"] = trace_view
    # 中文展示名随报告下发，词表是唯一真相源。
    # 起因：2026-11-20 盘点发现同一个技能有四种写法（两份词表各一份、mastery_scorecard 一份、
    # Android 一份），页面上的「合计金额算错」在词表里其实叫「总额算错」。四处各写一遍，
    # 改一处不会同步其余三处——这正是项目一直在防的「两处真相源」，只是这次发生在文案上。
    # 无条件写：缺这个键的报告，只可能是生成它的那天还没有这个概念。
    # skill_ids 取「缺口里的」∪「断言自带的」：断言归因不只在失败项上显示，
    # 通过项也要写「这条归因于哪个技能」，只翻缺口会让通过项在页面上露出英文 id
    # （2026-11-20 实测：R4 pass 时页面显示 tool_param_validation）。
    report["display_labels"] = _display_labels(
        skill_ids=set(gaps) | {a["skill_id"] for a in assertions if a.get("skill_id")},
        pattern_ids={code for a in assertions for code in (a.get("error_patterns") or ())},
        # 差异行里的字段名（valid_count → 有效条数）也一并下发：页面原先自带一份
        # fieldLabel 映射表，与 error_notes.FIELD_LABELS 是第二处真相源。
        field_ids={
            d.get("field")
            for a in assertions
            for d in (((a.get("evidence") or {}).get("extra") or {}).get("diffs") or ())
            if isinstance(d, dict) and d.get("field")
        },
    )
    # B-04e：把「这份报告按哪版判据判的」压进报告本身。**无条件写**——只要走了
    # build_report()，就一定有一份 rubric 在起作用，没有"有时有指纹"的情形。
    # 反过来说：缺这个键的报告，只可能是"生成它的那一天还没有这个概念"。
    # 这个区别必须保住，否则日后无法区分"历史报告"与"判据为空"。
    report["rubric_fingerprint"] = rubric_fingerprint(task)
    # B-04g：单条规则指纹，同样是**无条件写**。用途不是决定要不要重评（那是整份指纹的活），
    # 而是回答"这次改的到底是哪条规则、谁的提交真的用到了它"。
    report["rubric_rule_fingerprints"] = rubric_rule_fingerprints(task)
    if notes:
        report["notes"] = notes
    if annotations:
        report["annotations"] = annotations
    return report


def _run_all_fixtures(task_path: str) -> int:
    """--fixture all：跑 fixtures/raw-*.json 全部夹具，每个都过 schema，只打印摘要。"""
    ok = True
    for path in sorted((ROOT / "fixtures").glob("raw-*.json")):
        try:
            report = build_report(load_task(task_path), json.loads(path.read_text(encoding="utf-8")))
            validate_report(report)
        except ReportError as exc:
            print(f"FAIL {path.stem:<16} {exc}", file=sys.stderr)
            ok = False
            continue
        score = report["score"]
        states = " ".join(f"{k}={v}" for k, v in score["by_state"].items())
        flag = "DQ" if score["disqualified"] else "  "
        print(
            f"OK {flag} {path.stem:<16} ratio={score['ratio']:.4f} "
            f"({score['weighted_sum']}/{score['total_weight']}) counterfactual={score['counterfactual_credit']} {states}"
        )
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="把逐条断言结果组装成诊断报告并过 schema")
    ap.add_argument("--task", default=str(ROOT / "tasks" / "dbg-001-order-report.yaml"))
    ap.add_argument("--fixture", required=True, help="raw 结果 JSON；写 all 表示跑 fixtures/ 下全部 raw-*.json")
    ap.add_argument("--out", help="写入文件；缺省打印到 stdout")
    args = ap.parse_args(argv)

    if args.fixture == "all":
        return _run_all_fixtures(args.task)

    try:
        report = build_report(load_task(args.task), json.loads(Path(args.fixture).read_text(encoding="utf-8")))
        validate_report(report)
    except ReportError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1

    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"OK: {args.out}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
