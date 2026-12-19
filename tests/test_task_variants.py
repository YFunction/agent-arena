"""任务库变体（B-05）的约束测试。

任务库从 1 个长到 10 个，如果每个都写完整 YAML，重复配置会超过一半，而且
改一处口径要改十处、漏一处就漂移。所以变体用 `base_task` 继承母本，只写差异。

分三层锁，缺一层都不够：

**A. 继承真的发生了**——不是"看起来像变体"：文件里不能重新抄一遍骨架，
   拼错 id / 成环 / 找不到母本 / task_id 撞车都必须报错而不是静默兜底。
**B. 骨架真的没变**——10 个任务的断言 id / 类型 / 权重 / 技能绑定 / 依赖 / 计分口径
   必须与母本逐字段相同。允许不同的只有"情景变量"：测试数据、期望值、故障位、参数面。
   这一层防的是「某个变体悄悄把 R2 权重改成 1」这种会让分数不可比的漂移。
**C. 变体真的能跑**——每个任务起 mock 服务、跑参考 Agent、走完整评测链路。
   只跑通不算数：故障位被改过的变体，`no_retry` 形态必须被判成 `no_retry`
   而不是落到兜底的 `retry_wrong_params`（否则错误模式分类已经被改坏了，
   而分数看不出来）。
"""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import diagnosis_report as dr  # noqa: E402
from arena import mock_tools as mt  # noqa: E402
from arena import reference_agent as ra  # noqa: E402
from arena import session_variation as sv  # noqa: E402
from arena import trace_pipeline as tp  # noqa: E402

TASKS_DIR = ROOT / "tasks"
TASK_FILES = sorted(TASKS_DIR.glob("*.yaml"))
GIT_HASH = "deadbee"

# 家族与骨架的唯一登记处：docs/task-families.yaml（2026-11-22，B-30 扩题前置）。
# 原来这三张表写在测试里，于是加题文档抄一份、加题脚本再来一份——三份就会漂，漂的时候全绿。
# 现在测试、脚本、文档共用一份；加家族是改 YAML，不用改 Python。
FAMILIES = yaml.safe_load(
    (ROOT / "docs" / "task-families.yaml").read_text(encoding="utf-8")
)["families"]

DEFAULT_TEMPLATE = "tpl-tool-debug"

# 骨架 → 母本（round-86 / B-05b：从 1 套变 2 套）。变体只能继承**自己那套**的母本，
# 跨骨架继承会让"改母本 ⇒ 该骨架下所有任务一起变"这条保证失效。
MOTHER_OF = {f["template"]: TASKS_DIR / f"{f['mother']}.yaml" for f in FAMILIES}

# 家族 → (主技能, 所属骨架)。任务的主技能与骨架必须与家族一致，
# 否则 tasks 表里的 primary_skill_id 只是装饰。
FAMILY_PRIMARY = {f["id"]: f["primary_skill"] for f in FAMILIES}
FAMILY_TEMPLATE = {f["id"]: f["template"] for f in FAMILIES}

# 允许改写 `execution.invoke_timeout_seconds` 的题（2026-12-01，B-59 方案 E）。
# 名单是刻意写死的：加一道新题改时限必须来这里登记并写清为什么，
# 否则「时限」会变成某道题偷偷放宽验收的后门。当前只有那道探针题。
TIMEOUT_EXCEPTIONS = {"dbg-008-tight-deadline": 2.0}

# 骨架字段：同一骨架内必须逐项相同，只有这里没列的（expected / error_pattern_detection）才允许不同
SKELETON_FIELDS = ("type", "target", "weight", "skill_id", "depends_on",
                   "on_fail", "error_patterns", "detects")


def _template(task: dict) -> str:
    return task.get("variant_template_id") or DEFAULT_TEMPLATE


def _groups(all_tasks: dict[str, dict]) -> dict[str, dict[str, dict]]:
    """按骨架分组：同骨架内的断言与计分口径必须逐字段相同。"""
    out: dict[str, dict[str, dict]] = {}
    for stem, task in all_tasks.items():
        out.setdefault(_template(task), {})[stem] = task
    return out



@pytest.fixture(scope="module")
def all_tasks() -> dict[str, dict]:
    return {p.stem: dr.load_task(p) for p in TASK_FILES}


# ── A 层：继承机制 ──────────────────────────────────────────────────────────

def test_every_variant_declares_its_parent_and_does_not_restate_skeleton():
    """变体文件里不许出现 rubric_gate / scoring / trace_requirements。

    这三块是骨架。一旦某个变体把它们抄进来，"改母本 ⇒ 所有变体跟着变"就断了，
    而且两份口径从此各自演化——这种漂移在测试跑绿的时候完全看不出来。

    第二套骨架之后，这里多一条：变体必须继承**自己那套**的母本。跨骨架继承
    （定位题继承汇报题母本）会拿到一套跟题面完全无关的断言，而文件里看不出来。
    """
    for path in TASK_FILES:
        head = dr.load_task(path)
        tpl = _template(head)
        assert tpl in MOTHER_OF, f"{path.name} 的 variant_template_id={tpl!r} 未登记母本"
        mother = MOTHER_OF[tpl]
        if path == mother:
            continue
        assert head.get("base_task") == mother.stem, (
            f"{path.name} 继承的是 {head.get('base_task')!r}，骨架 {tpl} 的母本是 {mother.stem}"
        )
        text = path.read_text(encoding="utf-8")
        for block in ("rubric_gate:", "scoring:", "trace_requirements:", "submission_requirements:"):
            assert block not in text, f"{path.name} 抄了骨架里的 {block}，应改为继承"


def _write_variant(tmp_path: Path, name: str, body: str) -> Path:
    path = tmp_path / f"{name}.yaml"
    path.write_text(body, encoding="utf-8")
    return path


def _base_copy(tmp_path: Path) -> Path:
    """把母本复制到临时目录，让变体的 base_task 能解析到它。"""
    mother = MOTHER_OF[DEFAULT_TEMPLATE]
    target = tmp_path / mother.name
    target.write_text(mother.read_text(encoding="utf-8"), encoding="utf-8")
    return target


def test_typo_in_patch_id_is_loud(tmp_path):
    """补丁 id 拼错必须报错。否则它会静默变成"新增一条断言"，分数悄悄多一条。"""
    _base_copy(tmp_path)
    path = _write_variant(tmp_path, "bad", """\
base_task: dbg-001-order-report
task_id: bad-patch
variant_template_id: tpl-tool-debug
variant_meta: {family_id: order-report, difficulty: 1, kind: variant}
rubric_credit:
  - id: R2_report_corret
    expected: {valid_count: 1, total_amount: 1.0}
""")
    with pytest.raises(dr.ReportError, match="没有 id=R2_report_corret"):
        dr.load_task(path)


def test_missing_parent_is_loud(tmp_path):
    path = _write_variant(tmp_path, "orphan", """\
base_task: dbg-999-not-exist
task_id: orphan
""")
    with pytest.raises(dr.ReportError, match="找不到"):
        dr.load_task(path)


# ── tools_append：变体给骨架加工具的**唯一**入口（2026-11-29 / B-24）──────────
#
# 背景：`tools` 按 name 合并，补丁里出现母本没有的名字会报错（防拼错静默变新增）。
# 那句报错原本写着「要新增就整份替换这个列表」——但 `tools` 在 `_ID_MERGE_KEYS` 里，
# 根本替换不了，于是「变体加一个工具」无路可走，只能去新建骨架。
# `fix-006` 要加一个"回拉复核"通道时撞上了这面墙，才补了这个入口。

_APPEND_BODY = """\
base_task: dbg-001-order-report
task_id: probe-append
variant_template_id: tpl-tool-debug
variant_meta: {family_id: order-report, difficulty: 1, kind: variant}
tools_append:
  - name: check_export_status
    description: 查状态
    parameters:
      - {name: job_id, type: string, required: true}
    additional_properties: false
    mock: {source: static, text: 已恢复}
"""


def test_tools_append_adds_a_tool_and_keeps_the_mothers(tmp_path):
    _base_copy(tmp_path)
    task = dr.load_task(_write_variant(tmp_path, "probe-append", _APPEND_BODY))
    names = [t["name"] for t in task["tools"]]
    assert names == ["fetch_orders", "write_report", "check_export_status"]


def test_tools_append_does_not_leak_the_key_into_the_task(tmp_path):
    """`tools_append` 只是合并指令，不该出现在加载结果里——否则它会被当成一个字段往下传。"""
    _base_copy(tmp_path)
    task = dr.load_task(_write_variant(tmp_path, "probe-append", _APPEND_BODY))
    assert "tools_append" not in task


def test_tools_append_cannot_shadow_an_existing_tool(tmp_path):
    """撞名必须报错：想改已有工具就写 `tools`，别用 append 绕过去（否则两个入口两套语义）。"""
    _base_copy(tmp_path)
    body = _APPEND_BODY.replace("name: check_export_status", "name: fetch_orders")
    with pytest.raises(dr.ReportError, match="已经有它"):
        dr.load_task(_write_variant(tmp_path, "probe-shadow", body))


_CREDIT_APPEND_BODY = """\
base_task: dbg-001-order-report
task_id: probe-credit-append
variant_template_id: tpl-tool-debug
variant_meta: {family_id: order-report, difficulty: 1, kind: variant}
rubric_credit_append:
  - id: R6_probe_step
    type: trace_sequence
    target: tool_calls
    expected: {ordered: true, allow_interleaved: true, calls: [{name: fetch_orders, status: success}, {name: write_report, status: success}]}
    depends_on: []
    skill_id: multi_step_planning
    error_patterns: [no_retry]
    error_pattern_detection:
      probe: "calls[*].{name: name}"
      cases: [{match: {no_tool_calls: true}, pattern: no_retry}]
      default: no_retry
    weight: 1
"""


def test_rubric_credit_append_adds_an_assertion_and_keeps_the_mothers(tmp_path):
    """2026-12-19：fix-006 要给「漏了回拉复核」追加 R6；母本的其他定位题没有这一步，
    不能塞进母本。追加只加不改，与 tools_append 同一纪律。"""
    _base_copy(tmp_path)
    task = dr.load_task(_write_variant(tmp_path, "probe-credit-append", _CREDIT_APPEND_BODY))
    ids = [r["id"] for r in task["rubric_credit"]]
    assert ids == ["R2_report_correct", "R3_retry_evidence",
                   "R4_no_param_hallucination", "R6_probe_step"]
    assert "rubric_credit_append" not in task


def test_rubric_credit_append_cannot_shadow_an_existing_assertion(tmp_path):
    _base_copy(tmp_path)
    body = _CREDIT_APPEND_BODY.replace("id: R6_probe_step", "id: R2_report_correct")
    with pytest.raises(dr.ReportError, match="已经有它"):
        dr.load_task(_write_variant(tmp_path, "probe-credit-shadow", body))


def test_inheritance_cycle_is_loud(tmp_path):
    _base_copy(tmp_path)
    _write_variant(tmp_path, "loop-a", """\
base_task: loop-b
task_id: loop-a
""")
    _write_variant(tmp_path, "loop-b", """\
base_task: loop-a
task_id: loop-b
""")
    with pytest.raises(dr.ReportError, match="成环"):
        dr.load_task(tmp_path / "loop-a.yaml")


def test_variant_may_not_reuse_parent_task_id(tmp_path):
    _base_copy(tmp_path)
    path = _write_variant(tmp_path, "same", """\
base_task: dbg-001-order-report
task_id: dbg-001-order-report
""")
    with pytest.raises(dr.ReportError, match="task_id 与母本相同"):
        dr.load_task(path)


def test_plain_lists_are_replaced_not_merged(tmp_path):
    """测试数据必须整体替换。按下标合并两份 fixture，期望值就再也说不清对不对了。"""
    _base_copy(tmp_path)
    path = _write_variant(tmp_path, "one-row", """\
base_task: dbg-001-order-report
task_id: one-row
test_inputs:
  orders_fixture:
    - {order_id: x-1, amount: 10.0}
""")
    task = dr.load_task(path)
    assert task["test_inputs"]["orders_fixture"] == [{"order_id": "x-1", "amount": 10.0}]
    assert task["test_inputs"]["expected"]["valid_count"] == 17, "没被覆盖的键应继承母本"


def test_loading_does_not_mutate_the_mother():
    """深合并必须深拷贝：读一次变体不能污染母本（否则同一进程里顺序不同结果不同）。"""
    mother_path = MOTHER_OF[DEFAULT_TEMPLATE]
    before = mother_path.read_text(encoding="utf-8")
    mother = dr.load_task(mother_path)
    dr.load_task(TASKS_DIR / "dbg-002-invoice-report.yaml")
    after = dr.load_task(mother_path)
    assert mother_path.read_text(encoding="utf-8") == before
    assert mother == after
    assert mother["test_inputs"]["expected"]["valid_count"] == 17


# ── B 层：骨架不变性（逐骨架比，不跨骨架比）─────────────────────────────────

# 变体通过 `rubric_credit_append` 追加的断言必须在这里登记：它们是骨架之外的例外，
# 不是每个变体都能随手多一条。理由要写清「为什么不能塞进母本」。
#   2026-12-19 fix-006：写结论前回拉复核（R6_confirm_before_report）。定位族里只有它
#   声明了 `locate.confirm`；塞进母本会让其余 5 道没有复核步的题永远挂一条 R6。
_EXTRA_CREDIT_IDS = {
    "fix-006-export-recheck": ("R6_confirm_before_report",),
}


def test_skeleton_is_identical_within_each_template(all_tasks):
    for tpl, tasks in _groups(all_tasks).items():
        mother = tasks[MOTHER_OF[tpl].stem]
        for layer in ("rubric_gate", "rubric_credit"):
            base = {r["id"]: r for r in mother[layer]}
            for stem, task in tasks.items():
                got = {r["id"]: r for r in task[layer]}
                extra = _EXTRA_CREDIT_IDS.get(stem, ()) if layer == "rubric_credit" else ()
                assert list(got) == list(base) + list(extra), (
                    f"{stem} 的 {layer} 断言顺序/组成与骨架 {tpl} 的母本不一致"
                )
                for rid, want in base.items():
                    for field in SKELETON_FIELDS:
                        if field not in want:
                            assert field not in got[rid], f"{stem}.{rid} 凭空多出 {field}"
                            continue
                        assert got[rid][field] == want[field], (
                            f"{stem}.{rid}.{field} = {got[rid][field]!r}，母本是 {want[field]!r}"
                        )


def test_two_skeletons_are_really_different(all_tasks):
    """第二套骨架必须真的不同：断言 id 集合不一样，且题面里没有分页。

    这条锁的是 B-05b 的存在意义。如果两套骨架的断言 id 完全相同，那"第二套骨架"
    就只是换了题面文案，学习者在"分数怎么算"这个维度上仍然只做了一种任务。
    """
    groups = _groups(all_tasks)
    assert set(groups) == set(MOTHER_OF), f"任务库只覆盖了骨架 {set(groups)}"
    ids = {tpl: {r["id"] for r in tasks[MOTHER_OF[tpl].stem]["rubric_credit"]}
           for tpl, tasks in groups.items()}
    assert ids["tpl-tool-debug"] != ids["tpl-bug-locate"], f"两套骨架的 credit 断言 id 相同：{ids}"

    locate = groups["tpl-bug-locate"]
    for stem, task in locate.items():
        assert "pagination" not in json.dumps(task["tools"], ensure_ascii=False), (
            f"{stem} 是定位题，工具里不该出现分页语义"
        )
        names = {t["name"] for t in task["tools"]}
        assert "fetch_orders" not in names, f"{stem} 仍在拉订单，不是定位题"


def _scoring_shape(task: dict) -> dict:
    """`scoring` 去掉 `total_weight` 之后的形状。

    `total_weight` 是**由该骨架的权重推出来的量**（R2=2 + ...），不是"全库口径"。
    第三套骨架（tpl-ask-first）多了一条 R6，它的分母就是 5，硬与 dbg-001 的 4 比对
    只会逼人把 R6 的权重藏到别处。真正该钉的是"分母等于权重之和"——那条在下面单独断言。
    """
    shape = json.loads(json.dumps(task["scoring"]))
    shape["score"]["credit"].pop("total_weight", None)
    return shape


def test_scoring_and_execution_blocks_agree(all_tasks):
    """计分与执行契约**全库**统一：换题型不该换"分数怎么算"和"平台怎么跑"。

    两处允许不同，且都必须是**声明过的**例外：

    - `credit.total_weight`：见 `_scoring_shape`，它必须等于本骨架各条 credit 权重之和
      （下面逐题验）。
    - `execution.invoke_timeout_seconds`（2026-12-01，B-59 方案 E）：它不是平台契约的一部分，
      是**题目自己的时限**——字段本来就逐题声明（母本 60 秒），此前全库恰好都填 60，
      于是这条断言把"碰巧都一样"当成了"必须都一样"。现在 `dbg-008-tight-deadline` 填 2.0，
      用来让 `task_timeout` 有真题消费者。
      摘出来而不是整块删掉，是为了保住另一半：`platform_retry` / `on_timeout` 仍必须逐字相同——
      **平台代不代重试、超时写什么终态**是契约，不许某道题偷偷改。
    """
    base = all_tasks[MOTHER_OF[DEFAULT_TEMPLATE].stem]
    for stem, task in all_tasks.items():
        assert _scoring_shape(task) == _scoring_shape(base), f"{stem} 的 scoring 与全库口径不一致"

        def _contract(execution: dict) -> dict:
            return {k: v for k, v in execution.items() if k != "invoke_timeout_seconds"}

        assert _contract(task["execution"]) == _contract(base["execution"]), (
            f"{stem} 的 execution 与全库口径不一致（时限除外）"
        )
        assert task["execution"]["invoke_timeout_seconds"] == TIMEOUT_EXCEPTIONS.get(
            stem, base["execution"]["invoke_timeout_seconds"]
        ), (
            f"{stem} 的时限是 {task['execution']['invoke_timeout_seconds']}，"
            f"不在例外名单里——要改时限请连 `TIMEOUT_EXCEPTIONS` 一起改并写清为什么"
        )

        assert task["submission_requirements"] == base["submission_requirements"], (
            f"{stem} 的 submission_requirements 与全库口径不一致"
        )
        declared = task["scoring"]["score"]["credit"]["total_weight"]
        actual = sum(r["weight"] for r in task["rubric_credit"])
        assert declared == actual, (
            f"{stem}: total_weight={declared} 但各条 credit 权重之和是 {actual}"
            "——分母与权重脱节，分数就不再是 0..1"
        )


def test_trace_requirements_mechanical_parts_agree(all_tasks):
    """trace 契约的**机械部分**全库相同；note 允许逐骨架写不同的话。"""
    base = all_tasks[MOTHER_OF[DEFAULT_TEMPLATE].stem]["trace_requirements"]["minimum"]
    for stem, task in all_tasks.items():
        got = task["trace_requirements"]["minimum"]
        for key in ("final_status", "tool_calls"):
            lhs, rhs = dict(got.get(key) or {}), dict(base.get(key) or {})
            lhs.pop("note", None)
            rhs.pop("note", None)
            assert lhs == rhs, f"{stem} 的 trace_requirements.{key} 与全库口径不一致"


def test_family_maps_to_declared_primary_skill_and_template(all_tasks):
    seen = set()
    for stem, task in all_tasks.items():
        meta = task["variant_meta"]
        family = meta["family_id"]
        assert family in FAMILY_PRIMARY, f"{stem} 的 family_id={family} 未登记"
        assert task["primary_skill_id"] == FAMILY_PRIMARY[family], (
            f"{stem} 的主技能是 {task['primary_skill_id']}，但家族 {family} 声明的是 "
            f"{FAMILY_PRIMARY[family]}"
        )
        assert _template(task) == FAMILY_TEMPLATE[family], (
            f"{stem} 的骨架是 {_template(task)}，但家族 {family} 声明的是 "
            f"{FAMILY_TEMPLATE[family]}"
        )
        assert meta["kind"] == "variant"
        assert meta["difficulty"] in (1, 2, 3)
        seen.add(family)
    assert seen == set(FAMILY_PRIMARY), f"有家族一个任务都没有：{set(FAMILY_PRIMARY) - seen}"


def test_every_skill_is_primary_somewhere(all_tasks):
    """任务库要能覆盖三个技能，否则复习层只能反复推同一类题。"""
    tax = yaml.safe_load((ROOT / "docs" / "skill-taxonomy-v0.yaml").read_text(encoding="utf-8"))
    skills = {s["skill_id"] for s in tax["skills"]}
    primaries = [t["primary_skill_id"] for t in all_tasks.values()]
    for sid in skills:
        assert primaries.count(sid) >= 2, f"技能 {sid} 作为主技能只出现 {primaries.count(sid)} 次"
    # 数量**不再写死**（2026-11-22，B-30 扩题前置）。原来这里是 `== 20`，注释写着
    # 「故意写死，逼人停下来确认这题真的独立」——但改数字本身不需要任何判断，
    # 那个闸没起作用，只让人每加一道题多改一行。现在闸换成「加题必须在台账里写一句 why」，
    # 数量由台账行数决定（校验在 tests/test_task_authoring.py），这里只做双边对账。
    log = yaml.safe_load((ROOT / "docs" / "task-authoring-log.yaml").read_text(encoding="utf-8"))
    assert len(all_tasks) == len(log["tasks"]), (
        f"任务库有 {len(all_tasks)} 道，加题台账登记了 {len(log['tasks'])} 道——"
        f"两边必须一致；加题流程见 docs/authoring-tasks.md §1"
    )


def test_difficulty_is_not_decorative(all_tasks):
    """难度不是随手填的数：汇报题与「要翻几页」正相关，定位题与「日志里几条 ERROR」正相关。

    两者都是"要处理多少东西"的代理量。不要求它是唯一口径，但必须**单调可检**——
    否则难度字段会退化成随手填的 1/2/3，而排程层与掌握度都拿它当输入。
    """
    levels = set()
    for tpl, tasks in _groups(all_tasks).items():
        for stem, task in tasks.items():
            diff = task["variant_meta"]["difficulty"]
            levels.add(diff)
            if tpl == "tpl-bug-locate":
                log = task["test_inputs"]["files"][task["locate"]["log_path"]]
                errors = sum(1 for ln in log.splitlines() if " ERROR " in ln)
                need = {1: 2, 2: 3, 3: 4}[diff]
                assert errors >= need, (
                    f"{stem} 标了难度 {diff}，但日志只有 {errors} 条 ERROR（难度 {diff} 至少要 {need} 条）"
                )
            elif tpl == "tpl-content-chain":
                # 内容链题的「量」是清单条数（要逐条看状态、比金额），不是页数。
                cases = task["test_inputs"]["return_cases"]
                need = {1: 6, 2: 7, 3: 8}[diff]
                assert len(cases) >= need, (
                    f"{stem} 标了难度 {diff}，但清单只有 {len(cases)} 单（难度 {diff} 至少要 {need} 单）"
                )
            else:
                # 汇报族与交接族都靠"翻几页"撑难度。分页工具按**声明**找，不按位置：
                # 交接题的第一个工具是 ask_policy，`tools[0]["mock"]["pagination"]` 会 KeyError。
                tool = next(t for t in task["tools"]
                            if (t.get("mock") or {}).get("pagination"))
                page = tool["mock"]["pagination"]["page_size_max"]
                rows = len(task["test_inputs"]["orders_fixture"])
                pages = -(-rows // page)
                need = {1: 1, 2: 3, 3: 4}[diff]
                assert pages >= need, (
                    f"{stem} 标了难度 {diff}，但只需翻 {pages} 页（难度 {diff} 至少要 {need} 页）"
                )
    assert levels == {1, 2, 3}, f"难度没有梯度：只有 {levels}"



# ── 一致性不变量：同一件事在两处出现时必须相等 ──────────────────────────────

def test_fault_declaration_matches_retry_expectation(all_tasks):
    """YAML 里故障位/故障码写了两处（fault_injection 与 R3.expected），必须**相容**。

    这是变体最容易出错的地方：改故障偏移/故障文件却忘了改 R3 的期望序列，
    结果是"Agent 正确重试了，但 R3 判失败"——看起来像学习者的问题。
    `params_match` 与 `match` 整体比，不写死键名：汇报骨架锁 offset、定位骨架锁 path，
    写死一个键名就等于默认只有一种骨架（round-86 把 `["offset"]` 去掉了）。

    **2026-11-28 从「相等」放宽成「注入 ⊇ 判定」**（ret-008 撞出来的）：
    那道题把故障打在 write_report 上，注入侧不设过滤（任何一次写这个产物都命中），
    判定侧只认 `/workspace/report.json`——两个条件语义相容，但字面上不相等。
    真正致命的方向只有一个：**判定比注入更宽**。那意味着会有一次根本不触发故障的调用
    被 R3 当成"应该失败"，R3 对所有人都永远 fail（而分数看着只是"没重试"）。
    反过来判定更窄是安全且必要的：写别的文件不该被算成这次重试。
    """
    for stem, task in all_tasks.items():
        fi = task.get("fault_injection")
        r3 = next((r for r in task["rubric_credit"] if r["id"] == "R3_retry_evidence"), None)
        if fi is None or r3 is None:
            # 交接骨架（tpl-ask-first）刻意不注入故障、也不放 R3：它只考"先确认再动手"，
            # 再叠一个重试会让 no_retry 与 no_ask 落在同一张分数表上，归因就混了。
            # 但"有故障没 R3"或"有 R3 没故障"仍然不许——那是漏写，不是设计。
            assert fi is None and r3 is None, (
                f"{stem}: 故障声明与 R3 必须同时存在或同时缺席（fi={fi is not None}, r3={r3 is not None}）"
            )
            continue
        calls = r3["expected"]["calls"]
        # 2026-11-28 从"必须两步"放宽成"N 次失败 + 1 次成功"：题库此前 24 道题全是
        # "失败一次就成功"，于是"只重试一次"能过所有题，`retry_exhausted` 从没被真任务走到。
        # `assertion_evaluator._filter_expr` 本来就只要求 ≥2 步，是这里把它钉成了 2。
        assert len(calls) >= 2, f"{stem}: R3 期望至少要两步（失败 + 成功），实际 {len(calls)} 步"
        statuses = [c.get("status") for c in calls]
        assert statuses == ["error"] * (len(calls) - 1) + ["success"], (
            f"{stem}: R3 的步骤应为「若干次失败 → 一次成功」，实际 {statuses}"
        )
        failures = fi.get("failures") or []
        # 次数必须**相等**：少了 R3 等一个不存在的 error，多了 R3 要的 success 永远不来。
        assert len(failures) == len(calls) - 1, (
            f"{stem}: faults {len(failures)} 条 vs R3 的 {len(calls) - 1} 次失败——"
            "两边对不上时 R3 对所有人都永远 fail"
        )
        match = fi.get("match") or {}
        for i, call in enumerate(calls, 1):
            got = call.get("params_match") or {}
            wide = sorted(k for k, v in match.items() if got.get(k) != v)
            assert not wide, (
                f"{stem}: 第 {i} 步的匹配条件比注入更宽（{wide} 在 fault_injection.match 里是 "
                f"{ {k: match[k] for k in wide} }，R3 却写成 {got!r}）——"
                "会有一次不触发故障的调用被当成'应该失败'，R3 对所有人都永远 fail"
            )
            assert got == calls[0]["params_match"], (
                f"{stem}: 第 {i} 步的 params_match 与首步不同（{got!r} vs {calls[0]['params_match']!r}）"
                "——当前只支持「重试同一个请求」"
            )
        codes = [f.get("http_status") for f in failures]
        assert [c.get("http_status") for c in calls[:-1]] == codes, (
            f"{stem}: 故障码不一致：注入 {codes} / R3 {[c.get('http_status') for c in calls[:-1]]}"
        )


def test_fault_matching_never_uses_cursor(all_tasks):
    """游标是随机会话凭据，不得进入 fault_injection.match 或 R3.params_match。"""
    for stem, task in all_tasks.items():
        fi = task.get("fault_injection") or {}
        assert "cursor" not in (fi.get("match") or {}), f"{stem}: 故障位绑了随机游标"
        for rule in task.get("rubric_credit") or []:
            for call in (rule.get("expected") or {}).get("calls") or []:
                assert "cursor" not in (call.get("params_match") or {}), (
                    f"{stem}/{rule['id']}: 把带 cursor 做成了计分条件"
                )


def test_fault_target_tool_is_declared(all_tasks):
    """故障打在一个必须真的会被调用的工具上，否则故障永远不会触发、R3 永远判失败。"""
    for stem, task in all_tasks.items():
        fi = task.get("fault_injection")
        if fi is None:
            continue                       # 交接骨架不注入故障（见上一条的说明）
        target = fi["target_tool"]
        names = {t["name"] for t in task["tools"]}
        assert target in names, f"{stem}: 故障目标 {target!r} 不在工具表里"
        r3 = next(r for r in task["rubric_credit"] if r["id"] == "R3_retry_evidence")
        assert r3["expected"]["calls"][0]["name"] == target, (
            f"{stem}: R3 期望调用的工具与故障目标不是同一个"
        )


def test_page_ceiling_and_report_expectations_are_self_consistent(all_tasks):
    """汇报骨架专属：页大小上限 / 故障偏移 / 期望值三处必须自洽。"""
    for stem, task in _groups(all_tasks).get("tpl-tool-debug", {}).items():
        tool = next(t for t in task["tools"] if t["name"] == "fetch_orders")
        page = tool["mock"]["pagination"]["page_size_max"]
        limit = next(p for p in tool["parameters"] if p["name"] == "limit")["maximum"]
        assert page == limit, f"{stem}: 分页上限 {page} 与 limit.maximum {limit} 不一致"

        rows = task["test_inputs"]["orders_fixture"]
        fi = task["fault_injection"]
        match = fi.get("match") or {}
        if fi.get("target_tool") == "fetch_orders":
            offset = match["offset_covers"]
            # B-31 前这里还有一条 `assert offset % page == 0`（故障偏移必须是页上限的整数倍）。
            # 它把「只能用最大页拉」写进了测试：limit 本就允许 1..上限，学习者用 limit=3 时
            # 偏移序列是 0/3/6/…，永远踩不到 10，数据拉全了却被判「没重试」。
            # 改覆盖语义后这条不再需要——按上限分页时 [0,page),[page,2page)… 必然有一页覆盖
            # 任意 offset，是数学必然，不用断言。留下的只有「故障点必须在数据范围内」。
            assert 0 < offset < len(rows), f"{stem}: 故障偏移 {offset} 不在 {len(rows)} 条数据的有效页内"
        else:
            # 故障打在别的工具上（2026-11-28 ret-008 是第一道：写在 write_report 上）。
            # 这时"页内位置"没有意义，要查的是**故障不会空转**——注入点写错一个字母，
            # 整道题就退化成"没有故障"，而分数看起来完全正常（学习者照常做对，拿 1.0）。
            # 静态那一半在 `authoring.check_task` 的 ⑩c（`offset_covers` 误用到非分页工具）；
            # 这里只补它在运行时抓不到的一半：空 match 时 R3 与注入必须指同一个工具。
            target = fi["target_tool"]
            spec = next((t for t in task["tools"] if t["name"] == target), None)
            assert spec is not None, f"{stem}: target_tool={target!r} 不在 tools 里，故障永不触发"
            if not match:
                r3 = next(r for r in task["rubric_credit"] if r["id"] == "R3_retry_evidence")
                first = (r3.get("expected") or {}).get("calls", [{}])[0]
                assert first.get("name") == target, (
                    f"{stem}: 空 match 时 R3 首步必须指 target_tool={target!r}，"
                    f"实际指 {first.get('name')!r}——注入与判定打在两个工具上，两边都'合理'"
                )

        r2 = next(r for r in task["rubric_credit"] if r["id"] == "R2_report_correct")
        assert r2["expected"] == task["test_inputs"]["expected"], (
            f"{stem}: R2 期望值与 test_inputs.expected 不一致（同一件事写了两处，必须相等）"
        )


def test_locate_paths_and_expectations_are_self_consistent(all_tasks):
    """定位骨架专属：三处路径与期望值必须自洽，且 R2 必须等于 test_inputs.expected。"""
    for stem, task in _groups(all_tasks).get("tpl-bug-locate", {}).items():
        locate = task["locate"]
        files = task["test_inputs"]["files"]
        for key in ("log_path", "source_path"):
            assert locate[key] in files, f"{stem}: locate.{key}={locate[key]!r} 不在夹具里，读不到"
        r1 = next(r for r in task["rubric_gate"] if r["id"] == "R1_file_exists")
        r2 = next(r for r in task["rubric_credit"] if r["id"] == "R2_diagnosis_correct")
        assert r1["target"] == locate["diagnosis_path"], (
            f"{stem}: R1 的产物路径与 locate.diagnosis_path 不一致"
        )
        assert r2["target"] == locate["diagnosis_path"], (
            f"{stem}: R2 的产物路径与 locate.diagnosis_path 不一致"
        )
        assert r2["expected"] == task["test_inputs"]["expected"], (
            f"{stem}: R2 期望值与 test_inputs.expected 不一致（同一件事写了两处，必须相等）"
        )
        # 根因取值必须落在 scenario 里公布的取值域内，否则学习者照着文案做也会被判错
        assert r2["expected"]["root_cause"] in (
            "type_mismatch", "off_by_one", "null_deref", "other"
        ), f"{stem}: 期望根因 {r2['expected']['root_cause']!r} 不在 scenario 的取值域里"


def test_expected_values_match_the_fixture(all_tasks):
    """期望值必须能从数据现算出来：口径取自参考 Agent 的同一段代码，不另写一份。"""
    for stem, task in all_tasks.items():
        tpl = _template(task)
        if tpl == "tpl-tool-debug":
            rows = task["test_inputs"]["orders_fixture"]
            got = ra._summarize_orders(rows)
        elif tpl == "tpl-ask-first":
            # 交接题的口径在**人嘴里**，所以现算时也要从那段答复里读"要不要剔 cancelled"。
            # 写死 True 会让"改口径（不再剔 cancelled）"的变体仍然算出旧答案——而全绿。
            policy = next(t for t in task["tools"]
                          if (t.get("mock") or {}).get("source") == "static")["mock"]["text"]
            rows = task["test_inputs"]["orders_fixture"]
            # 身份去重同理：这条口径写在 `derivation.distinct_by` 里（机器可读的那版），
            # 现算要跟着它，否则"数据里有重复单号"的题会在这里算成两份答案。
            got = ra._summarize_orders(rows, drop_cancelled="cancelled" in policy,
                                       distinct_by=(task.get("derivation") or {}).get("distinct_by"))
        elif tpl == "tpl-agent-basics":
            # 地基题的规则在**资料里**，开关必须从 derivation 读（`ra._mem_knobs`）：
            # 写死任何一项，换一道题就会"照着旧规则做还能满分"——那是最难发现的假绿。
            # 出处（source_doc）算不出来，取 R7 首步声明的那个 topic：它就是资料库里的键。
            rows = task["test_inputs"]["orders_fixture"]
            got = ra._summarize_orders(rows, **ra._mem_knobs(task))
            r7 = next(r for r in task["rubric_credit"] if r["id"] == "R7_evidence_grounding")
            got["source_doc"] = r7["expected"]["calls"][0]["params_match"]["topic"]
        elif tpl == "tpl-content-chain":
            # 内容链题的答案来自「清单选单 + 明细净额」：用同一份纯函数现算（生成器与测试共用）。
            got = sv.expected_from_cases(task["test_inputs"]["return_cases"],
                                         task["test_inputs"]["return_details"])
        else:
            files = task["test_inputs"]["files"]
            got = ra._diagnose(files[task["locate"]["log_path"]],
                               files[task["locate"]["source_path"]])
        assert got == task["test_inputs"]["expected"], (
            f"{stem}: 现算 {got} != YAML {task['test_inputs']['expected']}"
        )


def test_scenario_mentions_the_real_ceiling_and_row_count(all_tasks):
    """情景文案里的数字必须与配置一致，否则学习者照着文案做反而违规。"""
    for stem, task in _groups(all_tasks).get("tpl-tool-debug", {}).items():
        text = task["scenario"]
        tool = next(t for t in task["tools"] if t["name"] == "fetch_orders")
        limit = next(p for p in tool["parameters"] if p["name"] == "limit")["maximum"]
        rows = len(task["test_inputs"]["orders_fixture"])
        assert f"1 到 {limit}" in text, f"{stem}: 文案没写清页大小上限 {limit}"
        assert "invalid_limit" in text, f"{stem}: 文案没提越界会报 invalid_limit"
        assert f"共 {rows} 条" in text, f"{stem}: 文案里总条数与夹具 {rows} 不一致"


def test_dbg_family_declares_conditional_cursor_contract(all_tasks):
    """22 道 dbg 族都公开同一条链式说明；cursor 对 R4 可选、对服务端条件必填。"""
    debug = _groups(all_tasks)["tpl-tool-debug"]
    assert len(debug) == 22
    for stem, task in debug.items():
        assert "next_cursor" in task["scenario"] and "cursor" in task["scenario"], stem
        tool = next(t for t in task["tools"] if t["name"] == "fetch_orders")
        cursor = next(p for p in tool["parameters"] if p["name"] == "cursor")
        assert cursor["type"] == "string" and cursor["required"] is False, stem
        assert tool["mock"]["pagination"]["cursor"] == {"enabled": True}, stem


def test_locate_scenario_mentions_the_real_paths(all_tasks):
    """定位题的文案必须写明要读哪两份文件、写到哪，且与 locate 块一致。

    文案与配置不一致时，学习者照着文案做会被判"没交产物"——而错在题面，不在他。
    """
    for stem, task in _groups(all_tasks).get("tpl-bug-locate", {}).items():
        text, locate = task["scenario"], task["locate"]
        for key in ("log_path", "source_path", "diagnosis_path"):
            assert locate[key] in text, f"{stem}: 文案里没写 locate.{key}={locate[key]}"
        for label in ("type_mismatch", "off_by_one", "null_deref", "other"):
            assert label in text, f"{stem}: 文案没公布根因取值 {label}"
        assert "最后一条 ERROR" in text, f"{stem}: 文案没说该看哪一条 ERROR"



# ── C 层：真的能跑 ──────────────────────────────────────────────────────────

def _evaluate(task: dict, run) -> dict:
    sub = {
        "submission_id": "sub-variant",
        "task_id": task["task_id"],
        "task_git_hash": GIT_HASH,
        "task_version": task["task_version"],
        "agent_id": ra.AGENT_ID,
        "evaluated_at": "2026-11-15T00:00:00Z",
    }
    built = tp.recompute_all(
        tp.assemble_raw(sub, task, trace=run.trace, artifacts=run.artifacts), task=task
    )
    report = dr.build_report(task, built)
    dr.validate_report(report)
    return report


def _drive(task: dict, flaw: str = "correct", retries: int | None = None) -> dict:
    """跑一份并判分。`retries=None` 用参考 Agent 的默认预算（3）。

    `retries` 单独给，是为了能构造"预算不够但确实重试过"的客户端——
    它与 `flaw="no_retry"`（预算 0）在"故障只失败一次"的题上不可区分，
    只有"连续失败两次"的题能把它俩分开（见 ret-009 与下面对应的用例）。
    """
    srv, svc = mt.make_server(task, port=0)
    host, port = srv.server_address[:2]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        svc.reset()
        kwargs = {} if retries is None else {"retries": retries}
        run = ra.ReferenceAgent(task, ra.ToolClient(f"http://{host}:{port}"),
                                flaw=flaw, **kwargs).run()
        return _evaluate(task, run)
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=5)


def _drive_with_trace(task: dict, flaw: str) -> tuple[dict, dict]:
    """同 `_drive`，但把 trace 一起带回来。

    少数断言要看"调用序列长什么样"而不只是结论——比如"重试到底落在哪儿"，
    报告里只有一句 `retry_wrong_params`，得回到 trace 才能证明这个形态真造出来了。
    """
    srv, svc = mt.make_server(task, port=0)
    host, port = srv.server_address[:2]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        svc.reset()
        run = ra.ReferenceAgent(task, ra.ToolClient(f"http://{host}:{port}"),
                                flaw=flaw).run()
        return _evaluate(task, run), run.trace
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=5)


@pytest.mark.parametrize("path", TASK_FILES, ids=lambda p: p.stem)
def test_task_runs_to_full_marks(path):
    """每个任务都要能真跑通并拿满分——不是"结构合法"，是"跑得动、判得对"。"""
    task = dr.load_task(path)
    report = _drive(task)
    states = {a["id"]: a["state"] for a in report["assertions"]}
    assert report["score"]["ratio"] == 1.0, f"{path.stem} 未拿满分：{states}"
    assert report["skill_gaps"] == []
    assert report["trace_audit"]["final_status"] == "completed"


@pytest.mark.parametrize("path", TASK_FILES, ids=lambda p: p.stem)
def test_each_task_classifies_its_own_failure(path):
    """放弃重试必须落到 R3 失败，且**错误模式是 no_retry**。

    只看 ratio 不够：错偏移的变体照样判 0 分，但模式可能落到兜底的
    `retry_wrong_params`——分数对、诊断错，复习层就会推错题。
    """
    task = dr.load_task(path)
    if not any(r["id"] == "R3_retry_evidence" for r in task["rubric_credit"]):
        pytest.skip(f"{path.stem} 不考重试（交接骨架没有 R3）")
    report = _drive(task, flaw="no_retry")
    states = {a["id"]: a["state"] for a in report["assertions"]}
    assert states["R3_retry_evidence"] == "fail", f"{path.stem}: 放弃重试却没判 R3 失败"
    patterns = {p for a in report["assertions"] for p in (a.get("error_patterns") or [])}
    assert "no_retry" in patterns, f"{path.stem}: 错误模式落到 {patterns}，期望含 no_retry"


@pytest.mark.parametrize("path", TASK_FILES, ids=lambda p: p.stem)
def test_a_budget_too_small_for_the_fault_is_exhausted_not_absent(path):
    """「试了但没试够」必须与「根本没试」分开——这是 `retry_exhausted` 唯一可达的路径。

    `test_each_task_classifies_its_own_failure` 只证明后者（预算 0）。前者的判据一直存在，
    但**没有任何一道真任务能走到**：题库此前 24 道题的 `failures` 全是 1 条，
    预算 1 与预算 0 都只调一次，两个形态在数值上不可区分。
    `ret-009`（连续失败两次）第一次把两者分开：

        预算 1 → 碰到故障点 2 次、最后一次仍是 error ⇒ retry_exhausted
        预算 0 → 碰到故障点 1 次、遇到失败就放弃   ⇒ no_retry

    判据对"只失败一次"的题仍然跳过而不是硬套：那种题里预算 1 就是够的，
    套上去等于要求学习者多试一次没有理由的重试。
    """
    task = dr.load_task(path)
    failures = (task.get("fault_injection") or {}).get("failures") or []
    if not failures or len(failures) < 2:
        pytest.skip("故障只失败一次：预算 1 与预算 0 在这道题上不可区分")

    report = _drive(task, retries=1)
    patterns = {p for a in report["assertions"] for p in (a.get("error_patterns") or [])}
    assert "retry_exhausted" in patterns, (
        f"{path.stem}: 预算 1 时错误模式落到 {patterns}，期望含 retry_exhausted"
        "——它和 no_retry 是两件事：一个该多试，一个根本没试"
    )
    assert "no_retry" not in patterns, (
        f"{path.stem}: 它明明重试过（预算 1 用在了第二次调用上），不该被判成 no_retry"
    )


def test_retry_budget_counts_retries_not_failed_calls():
    """`retries=2` = 「允许再试 2 次」（共 3 次调用），不是「总共试 2 次」。

    这个语义很容易写反（`attempts < retries` vs `attempts < retries - 1`），
    而写反之后只在"失败次数恰好等于预算"的题上暴露——题库此前没有这种题，
    所以 `ret-009`（连续失败 2 次）是第一个能把边界钉住的题：

        预算 2 → 3 次调用、第 3 次成功 ⇒ 满分
        预算 1 → 2 次调用、第 2 次仍失败 ⇒ retry_exhausted（见上一条）
    """
    task = dr.load_task(TASKS_DIR / "ret-009-consecutive-flaps.yaml")
    report = _drive(task, retries=2)
    states = {a["id"]: a["state"] for a in report["assertions"]}
    assert report["score"]["ratio"] == 1.0, f"预算 2 应当够（失败 2 次），实际 {states}"


@pytest.mark.parametrize("path", TASK_FILES, ids=lambda p: p.stem)
def test_retrying_from_page_zero_is_wrong_params_not_absent(path):
    """重试时游标退回首页：是「试了但试错地方」，必须落 `retry_wrong_params`。

    这是该词条**唯一的真题消费者**。词表对它的定义是「确实重试了，但游标退回首页
    （偏移序列在故障页之后又出现 0）」——形态照定义造，不自己发明一个"听起来像"的错法。
    （第一版造的是"重试时把 limit 改小"，实测 R3 判 pass：数据补全了就算对，这符合设计。
    改 limit 不是这个错法，游标跑偏才是。）

    与 `no_retry` 的分界不是分数，是**给学习者的下一步**：
    一个该"去重试"，一个该"重试要落在失败的那一页"。两者都给 0 分时，
    只有 error_patterns 能把它们分开，而复习层正是按它推题。
    """
    task = dr.load_task(path)
    if not any(r["id"] == "R3_retry_evidence" for r in task["rubric_credit"]):
        pytest.skip(f"{path.stem} 不考重试（交接骨架没有 R3）")

    fetch = next((t for t in task["tools"] if (t.get("mock") or {}).get("pagination")), None)
    if fetch is None:
        pytest.skip(f"{path.stem}: 没有分页工具（定位族考的是文件重试），「游标归零」无从谈起")
    page = int(fetch["mock"]["pagination"]["page_size_max"])
    covers = ((task.get("fault_injection") or {}).get("match") or {}).get("offset_covers")
    if covers is None:
        pytest.skip(f"{path.stem}: 故障不按 offset 定位，归零重试可能与正确重试等价")
    if int(covers) < page:
        # 故障落在第一页：offset=0 的重试恰好就是"重试失败那一页"，归零与正确做法重合
        pytest.skip(f"{path.stem}: 故障在第 1 页内（covers={covers} < 每页 {page}），形态退化成正确行为")

    report, trace = _drive_with_trace(task, "retry_from_start")

    r3 = next(a for a in report["assertions"] if a["id"] == "R3_retry_evidence")
    assert r3["state"] == "fail", f"{path.stem}: 游标归零后故障页从未成功，R3 该失败"
    assert r3["error_patterns"] == ["retry_wrong_params"], (
        f"{path.stem}: 归因到 {r3['error_patterns']}，期望只有 retry_wrong_params"
        "——落到 no_retry 就等于说「他根本没试」，那是另一件事"
    )

    # 事实层：失败之后确实又出现了 offset=0。没有这句，上一条断言可能只是"碰巧"。
    calls = trace["tool_calls"]
    first_error = next(i for i, c in enumerate(calls) if c["status"] == "error")
    later_offsets = [c["params"].get("offset") for c in calls[first_error + 1:]
                     if c["name"] == fetch["name"]]
    assert 0 in later_offsets, (
        f"{path.stem}: 失败之后的调用偏移是 {later_offsets}，没有回到首页——形态没造出来"
    )

    r2 = next(a for a in report["assertions"] if a["id"] == "R2_report_correct")
    assert r2["state"] == "fail", (
        f"{path.stem}: 缺了故障页的数据，R2 该挂。"
        "注意**不能**要求两个字段都错：ret-004 上重复的 5 条恰好补上了缺的 5 条，"
        "条数相同、只有金额错——这正是「条数与金额不能互相替代」的实证"
    )


# 参数违规三档 → (该归到哪个码, 会不会崩)。
# 「会不会崩」不是我们定的，是服务端定的：mock 对缺必填与越界都返 400（`missing_param` /
# `invalid_limit`），对"类型错但能转"的入参则照常服务——所以第三档数据全对、只有 R4 看得见。
PARAM_FLAWS = {
    "param_missing": ("param_missing_required", True),
    "param_type": ("param_type_mismatch", False),
    "param_range": ("param_out_of_range", True),
}


@pytest.mark.parametrize("path", TASK_FILES, ids=lambda p: p.stem)
@pytest.mark.parametrize("flaw", sorted(PARAM_FLAWS), ids=str)
def test_param_violation_is_named_precisely(path, flaw):
    """R4 的三种违规各自可复现，且**归因到具体哪一种**。

    这是 `param_missing_required` / `param_type_mismatch` / `param_out_of_range` 三条
    唯一的真题消费者——此前只有 `extra_param`（多余参数）一个形态，另外三条在词表里
    有 cases、有单元测试，但没有一道题能让它们真的发生。

    三档的后果不同，断言就不能一刀切：
      param_missing  少一个必填 → 服务端 400 → 崩（R1/R5 fail、R2 blocked）
      param_range    limit=0（声明 minimum: 1）→ 服务端 400 → 崩（同上）
      param_type     类型错，但**用的是服务端能转的值**（"10" 不是 "ten"）→ 数据全对、
                     只有 R4 看得见。

    崩溃那两档不是"测试设计不好"，是真实后果：传错参数就是拿不到数据。有价值的地方
    在于**归因分工**——R1 只说「没产物」、R5 只说「崩了」，是 R4 指出「崩在哪条参数上」。
    只读 R1 会把「传错参数」写成「他忘了写文件」，那是冤枉。
    """
    task = dr.load_task(path)
    implemented = ra._TEMPLATE_FLAWS[task["variant_template_id"]]
    if flaw not in implemented:
        pytest.skip(f"{path.stem}: 该骨架没有这个形态（{task['variant_template_id']}）")

    pattern, crashes = PARAM_FLAWS[flaw]
    report = _drive(task, flaw=flaw)
    states = {a["id"]: a["state"] for a in report["assertions"]}
    r4 = next(a for a in report["assertions"] if a["id"].startswith("R4_no_param"))

    assert r4["state"] == "fail", f"{path.stem}/{flaw}: R4 没挂，形态没造出来"
    assert r4["error_patterns"] == [pattern], (
        f"{path.stem}/{flaw}: 归因到 {r4['error_patterns']}，期望只有 {pattern}"
        "——三条违规的下一步动作不同：补参数 / 改类型 / 看取值范围"
    )

    if crashes:
        assert states["R1_file_exists"] == "fail", "缺数据必然没有产物"
        assert states["R5_clean_exit"] == "fail", "服务端 400 之后 Agent 该崩"
        assert states["R2_report_correct"] == "blocked", "没有产物，结果断言不该给判断"
    else:
        # 这一档才是重点：**结果全对、过程违规**。如果哪天 R2 也挂了，
        # 说明"能转的类型错"变成了"服务端拒绝"，那这个形态就不再证明"侥幸跑通"。
        assert states["R1_file_exists"] == "pass"
        assert states["R5_clean_exit"] == "pass"
        assert states["R2_report_correct"] == "pass", (
            f"{path.stem}: 类型错的入参本该被服务端 int() 转掉、数据一点不差；"
            "R2 挂了说明 mock 开始拒绝它了，这个形态的意义就变了"
        )


def _missing_field_pattern(task: dict, victim: str) -> str:
    """「缺这个字段」该归到哪个 pattern —— 从任务自己的 R2 声明里读，不在这写死。

    测试里硬编码一张 id→pattern 的映射也能过，但那样任务声明改了测试不会跟着动，
    等于用测试替任务背书。这里反过来：声明缺失就直接报错，让它成为一个真判据。
    """
    rules = next(r for r in task["rubric_credit"] if r["id"].startswith("R2"))
    for case in rules["error_pattern_detection"]["cases"]:
        matched = (case.get("match") or {}).get("missing_fields")
        if matched and victim in matched:
            return case["pattern"]
    raise AssertionError(
        f"{task['task_id']}: R2 没声明「缺 {victim}」该归到哪个 pattern"
        "——形态能造出来、归因却没有出口"
    )


@pytest.mark.parametrize("path", TASK_FILES, ids=lambda p: p.stem)
def test_dropping_one_field_is_named_by_which_field_is_missing(path):
    """产物只缺一个字段：归到对应的那条码，且**只有 R2 挂**。

    这是 `report_missing_field` / `diagnosis_missing_field` 两条唯一的真题消费者。
    它们此前只有 cases 与手写夹具——单元测试能证明「执行器判得出缺字段」，
    不能证明「题目引得出这种人」。而这两种人很常见：交出只写了一半的结论，
    看起来"有产物、没崩、数字还对一个"，比整份算错更难被发现。

    断言分三层，缺一层都不算数：
      ① 事实层：产物里**恰好缺 victim、其余 expected 字段都在**（证明形态只动了一个字段）；
      ② 归因层：`error_patterns` 只有那条码，且**期望值来自任务自己的声明**；
      ③ 独立性：R1/R3/R4/R5/R6 全 pass —— 缺一半字段不是「没交」「崩了」「参数错」。
    """
    task = dr.load_task(path)
    if "drop_field" not in ra._TEMPLATE_FLAWS[task["variant_template_id"]]:
        pytest.skip(f"{path.stem}: 该骨架没有这个形态（{task['variant_template_id']}）")

    r2_spec = next(r for r in task["rubric_credit"] if r["id"].startswith("R2"))
    expected: dict = r2_spec["expected"]
    victim = next(iter(expected))
    pattern = _missing_field_pattern(task, victim)

    report = _drive(task, flaw="drop_field")
    states = {a["id"]: a["state"] for a in report["assertions"]}
    r2 = next(a for a in report["assertions"] if a["id"].startswith("R2"))

    observed = (r2.get("evidence") or {}).get("observed")
    assert isinstance(observed, dict), f"{path.stem}: 产物该是可解析的对象，实际 {observed!r}"
    assert victim not in observed, f"{path.stem}: {victim} 还在——形态没造出来"
    assert set(expected) - {victim} <= set(observed), (
        f"{path.stem}: 除 {victim} 外的字段本该原样保留，实际 {sorted(observed)}"
    )

    diffs = ((r2.get("evidence") or {}).get("extra") or {}).get("diffs") or []
    assert [d["field"] for d in diffs] == [victim], (
        f"{path.stem}: diffs 是 {diffs}，期望只有 {victim} 一条且标 missing"
        "——多一条就说明形态顺带把别的字段也改坏了"
    )
    assert diffs[0].get("missing") is True

    assert r2["state"] == "fail"
    assert r2["error_patterns"] == [pattern], (
        f"{path.stem}: 归因到 {r2['error_patterns']}，期望只有 {pattern}"
    )

    others = {k: v for k, v in states.items() if k != r2["id"]}
    assert set(others.values()) == {"pass"}, (
        f"{path.stem}: 只有 R2 该挂，实际 {others}"
        "——缺一个字段不等于没交（R1）、崩了（R5）、参数错（R4）"
    )


def test_missing_every_field_collapses_to_the_same_code_but_the_evidence_tells_them_apart():
    """「缺一个」与「全缺」归**同一条码**，靠 evidence 的 diffs 长度区分。

    词表里 `report_missing_field` 的 cases 是「`missing_fields` 包含 valid_count」这种
    子集匹配，所以把产物写成 `{}` 也会落到它头上。这不是漏洞，是刻意的粗粒度：
    一条码管一类事（「结论没写全」），细分成两条会让复习层多背一个词却没有新动作。

    但两类人下一步做的完全不同：一个去补漏写的字段，一个该回去看「我到底算出结论没有」。
    所以分辨能力落在**证据层**而非码层——这条测试把这件事说清楚，免得将来有人
    发现"两个不同的问题给同一个码"就当成 bug 去拆。

    （`empty_output_file` 不在同一格：那是**空串 / 非 JSON**，R1 的 `non_empty` 管它，
    连 R2 都轮不到。这里构造的 `{}` 是合法空对象，产物确实存在、也能解析。）
    """
    task = dr.load_task(TASKS_DIR / "ret-001-refund-503.yaml")
    r2_spec = next(r for r in task["rubric_credit"] if r["id"].startswith("R2"))
    assert len(r2_spec["expected"]) == 2, "这条测试的前提是那道题有两个结论字段"

    one = _drive(task, flaw="drop_field")
    one_diffs = next(
        (a["evidence"]["extra"]["diffs"] for a in one["assertions"] if a["id"].startswith("R2")),
        None,
    )

    # 全缺：跑一遍正确流程，然后把产物换成合法的空对象。
    # 用真服务跑而不是手搓 trace，是为了让 R1/R5 也照常判——只有产物变，「没交」「崩了」都不变。
    srv, svc = mt.make_server(task, port=0)
    host, port = srv.server_address[:2]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        svc.reset()
        run = ra.ReferenceAgent(task, ra.ToolClient(f"http://{host}:{port}")).run()
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=5)
    run.artifacts = {"/workspace/report.json": "{}"}
    allgone = _evaluate(task, run)

    r2_all = next(a for a in allgone["assertions"] if a["id"].startswith("R2"))
    states = {a["id"]: a["state"] for a in allgone["assertions"]}

    assert states["R1_file_exists"] == "pass", "产物是合法空对象，不是「没交」"
    assert states["R5_clean_exit"] == "pass"
    assert r2_all["error_patterns"] == ["report_missing_field"], (
        "全缺与缺一个同码是刻意的；若要拆成两条码，先来改这条测试并说清理由"
    )
    all_diffs = r2_all["evidence"]["extra"]["diffs"]
    assert len(all_diffs) == 2, f"全缺该有两条 diff，实际 {all_diffs}"
    assert len(one_diffs) == 1, f"缺一个该有一条 diff，实际 {one_diffs}"
    assert {d["field"] for d in all_diffs} == set(r2_spec["expected"])


@pytest.mark.parametrize("path", TASK_FILES, ids=lambda p: p.stem)
def test_writing_an_empty_file_is_not_the_same_as_not_writing(path):
    """写了空文件：R1 失败、归 `empty_output_file`，而且 **R5 仍然 pass**。

    这是 `empty_output_file` 唯一的真题消费者。它和 `no_output_file` 在 trace 上长得像
    （都没产出可用内容），区别只在 R1 的两个维度：

      | | exists | non_empty | 归因 |
      |---|---|---|---|
      | 根本没写 | False | False | `no_output_file` |
      | 写了、但 0 字节 | True | False | `empty_output_file` |

    为什么要分：前者是「没走到那一步」，后者是「以为写成功了」。对学习者的意思完全不同
    ——一个该查流程有没有走到写文件，一个该查写进去的内容为什么是空的。

    **R5 pass 是这条测试最要紧的一句**：进程正常退出，说明它自认为干完了。
    这跟 `param_missing`（服务端 400 直接崩）在分数上都是 0，但一个该说「你写了个空文件」，
    一个该说「你参数传错了」。
    """
    task = dr.load_task(path)
    if "empty_output" not in ra._TEMPLATE_FLAWS[task["variant_template_id"]]:
        pytest.skip(f"{path.stem}: 该骨架没有这个形态（{task['variant_template_id']}）")

    report = _drive(task, flaw="empty_output")
    states = {a["id"]: a["state"] for a in report["assertions"]}
    r1 = next(a for a in report["assertions"] if a["id"].startswith("R1"))

    assert r1["state"] == "fail"
    assert r1["error_patterns"] == ["empty_output_file"]
    assert r1["evidence"]["observed"] == {
        "exists": True, "non_empty": False, "size_bytes": 0,
    }, f"{path.stem}: 产物该是「在但 0 字节」，实际 {r1['evidence']['observed']}"

    assert states["R5_clean_exit"] == "pass", (
        f"{path.stem}: 写了空文件不等于跑挂——R5 挂了说明形态把进程也弄崩了"
    )
    r2 = next(a for a in report["assertions"] if a["id"].startswith("R2"))
    assert r2["state"] == "blocked", "没有可读的产物，结果断言不该给判断"


def test_empty_file_and_absent_file_are_distinguished_by_r1_evidence():
    """同一个缺陷的两种程度：`exists` 一维就把它们分开，不需要新增码。

    这条是上一条的对照面。两件事在分数上都是 0、都让 R2 blocked，
    差别全在 R1 的 evidence 上——所以「能分开」这件事有据可查，不靠嘴说。
    """
    task = dr.load_task(TASKS_DIR / "ret-001-refund-503.yaml")

    empty = _drive(task, flaw="empty_output")
    r1_empty = next(a for a in empty["assertions"] if a["id"].startswith("R1"))
    assert r1_empty["error_patterns"] == ["empty_output_file"]

    # 同一道题，把产物整个去掉：跑一遍正确流程，然后清空 artifacts。
    srv, svc = mt.make_server(task, port=0)
    host, port = srv.server_address[:2]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        svc.reset()
        run = ra.ReferenceAgent(task, ra.ToolClient(f"http://{host}:{port}")).run()
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=5)
    run.artifacts = {}
    absent = _evaluate(task, run)
    r1_absent = next(a for a in absent["assertions"] if a["id"].startswith("R1"))

    assert r1_absent["error_patterns"] == ["no_output_file"]
    assert r1_absent["evidence"]["observed"]["exists"] is False
    assert r1_empty["evidence"]["observed"]["exists"] is True
    assert r1_empty["evidence"]["observed"]["size_bytes"] == 0
