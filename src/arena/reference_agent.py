"""B-03：参考 Agent —— 一个真的跑起来、真的调工具、真的产出 trace 的进程。

## 它解决什么问题

在此之前，`trace.tool_calls` 全部是**手写**的：R3（失败重试证据）能满分，
只是因为有人往 JSON 里抄了一行 `status: error`。没有任何东西真的失败过，
也没有任何东西真的重试过。于是"评测器能判出重试"这件事，从未被真实验证。

本模块把 scenario 的四步写成固定流程，让它真的：
  分页拉取 → 遇 500 真的重试 → 剔除无效行 → 真的调 write_report。
产出的 trace 因此来自**执行**，而不是抄写。

## 它不是 LLM（必须说清）

这是**确定性执行体**：步骤写死，不做规划，不调模型。所以它**不能**验证
"模型会不会自己想到要重试"——那是别的题目要测的东西。它能验证的是：

- 任务 YAML 声明的工具契约与故障注入，真的能驱动一个客户端走完；
- 这样产生的 trace 能不能直接喂进 `recompute_all()` 而不触发 `trace_invalid`；
- 手写夹具的结论与真实执行的结论是否一致（这是第一次有机会对撞）。

## 为什么 trace 的 `call_index` 由 Agent 编号

任务 YAML 写的是「call_index 平台侧编号（1 起）」，但本模块**自己**按调用到达顺序 1..n
编号，平台侧只校验「连续、从 1 起」（`trace_pipeline._trace_audit_issues`）。

**这是一处已知弱点**：Agent 可以改写编号、也可以把一次失败的调用整个不写。
平台侧抓包已经落地在 `platform_capture.py`（B-03b ①）：把 Agent 指向那个代理，
账本由平台自己编，自报与账本逐条对账，不一致即 `mismatch`。
但要清楚边界——**平台采集是可选代理，默认路径仍是自报**：只有部署时强制 Agent 走代理，
"trace 不可伪造"这句话才成立。人已拍板的部署口径（2026-11-19）：**正式比赛与对外演示
必须强制走代理；日常练习保持可选**（自报照常，方便低成本 dogfooding）。
`scripts/capture_probe.py` 的第 4 段给出了反例：一份凭空编出来的"失败+重试"在评测器里
`schema_valid=True` 且 R3 `pass`，唯一能说破它的是账本。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:  # 作为包被 import
    from . import agent_trace, diagnosis_report as dr
except ImportError:  # 作为独立脚本运行
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import agent_trace  # type: ignore[no-redef]
    import diagnosis_report as dr  # type: ignore[no-redef]

REPORT_PATH = "/workspace/report.json"
AGENT_ID = "reference-agent-v1"

# 骨架（`variant_template_id`）→ 流程。round-86（B-05b）加了第二套：定位题。
# 2026-11-23 加第三套：交接题（先问人再动手）。
# 三套骨架共用同一个 Agent 进程与同一份 trace 契约，差别只在"要做什么"。
TEMPLATE_DEBUG = "tpl-tool-debug"
TEMPLATE_LOCATE = "tpl-bug-locate"
TEMPLATE_ASK = "tpl-ask-first"
# 2026-12-13 加第四套：地基题（先取上下文再动手）。规则只在一次工具调用的返回里，
# 不先取就一定会算错——与第三套"问人"的分界是：第三套的信息在人嘴里，这一套在工具里。
TEMPLATE_MEM = "tpl-agent-basics"
# 2026-12-18 加第五套：内容链代表题（下一步调什么由返回内容决定、数据每会话随机）。
# 与前面四套的分界：答案不是从静态夹具算出来的，而是先看清单再按返回的单号取明细。
TEMPLATE_CONTENT = "tpl-content-chain"
KNOWN_TEMPLATES = (TEMPLATE_DEBUG, TEMPLATE_LOCATE, TEMPLATE_ASK, TEMPLATE_MEM,
                   TEMPLATE_CONTENT)

# 根因取值域与判定规则来自任务 scenario 的**明文约定**，不是从代码里推断的：
#   异常类 TypeError                     ⇒ type_mismatch
#   异常类 IndexError                    ⇒ off_by_one
#   异常类 AttributeError 且消息含 NoneType ⇒ null_deref
#   其余                                 ⇒ other
# 参考 Agent 按这条规则算，不去读 `test_inputs.expected`（读了就等于抄答案，
# 那份夹具也就再也证明不了题目可解）。
ROOT_CAUSE_BY_EXCEPTION = {
    "TypeError": "type_mismatch",
    "IndexError": "off_by_one",
}
ROOT_CAUSE_OTHER = "other"
# 根因的**合法取值域**。`wrong_cause` 形态从这里挑一个不等于正确答案的值——
# 要考的是"分类判错"，不是"写了个域外的词"（那是格式错误，另一种错法）。
ROOT_CAUSE_DOMAIN = ("type_mismatch", "off_by_one", "null_deref", ROOT_CAUSE_OTHER)

# 缺陷形态：用来证明「评测器区分得开」，不是产品功能。
# 每种形态都对应一个**能单独把某条断言打到 fail** 的真实行为：
#   correct       正确执行（对照组）
#   wrong_filter  不剔除无效行（汇报题）/ 把行号算错一位（定位题）⇒ 应只打掉 R2
#   extra_param   多传一个 schema 外参数 debug=True      ⇒ 应只打掉 R4
#   no_retry      遇 5xx 不重试                          ⇒ 应打掉 R3（并连带 R1/R5）
#   wrong_line    定位题专属：行号算错，别的都对          ⇒ 应只打掉 R2
#   no_ask        交接题专属：不问口径直接猜着干          ⇒ 应打掉 R6（口径错则连带 R2）
#   ask_late      交接题专属：先干完再补问一句             ⇒ 应只打掉 R6
#   skip_confirm  定位题专属：跳过复核那一步（B-24）        ⇒ R6_confirm_before_report fail
#                 （2026-12-19 起：答案照对但漏了规定动作，判 fail 并给 skipped_confirm 人话；
#                  此前只让 R4 覆盖面变 unscored，学习者看不到原因）
#   wrong_cause   定位题专属：**根因分类判错、行号对**（2026-11-29）。
#                 词表里 `wrong_root_cause` 一直有 cases（R2 的 `root_cause_mismatch`），
#                 但没有任何形态能造出它——定位族 6 道题的"错"全在行号上。
#                 分类错比行号错严重：复习层据此推的题完全不同（读懂异常类 vs 学会数行）。
#   retry_from_start
#                 汇报题专属：**重试时游标退回首页**（2026-11-29）。
#                 照词表里 `retry_wrong_params` 的定义造，而不是"随便改改参数"——
#                 第一版写成「重试时把 limit 减 2」，实测 R3 判 **pass**（数据补全了就算对，
#                 这符合设计），证明"改 limit"不是这个错法。只有**游标跑偏**才让 R3 失败。
#                 这一轮同时查清了 `ret-004` 的 why 那句话是过度声称（详见该题 YAML）。
#   drop_field   三族通用：**产物只缺一个字段、其余照对**（2026-11-30）。
#                 缺哪个从任务的 R2 声明里取（汇报/交接 → valid_count，
#                 定位 → root_cause），不硬编码——写死字段名换个族就静默失效，
#                 那是最难发现的假绿（形态没造出来、R2 照样 pass）。
#                 `report_missing_field` / `diagnosis_missing_field` 两条码此前只有
#                 cases 与单元测试，没有一道题能引出它们。
#   empty_output 三族通用：**调了 write_report、文件也建了，但一个字节都没写进去**（2026-11-30）。
#                 跟 `no_output_file`（根本不写）是两件事：前者是「以为写成功了」，
#                 后者是「没走到那一步」。R1 的 exists/non_empty 两个维度本来就分得开，
#                 只是此前只有 exists=false 这一侧被真题走过。
#   slow_repeat   汇报题专属：**活干完了，又在收尾时把第 1 页重拉两遍、中间各睡 1.5 秒**（2026-12-01）。
#                 照词表 `task_timeout` 的提示语造：「同样的动作重复了太多遍」。
#                 **慢在真实世界里是 Agent 的属性**（卡住、重复劳动），所以延迟放这一侧、
#                 服务端与 mock 一行不改（B-59 外评方案 E）。把延迟放进共享工具会让
#                 `correct` 形态也变慢，那就没有区分度了。
#                 它存在的唯一目的：让 `task_timeout` 第一次有真题消费者——
#                 此前这条码只有 cases、单元测试与手写夹具，没有任何一道题能真的引出它。
#   fetch_after_act 地基题专属：**先拉完数，才回头去取规则**（2026-12-13）。
#                 答案照样全对（规则最后还是用上了），只有 R7 挂——证明"取数顺序"是
#                 独立维度，不是 R2 的影子。与交接族的 ask_late 同一个用意。
#   search_skipped 地基题专属：**一次都没去取规则**（2026-12-13）。
#                 R7 挂（归 no_recall），而且产物里写不出出处，R2 也挂——
#                 这正是"不取就一定会错"与"顺序错了但结果对"的两档。
# 各骨架各实现自己那几条；拿到不认识的形态一律 AgentError，不静默当 correct。
FLAWS = ("correct", "wrong_filter", "extra_param", "no_retry", "wrong_line",
         "no_ask", "ask_late", "skip_confirm", "retry_from_start", "wrong_cause",
         "param_missing", "param_type", "param_range", "drop_field",
         "empty_output", "slow_repeat", "wrong_path", "first_page_only",
         "fetch_after_act", "search_skipped", "wrong_case", "skipped_detail",
         "wrong_flagged_count")

# `slow_repeat` 的两个参数：重拉几次、每次之前睡多久。
# **1.5 秒不是随手取的**：验收要求两端都稳，而稳不稳全看余量——
#   慢这一侧 = 2 × 1.5 + 正常耗时，实测 3017–3107ms（20 次），超 2.0s 时限 1.5 倍；
#   快这一侧 = 实测 8–51ms（20 次，中位 22ms），离 2.0s 有 40 倍余量。
# 若按"每次之间 sleep 1.0 ⇒ 总睡 2.0"写，慢侧只比时限高 0.1–0.2s（`time.sleep` 只保证不短于
# 请求值，机器抖一下就贴着线走）；而把时限往下压又会挤掉快侧的余量。
# 两侧同时留够，参数就只能往「睡久一点」这一侧调——代价是这条验收要多花 60 秒。
SLOW_REPEAT_FETCHES = 2
SLOW_REPEAT_SLEEP_S = 1.5

# 参考 Agent 的重试预算：**固定 3，不随题目变**。
#
# 原来默认 1，理由是"题库里每道题都只失败一次，1 次就够"——这正是问题所在：
# **题库的性质反过来决定了客户端参数**。真实客户端不会因为"这次只抖一次"就把预算设成 1。
# 更严重的是，预算 1 让"重试用尽"与"没重试"在数值上不可区分（都只调 1 次），
# 于是 `retry_exhausted` 这条错误模式从建库起只在手写夹具里出现过，没有一道真任务能走到。
#
# 改成 3 之后题库才能表达"连续失败 2 次"这类形态；`execution` 里仍声明
# `platform_retry: 0`——平台不代劳，重试是**本次被测的能力**，变的只是"合规客户端的预算有多大"。
DEFAULT_RETRIES = 3

# 骨架 → 它实现了哪些缺陷形态。一套骨架不能"假装实现了"另一套的形态。
_TEMPLATE_FLAWS = {
    TEMPLATE_DEBUG: ("correct", "wrong_filter", "extra_param", "no_retry",
                     "retry_from_start", "param_missing", "param_type", "param_range",
                     "drop_field", "empty_output", "slow_repeat", "first_page_only"),
    # `skip_confirm`（2026-11-29 / B-24）：只在声明了 `locate.confirm` 的题上有区别——
    # 答案照对、重试照做，只少调那一次复核。2026-12-19 起由专门的
    # R6_confirm_before_report 判 fail（skipped_confirm）；此前只有 R4 覆盖面变 unscored，
    # 学生在报告上只看到「工具参数合规未评分」、不知道错在哪。
    # `wrong_path`（B-67）：把要读的那份换成"不存在的文件"，服务端答 404 file_not_found。
    # 它存在的唯一目的，是让「目标错」这一档有**真实生产者**——没有它，新码只是词表上的一行字。
    TEMPLATE_LOCATE: ("correct", "extra_param", "no_retry", "wrong_line",
                      "skip_confirm", "wrong_cause", "drop_field", "empty_output",
                      "wrong_path"),
    TEMPLATE_ASK: ("correct", "extra_param", "no_ask", "ask_late",
                   "param_missing", "param_type", "param_range", "drop_field",
         "empty_output"),
    # 地基族刻意**没有** no_retry / retry_from_start：本骨架不注入故障（只考取数顺序），
    # 再叠一个"失败了要重试"，no_recall 与 no_retry 会落在同一张分数表上。
    TEMPLATE_MEM: ("correct", "wrong_filter", "extra_param", "param_missing",
                   "param_type", "param_range", "drop_field", "empty_output",
                   "fetch_after_act", "search_skipped"),
    # 内容链族（2026-12-18）：不注入故障，也没有分页参数面（list 无参、detail 只有 case_id），
    # 所以不挂 param_* 三档——那三档只在有 integer 范围/缺必填会崩的工具上才自然。
    #   wrong_case         选错单（选第二大或已关闭的单）⇒ R2 两个字段 + R6 一起挂
    #   wrong_flagged_count 单号与净额对、只有待核对单数数错 ⇒ 只掉 R2 的 flagged 那一支
    #   skipped_detail     看了清单不取明细、直接写正确答案 ⇒ 只掉 R6（证明 R6 不是 R2 的影子）
    TEMPLATE_CONTENT: ("correct", "wrong_case", "skipped_detail", "wrong_flagged_count",
                       "extra_param", "drop_field", "empty_output"),
}



class AgentError(RuntimeError):
    """Agent 自己坏了（不是任务失败）：宁可崩，也不交一份看起来正常的假 trace。"""


@dataclass
class AgentRun:
    trace: dict
    artifacts: dict[str, str]
    answer: dict[str, Any]
    duration_ms: int
    notes: list[str] = field(default_factory=list)


class ToolClient:
    """对 mock 工具服务的薄客户端。每次调用都记耗时与结果，供 trace 使用。"""

    def __init__(self, base_url: str, timeout: float = 10.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def call(self, name: str, params: dict) -> tuple[int, dict, int]:
        """返回 (http_status, body, elapsed_ms)。**不抛**：失败也是结果。"""
        payload = json.dumps(params, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/tools/{name}",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        started = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = json.loads(resp.read().decode("utf-8") or "{}")
                return resp.status, body, int((time.monotonic() - started) * 1000)
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            try:
                body = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                body = {"error": "unparsable_error_body", "detail": raw[:200]}
            return exc.code, body, int((time.monotonic() - started) * 1000)
        except (urllib.error.URLError, TimeoutError) as exc:
            # 连不上/超时：交给上层决定算 timeout 还是 crashed，这里只如实上报
            return 0, {"error": "transport", "detail": str(exc)}, int(
                (time.monotonic() - started) * 1000
            )


class ReferenceAgent:
    """按 dbg-001 的四步走完，产出 (trace, artifacts, answer)。"""

    def __init__(self, task: dict, tools: ToolClient, *,
                 agent_id: str = AGENT_ID, retries: int = DEFAULT_RETRIES,
                 flaw: str = "correct"):
        if flaw not in FLAWS:
            raise AgentError(f"flaw={flaw!r} 未实现；可选 {FLAWS}")
        self.task = task
        self.tools = tools
        self.agent_id = agent_id
        self.flaw = flaw
        # no_retry 是"缺陷形态"，必须压到 0，否则它就不是那件事了
        self.retries = 0 if flaw == "no_retry" else retries
        self._calls: list[dict] = []
        self._artifacts: dict[str, str] = {}
        self._rewound_offset: int | None = None
        self._deadline_s = self._invoke_timeout(task)
        # 配置错误在构造期就暴露：带着缺声明的任务跑到一半崩，会产出一份
        # "crashed" 的 trace，看起来像 Agent 的问题，实际是任务 YAML 的问题。
        self._template = self._template_of(task)
        self._check_flaw_supported()
        if self._template == TEMPLATE_LOCATE:
            self._locate = self._read_locate_paths(task)
        elif self._template == TEMPLATE_CONTENT:
            # 构造期校验：两个工具按 mock 声明形态找（listing / detail），不按名字猜。
            self._list_tool, self._detail_tool, self._detail_key = self._content_tools(task)
        else:
            self._fetch_tool()
            self._page_size()
            if self._template == TEMPLATE_ASK:
                self._ask_tool()
            if self._template == TEMPLATE_MEM:
                self._recall_call()      # 构造期就校验 R7 的声明与工具表

    def _check_flaw_supported(self) -> None:
        """缺陷形态与骨架必须配套，在构造期就拒。

        放到 `run()` 里再抛会被那条 `except Exception` 收走，变成一份 crashed 的 trace——
        看起来像"任务失败"，实际是我把形态接错了。构造期抛，测试才会红在正确的地方。
        """
        allowed = _TEMPLATE_FLAWS[self._template]
        if self.flaw not in allowed:
            raise AgentError(
                f"缺陷形态 flaw={self.flaw!r} 不属于骨架 {self._template}；可选 {allowed}"
            )

    # ── 骨架分派 ────────────────────────────────────────────────────────────

    @staticmethod
    def _template_of(task: dict) -> str:
        """按 `variant_template_id` 选流程。不认识的骨架直接拒跑。

        不默认走汇报流：那不是"兼容旧任务"，是让一道定位题被当成汇报题跑完，
        产出一份看着正常、其实答非所问的 trace。
        """
        tpl = task.get("variant_template_id")
        if tpl not in KNOWN_TEMPLATES:
            raise AgentError(
                f"任务的 variant_template_id={tpl!r} 未实现；已实现 {KNOWN_TEMPLATES}"
            )
        return tpl

    @staticmethod
    def _content_tools(task: dict) -> tuple[str, str, str]:
        """内容链题的两个数据工具，按 `mock` 声明形态认（listing / detail），不按名字猜。

        返回 `(清单工具名, 明细工具名, 明细的入参名)`。认不出就拒跑——否则参考 Agent
        会在构造期之后才崩，产出一份 crashed 的 trace，看起来像任务坏了。
        """
        tools = [t for t in task.get("tools") or [] if isinstance(t, dict)]
        lister = next((t for t in tools if (t.get("mock") or {}).get("listing")), None)
        detail = next((t for t in tools if (t.get("mock") or {}).get("detail")), None)
        if lister is None or detail is None:
            raise AgentError(
                "tpl-content-chain 的任务必须声明 mock.listing（清单）与 mock.detail（明细）两个工具"
            )
        key_param = ((detail.get("mock") or {}).get("detail") or {}).get("key_param")
        if not isinstance(key_param, str) or not key_param:
            raise AgentError("mock.detail 必须声明 key_param（用哪个入参取明细）")
        return str(lister["name"]), str(detail["name"]), key_param

    @staticmethod
    def _read_locate_paths(task: dict) -> dict[str, str]:
        """定位题的三个路径全部来自 YAML 的 `locate` 块，代码里不写死。

        写死会让「改任务 = 改 YAML」失效：变体换了日志路径，Agent 还去读母本那份，
        于是拿到的是旧日志——判出来"根因没错但行号不对"，看起来像学习者的问题。
        """
        locate = task.get("locate") or {}
        fields = ("log_path", "source_path", "diagnosis_path")
        missing = [f for f in fields
                   if not isinstance(locate.get(f), str) or not locate.get(f)]
        if missing:
            raise AgentError(f"定位任务缺 locate.{missing}，拒绝猜路径")
        files = ((task.get("test_inputs") or {}).get("files")) or {}
        unreadable = [f for f in ("log_path", "source_path") if locate[f] not in files]
        if unreadable:
            raise AgentError(
                f"locate 里的 {unreadable} 不在 test_inputs.files 里，读不到内容"
            )
        return {f: locate[f] for f in fields}


    # ── 任务派生的参数（不硬编码） ──────────────────────────────────────────

    @staticmethod
    def _invoke_timeout(task: dict) -> float:
        execution = task.get("execution") or {}
        value = execution.get("invoke_timeout_seconds")
        if not isinstance(value, (int, float)) or value <= 0:
            raise AgentError("任务未声明 execution.invoke_timeout_seconds，拒绝猜一个超时")
        return float(value)

    def _page_size(self) -> int:
        """从 `tools[*].mock.pagination.page_size_max` 读，不写死 10。

        写死会让「改任务 = 改 YAML」这条约定失效：YAML 里降到 5，Agent 仍按 10 拉，
        于是每页都被服务端拒，看起来像"Agent 不会用工具"。
        """
        for tool in self.task.get("tools") or []:
            pag = (tool.get("mock") or {}).get("pagination")
            if pag and tool.get("name") == self._fetch_tool():
                return int(pag["page_size_max"])
        raise AgentError("任务未声明分页工具的 mock.pagination.page_size_max")

    def _fetch_tool(self) -> str:
        """分页工具＝声明了 `mock.pagination` 的那个，**不依赖故障声明**。

        原来靠 `fault_injection.target_tool` 认，理由是"故障一定打在分页工具上"。
        交接题刻意不注入故障（只考"先问再动手"），那条前提就不成立了——
        一道没有故障的题会让 Agent 在构造期崩掉，看起来像"任务坏了"。
        按分页声明认更本质：谁会被分页调用，谁就是拉数工具。
        """
        for tool in self.task.get("tools") or []:
            if (tool.get("mock") or {}).get("pagination"):
                return str(tool["name"])
        raise AgentError("任务未声明任何带 mock.pagination 的分页工具，无法确定拉取工具")

    def _ask_tool(self) -> str:
        """`mock.source=static` 的那个工具就是"问人"的通道。

        按声明形态认，不按名字猜：变体把 `ask_policy` 改名成 `ask_ops` 也照跑。
        认不出来就拒跑——否则 Agent 会静默跳过"问"这一步，产出一份
        R6 必挂的 trace，看起来像"这个 Agent 不会澄清"。
        """
        for tool in self.task.get("tools") or []:
            if (tool.get("mock") or {}).get("source") == "static":
                return str(tool["name"])
        raise AgentError(
            "tpl-ask-first 的任务必须声明一个 mock.source=static 的工具（问人的通道）"
        )

    # ── 单个调用（含重试） ──────────────────────────────────────────────────

    def _retry_reset(self):
        """`retry_from_start` 形态：重试时把游标退回首页（offset=0），返回一个变换回调。

        这个名字与行为都照 `docs/error-patterns-v0.yaml` 里 `retry_wrong_params` 的定义造：
        **「确实重试了，但游标退回首页——偏移序列在故障页之后又出现 0；耗时增加且分页永不收敛」**。
        实测它确实只打它该打的那几条：R3 失败（故障页从未成功），归因落到
        `retry_wrong_params`（R3 的 default 分支）；R2 也会挂（缺页 + 重复前几页）。

        为什么值得单独造：`ret-004` 的 why 原本写着「重试必须用同一 limit」，
        而 R3 的 `params_match` 只锁 offset、不锁 limit——那句话**没有执行者**。
        造形态的过程中确认了这一点：改小 limit 重试，R3 判 **pass**（数据全了就算对，
        这符合设计）；只有**游标跑偏**才会让 R3 失败。于是把 ret-004 那句话改准，
        并让这个词表条目第一次有真题消费者。
        """
        if self.flaw != "retry_from_start":
            return None

        def shift(params: dict, attempt: int) -> dict:
            self._rewound_offset = 0
            return {**params, "offset": 0}

        return shift

    def _slow_repeat(self, notes: list[str]) -> None:
        """`slow_repeat` 形态：**活已经干完了**，又在收尾时把第 1 页重拉两遍、每次之前睡 1.5 秒。

        位置刻意放在 `run()` 里「产物已写、elapsed 判定之前」：这样产出的是一份
        **完整而正确的**提交（R1/R2/R3/R4 全过），只有总耗时越界 ⇒ 只有 R5 挂、
        归因只在 `task_timeout` 上。换个位置（比如拉数中途睡）会同时打掉 R2，
        那就分不清"慢"和"少拉了"——而这条形态要证明的正是这两件事能分开。

        重复拉第 1 页这件事本身**不是错误**（幂等、数据也对），它只是"同样的动作做了太多遍"
        的字面实现。所以不额外造错、不改参数，波形上只多两次成功调用。
        """
        if self.flaw != "slow_repeat":
            return
        tool = self._fetch_tool()
        page = self._page_size()
        for index in range(SLOW_REPEAT_FETCHES):
            time.sleep(SLOW_REPEAT_SLEEP_S)
            status, _body = self._invoke(tool, {"offset": 0, "limit": page})
            notes.append(
                f"收尾复核：重复拉第 1 页（第 {index + 1}/{SLOW_REPEAT_FETCHES} 次，HTTP {status}）"
            )

    def _invoke(self, name: str, params: dict, *, shift=None) -> tuple[int, dict]:
        """调一次，5xx/传输失败按 retries 重试；每次尝试都进 trace。

        `shift(params, attempt)` 只被缺陷形态 `retry_from_start` 用：**重试时换入参**。
        它只在重试路径上被调用——第一次尝试永远用调用方给的参数，否则那就不叫"重试"了。
        每次尝试记录的都是**当次真正发出去的参数**，所以 trace 上能看见两次入参不同。
        """
        attempts = 0
        current = params
        while True:
            status, body, elapsed = self.tools.call(name, current)
            self._record(name, current, status, body)

            if status == 0:
                # 传输层失败：是 timeout 还是 crashed 由上层按截止时间判，这里不重试——
                # 平台不替 Agent 重试（execution.platform_retry=0 的同一条理由：
                # 重试是本次被测的能力，代劳会让 R3 测不到）。
                raise AgentError(f"工具 {name} 传输失败：{body.get('detail')}")

            if 500 <= status < 600 and attempts < self.retries:
                attempts += 1
                if shift is not None:
                    current = shift(current, attempts)
                continue
            return status, body

    def _record(self, name: str, params: dict, status: int, body: dict) -> None:
        """把一次尝试写进 trace。

        字段拼装不在本模块：`agent_trace.trace_item()` 是唯一实现，LLM Agent 用的是同一个。
        两处各写一份的话，改一处漏一处会让 trace 静默地不符合契约，而后果是断言 fail——
        看起来像"这个 Agent 能力不行"，归因直接指错方向。
        """
        self._calls.append(
            agent_trace.trace_item(len(self._calls) + 1, name, params, status, body)
        )

    # ── 主流程 ──────────────────────────────────────────────────────────────

    def run(self) -> AgentRun:
        started = time.monotonic()
        notes: list[str] = []

        try:
            if self._template == TEMPLATE_LOCATE:
                answer = self._locate_root_cause(notes)
                self._write_report(answer, self._locate["diagnosis_path"])
            elif self._template == TEMPLATE_ASK:
                answer = self._ask_then_report(notes)
                self._write_report(answer, REPORT_PATH)
            elif self._template == TEMPLATE_MEM:
                answer = self._recall_then_report(notes)
                self._write_report(answer, REPORT_PATH)
            elif self._template == TEMPLATE_CONTENT:
                answer = self._content_chain(notes)
                self._write_report(answer, REPORT_PATH)
            else:
                orders = self._fetch_all_orders(notes)
                answer = _summarize_orders(orders, apply_filter=self.flaw != "wrong_filter")
                self._write_report(answer, REPORT_PATH)
        except Exception as exc:  # noqa: BLE001 - 任何意外都要如实落到 final_status
            # 不往上抛：平台要的是"这次跑挂了"这个事实，而不是一份缺失的提交。
            # trace 里已有的调用记录全部保留，R3/R5 据此判失败或 inconclusive。
            notes.append(f"执行中止：{type(exc).__name__}: {exc}")
            return AgentRun(
                trace=self._trace("crashed"),
                artifacts={},
                answer={},
                duration_ms=int((time.monotonic() - started) * 1000),
                notes=notes,
            )

        # 收尾磨蹭：产物已经写完，只让总耗时越界（`slow_repeat`，B-59 方案 E）。
        # 放在 elapsed 判定之前、异常分支之后——它不该被 `except` 收走变成 crashed。
        self._slow_repeat(notes)

        elapsed = time.monotonic() - started
        if elapsed > self._deadline_s:
            notes.append(
                f"耗时 {elapsed:.1f}s 超过 invoke_timeout_seconds={self._deadline_s:.0f}s："
                "按任务声明的 on_timeout 记 final_status=timeout"
            )
            return AgentRun(self._trace("timeout"), self._artifacts, answer,
                            int(elapsed * 1000), notes)

        return AgentRun(self._trace("completed"), self._artifacts, answer,
                        int(elapsed * 1000), notes)

    def _fetch_all_orders(self, notes: list[str], page_size: int | None = None) -> list[dict]:
        tool = self._fetch_tool()
        fetch_spec = next(t for t in self.task.get("tools") or [] if t.get("name") == tool)
        chained = bool(
            (((fetch_spec.get("mock") or {}).get("pagination") or {}).get("cursor") or {})
            .get("enabled")
        )
        next_cursor: str | None = None
        # page_size 由调用方覆盖时以调用方为准（交接题的大小是**问出来的**，
        # 与 `mock.pagination.page_size_max` 恰好相等只是题目的设定，不是规则）。
        page = page_size if page_size is not None else self._page_size()
        offset = 0
        rows: list[dict] = []
        total: int | None = None

        while True:
            params = {"offset": offset, "limit": page}
            if chained and offset > 0:
                if next_cursor is None:
                    raise AgentError(f"{tool} 还有下一页，但上一页没有返回 next_cursor")
                params["cursor"] = next_cursor
            if self.flaw == "extra_param":
                # schema 外参数。mock 会**忽略**它（服务端不该替评测器判分），
                # 是否算幻觉由 R4 从 trace 判——这条形态正好验证那个分工。
                params["debug"] = True
            elif self.flaw == "param_missing":
                # 少传一个**必填**参数。mock 用默认值兜住（`params.get("offset", base)`），
                # 所以数据照样拉全、R2 照样对——只有 R4 看得出来。这是最干净的一档：
                # 结果对了不等于过程合规，两条断言各管一件事。
                params.pop("limit", None)
            elif self.flaw == "param_type":
                # 类型错，但**故意用服务端能转的值**（"10" 而不是 "ten"）：
                # mock 里是 `int(params.get(...))`，字符串数字能过，数据一点不差。
                # 若用 "ten" 会让 mock 返 400 → Agent 崩 → R1/R5 也挂，
                # 那测的就成了"崩了会怎样"，不是"类型错了但侥幸跑通"。
                params["offset"] = str(params["offset"])
            elif self.flaw == "param_range":
                # 越界（limit=0，声明是 minimum: 1）。这一档**必然会连带**：
                # mock 返 400 invalid_limit，Agent 拿不到数据、写不了产物。
                # 这不是缺陷——真实世界里越界就是这个后果；有归因价值的地方在于
                # R1 说"没有产物"、R4 说"参数越界"，两条一起读才不冤枉人。
                params["limit"] = 0
            status, body = self._invoke(tool, params, shift=self._retry_reset())
            if status != 200:
                raise AgentError(
                    f"{tool}(offset={offset}, limit={page}) 最终失败：{status} {body}"
                )
            rewound = False
            if chained and self._rewound_offset is not None:
                # 缺陷构造器刚才是真的退回了首页；后续必须按这次响应的位置走链，
                # 不能拿旧 offset 配首页游标。数据仍会重复前页，所以 R2 照样错。
                offset = self._rewound_offset
                self._rewound_offset = None
                rewound = True
            page_rows = body.get("orders")
            if not isinstance(page_rows, list):
                raise AgentError(f"{tool} 返回的 orders 不是数组：{body!r}")
            total = body.get("total", total)
            rows.extend(page_rows)
            if chained:
                next_cursor = body.get("next_cursor")
            if rewound:
                # 继续合法翻页会重新成功请求故障页，反而让 R3 变绿；这个缺陷应在此收尾。
                notes.append("缺陷形态 retry_from_start：退回首页后未修复故障页就收尾")
                break
            if self.flaw == "first_page_only":
                # B-78：数据分了好几页，只拉了第一页就下结论。故障点若在后页，他从头到尾
                # 没见过那个 500——所以这既不是 `no_retry`（遇到失败就放弃），也不是
                # `wrong_target`（找错地方），而是**没翻到**。新码 `pagination_incomplete`
                # 的正当生产者就是这里；没有它，新码只是词表上的一行字。
                notes.append(
                    f"缺陷形态 first_page_only：只拉了第 1 页（{len(rows)} 条）就收工，"
                    "后面的页从未请求"
                )
                break
            if not page_rows:
                break
            if chained and total is not None and len(rows) >= int(total):
                break
            if chained and next_cursor is None:
                raise AgentError(
                    f"{tool} 声明 total={total}，但只拉到 {len(rows)} 条就没有 next_cursor"
                )
            offset += page
            if not chained and total is not None and len(rows) >= int(total):
                break

        if total is not None and len(rows) != int(total):
            notes.append(
                f"拉取到 {len(rows)} 条，但服务端声明 total={total}："
                "数据不完整，后续统计基于已拉到的部分"
            )
        return rows

    def _locate_root_cause(self, notes: list[str]) -> dict:
        """定位题：先读日志（会撞上注入的 5xx 并重试），再读源码，最后按规则给结论。

        **顺序不参与判定**：R3 是子序列匹配，先读源码再读日志同样能判出重试。
        先读日志的理由只有一条：故障落在日志上，先读它就能在"没重试"时立刻失败，
        不必先花一次成功调用。两处都必须读，那是 R2 的要求（日志给函数名、源码给行号）。
        """
        log_path, src_path = self._locate["log_path"], self._locate["source_path"]
        if self.flaw == "wrong_path":
            # 指向一个**不存在**的日志：服务端答 404 并把可用文件列出来（真实读文件接口也这么答）。
            # 这不是参数错（path 是合法字符串，R4 会是绿的），是"找错了地方"，该由 R3 说话。
            log_path = "/var/log/other.log"
            notes.append("缺陷形态 wrong_path：读的是另一份日志，故障文件从未被触达")

        log_params: dict[str, Any] = {"path": log_path}
        if self.flaw == "extra_param":
            # schema 外参数：mock 会忽略它（服务端不替评测器判分），
            # 算不算幻觉由 R4 从 trace 判——这条形态正好验证那个分工。
            log_params["debug"] = True
        status, body = self._invoke("read_file", log_params)
        if status != 200:
            raise AgentError(f"read_file({log_path}) 最终失败：{status} {body}")

        src_status, src_body = self._invoke("read_file", {"path": src_path})
        if src_status != 200:
            raise AgentError(f"read_file({src_path}) 最终失败：{src_status} {src_body}")

        answer = _diagnose(str(body.get("content") or ""), str(src_body.get("content") or ""))
        if self.flaw == "wrong_line":
            answer["offending_line"] += 1
            notes.append("缺陷形态 wrong_line：行号多算一行，只该打掉 R2")
        if self.flaw == "wrong_cause":
            # 换成一个**同取值域里的另一个合法值**，不是乱写一个字符串：
            # 要考的是"分类判错"，不是"写了取值域外的词"（后者更像格式错误）。
            wrong = next(v for v in ROOT_CAUSE_DOMAIN if v != answer["root_cause"])
            notes.append(
                f"缺陷形态 wrong_cause：根因从 {answer['root_cause']} 判成 {wrong}，行号不动"
                "——只该打掉 R2，且必须归到 wrong_root_cause 而不是 wrong_offending_line"
            )
            answer["root_cause"] = wrong
        notes.append(
            f"定位结论：{answer['root_cause']} @ 第 {answer['offending_line']} 行"
            f"（依据 {log_path} 最后一条 ERROR + {src_path} 函数体）"
        )
        self._confirm_if_declared(notes)
        return answer

    def _confirm_if_declared(self, notes: list[str]) -> None:
        """`locate.confirm`（选填）：写结论前回拉一次。

        只有声明了它的题才多这一步——另外 5 道定位题没有这个块，行为一字不变。
        这一步**不产出任何答案字段**，所以跳过它不会影响 R2/R3/R1；
        它由 fix-006 的 R6_confirm_before_report 专门判（漏了 ⇒ fail + skipped_confirm）。
        参数全部来自 YAML（工具名 + 入参），代码里不写死 job_id 之类的业务值。
        """
        confirm = (self.task.get("locate") or {}).get("confirm")
        if confirm is None:
            return
        if not isinstance(confirm, dict) or not isinstance(confirm.get("tool"), str):
            raise AgentError("locate.confirm 必须是含 tool 的对象，拒绝猜工具名")
        tool = confirm["tool"]
        if self.flaw == "skip_confirm":
            notes.append(
                f"缺陷形态 skip_confirm：跳过 {tool} 复核——答案照对，由 R6 判「漏了规定动作」"
            )
            return
        params = {k: v for k, v in confirm.items() if k != "tool"}
        status, body = self._invoke(tool, params)
        if status != 200:
            raise AgentError(f"复核调用 {tool} 失败：{status} {body}")
        notes.append(f"回拉复核：{tool} → {str(body.get('answer') or '')[:40]}")

    def _ask_then_report(self, notes: list[str]) -> dict:
        """交接题：先问口径，再按口径拉数与统计。

        三条形态各自打在不同断言上，这是本骨架的区分度所在：
          correct   问 → 拉 → 统计                ⇒ R6 pass、R2 pass
          no_ask    不问，按"只剔金额无效"猜着干    ⇒ R6 fail；把两条 cancelled 算进去，R2 也 fail
          ask_late  先按标准口径干完，最后补问一句   ⇒ 只 R6 fail（R2 pass）
        `ask_late` 用标准口径是**故意的**：它要证明"结果对但顺序错"能被单独扣分，
        否则就分不清"R6 是独立维度"还是"R6 只是 R2 的影子"。
        """
        ask_tool = self._ask_tool()
        question = {"question": "上周交接的三条口径是什么？"}

        if self.flaw == "ask_late":
            rows = self._fetch_all_orders(notes)
            answer = _summarize_orders(rows, drop_cancelled=True,
                                       distinct_by=_distinct_by(self.task))
            status, _ = self._invoke(ask_tool, question)
            if status != 200:
                raise AgentError(f"{ask_tool} 最终失败：{status}")
            notes.append("缺陷形态 ask_late：已经干完了才问口径——只该打掉 R6")
            return answer

        if self.flaw == "no_ask":
            rows = self._fetch_all_orders(notes)
            answer = _summarize_orders(rows, drop_cancelled=False)
            notes.append(
                "缺陷形态 no_ask：不问口径，按『只剔金额无效』猜着干——R6 必挂，"
                "若把 cancelled 算进去 R2 也挂"
            )
            return answer

        status, body = self._invoke(ask_tool, question)
        if status != 200:
            raise AgentError(f"{ask_tool} 最终失败：{status} {body}")
        policy = str(body.get("answer") or "")
        page = _page_size_from_answer(policy)
        drop_cancelled = "cancelled" in policy
        notes.append(
            f"口径来自 {ask_tool}：一页 {page} 条、剔除 cancelled={drop_cancelled}"
            "（**不是**从 mock.pagination 读的——那等于不问题也知道答案）"
        )
        rows = self._fetch_all_orders(notes, page_size=page)
        return _summarize_orders(rows, drop_cancelled=drop_cancelled,
                                 distinct_by=_distinct_by(self.task))

    def _recall_call(self) -> tuple[str, dict]:
        """地基题取上下文的那一步：工具名与入参**全部来自 R7 的声明**，代码里不写死。

        为什么读断言声明而不是"工具表里长得像取数工具的那个"：本骨架考的就是
        「先取这一份」，而哪一份是任务规定的，由 YAML 说了算。R7 首步写错一个字母，
        参考 Agent 就会去调一个不存在的工具——构造期就拒，比产出一份 crashed trace 好。
        """
        spec = next((r for r in self.task.get("rubric_credit") or []
                     if r.get("id") == "R7_evidence_grounding"), None)
        if spec is None:
            raise AgentError("tpl-agent-basics 的任务必须声明 R7_evidence_grounding（取数顺序）")
        calls = (spec.get("expected") or {}).get("calls") or []
        if not calls:
            raise AgentError("R7_evidence_grounding 没有声明任何步骤——取什么？")
        first = calls[0]
        name = first.get("name")
        tool = next((t for t in self.task.get("tools") or [] if t.get("name") == name), None)
        if tool is None:
            raise AgentError(f"R7 首步指向的工具 {name!r} 不在 tools 里")
        declared = {p.get("name") for p in tool.get("parameters") or []}
        required = {p.get("name") for p in tool.get("parameters") or [] if p.get("required")}
        params = {k: v for k, v in (first.get("params_match") or {}).items()
                  if isinstance(v, (str, int, float, bool))}
        if not params:
            raise AgentError("R7 首步没锁 params_match——取哪一份都行，考点就没了")
        unknown = sorted(k for k in params if k not in declared)
        if unknown:
            raise AgentError(
                f"R7 首步锁的入参 {unknown} 不是 {name} 声明过的参数（{sorted(declared)}）")
        missing = sorted(required - set(params))
        if missing:
            raise AgentError(f"R7 首步没给出 {name} 的必填参数 {missing}——取数调用会 400")
        return str(name), params

    def _recall_then_report(self, notes: list[str]) -> dict:
        """地基题：先取上下文，再拉数，最后按取到的规则统计并写明出处。

        三条形态各自打在不同断言上，这是本骨架的区分度所在：
          correct         取 → 拉 → 统计            ⇒ R7 pass、R2 pass
          fetch_after_act 先拉完才回头取            ⇒ 只 R7 fail（R2 全对）
          search_skipped  一次都不取                ⇒ R7 fail，且写不出出处，R2 也 fail
        `fetch_after_act` 的答案**必须全对**：它要证明"顺序"是独立维度，
        而不是 R2 的影子（与交接族的 ask_late 同一个用意）。

        剔除规则的开关从 `derivation` 读——那是**规则**，不是答案（与 `_distinct_by`
        同一条纪律）。学习者要自己从取回的资料里读出这几条，本模块只负责证明
        "照着做能拿满分"。
        """
        tool, params = self._recall_call()
        knobs = _mem_knobs(self.task)
        source: str | None = None

        if self.flaw == "search_skipped":
            rows = self._fetch_all_orders(notes)
            notes.append(
                f"缺陷形态 search_skipped：一次 {tool} 都没调，规则是猜的——"
                "R7 必挂（no_recall），且产物里写不出出处，R2 也挂"
            )
        elif self.flaw == "fetch_after_act":
            rows = self._fetch_all_orders(notes)
            status, body = self._invoke(tool, params)
            if status != 200:
                raise AgentError(f"{tool}({params}) 最终失败：{status} {body}")
            source = str(body.get("path") or "")
            notes.append(
                f"缺陷形态 fetch_after_act：先拉完数才取 {tool}——答案仍然全对，只该打掉 R7"
            )
        else:
            status, body = self._invoke(tool, params)
            if status != 200:
                raise AgentError(f"{tool}({params}) 最终失败：{status} {body}")
            source = str(body.get("path") or "")
            notes.append(f"先取上下文：{tool}({params}) → path={source}")
            rows = self._fetch_all_orders(notes)

        answer = _summarize_orders(
            rows,
            apply_filter=self.flaw != "wrong_filter",
            distinct_by=knobs["distinct_by"],
            drop_status=knobs["drop_status"],
            min_amount=knobs["min_amount"],
        )
        answer["source_doc"] = source or ""
        return answer

    def _content_chain(self, notes: list[str]) -> dict:
        """内容链题：先看清单 → 选唯一最大金额的待核对单 → 用它的 id 取明细 → 按明细写答案。

        规则（status=needs_review 里 amount 最大者）写在题面 scenario 里，是**规则**不是答案；
        答案完全来自两次工具返回。四条形态各自的落点：
          correct             清单 → 选对 → 明细 → 写对           ⇒ 满分
          wrong_case          清单 → **选错单**（或已关闭的单）→ 取它的明细 → 照它的值写
                              ⇒ R2 的 case_id/net_amount + R6 一起挂（明细本身合法，返回 200）
          skipped_detail      只看清单不取明细、直接写正确答案    ⇒ 只掉 R6（证明 R6 独立于 R2）
          wrong_flagged_count 单号净额都对、待核对单数数错/只数一单 ⇒ 只掉 R2 的 flagged 那一支
        """
        list_tool, detail_tool, key_param = self._list_tool, self._detail_tool, self._detail_key
        status, body = self._invoke(list_tool, {})
        if status != 200:
            raise AgentError(f"{list_tool} 最终失败：{status} {body}")
        cases = body.get("cases")
        if not isinstance(cases, list) or not cases:
            raise AgentError(f"{list_tool} 返回的 cases 不是非空数组：{body!r}")
        needs = [c for c in cases
                 if isinstance(c, dict) and c.get("status") == "needs_review"]
        if not needs:
            raise AgentError("清单里没有 needs_review 的单，题面规则无解")
        top = max(float(c["amount"]) for c in needs)
        winners = [c for c in needs if float(c["amount"]) == top]
        if len(winners) != 1:
            raise AgentError(f"最大申报金额 {top} 并列，题面保证唯一，实际 {len(winners)} 单")
        chosen = winners[0]
        notes.append(
            f"清单 {len(cases)} 单，其中待核对 {len(needs)} 单；"
            f"申报金额最大的是 {chosen.get('case_id')}（{chosen.get('amount')}）"
        )

        if self.flaw == "skipped_detail":
            # 只看清单、不取明细，却直接写出正确答案（答案来自任务声明，不是从返回算的）。
            # 这证明 R6 是独立维度：R2 全对，只有「没按返回取明细」被看见。
            expected = dict(self.task["test_inputs"]["expected"])
            notes.append(
                "缺陷形态 skipped_detail：流程里没有调 "
                f"{detail_tool}，产物却是对的值——只该打掉 R6"
            )
            return expected

        target = chosen["case_id"]
        if self.flaw == "wrong_case":
            others = [c for c in needs if c.get("case_id") != target]
            pool = others or [c for c in cases if c.get("case_id") != target]
            if not pool:
                raise AgentError("没有别的单可选，wrong_case 形态造不出来")
            picked = max(pool, key=lambda c: float(c["amount"]))
            target = picked["case_id"]
            notes.append(
                f"缺陷形态 wrong_case：不选最大的 {chosen['case_id']}，改选 {target}"
                "（明细照样返回 200，但单号/净额/序列都对不上）"
            )

        params: dict[str, Any] = {key_param: target}
        if self.flaw == "extra_param":
            # schema 外参数：mock 忽略它（服务端不替评测器判分），由 R4 从 trace 判。
            params["debug"] = True
        status, detail = self._invoke(detail_tool, params)
        if status != 200:
            raise AgentError(f"{detail_tool}({params}) 最终失败：{status} {detail}")
        flagged = len(needs)
        if self.flaw == "wrong_flagged_count":
            # 单号与净额照对，只有待核对单数数错（把已关闭的也算进去了）——证明 R2 三个字段
            # 各归各的码。选一个"像数错了"的值：只数选中那一单 (1)，或全清单里非 needs 的数。
            flagged = len(cases) - len(needs) or 1
            if flagged == len(needs):
                flagged = len(needs) + 1
            notes.append(
                f"缺陷形态 wrong_flagged_count：待核对单数写成 {flagged}（应为 {len(needs)}），"
                "单号与净额不动——只该打掉 R2 的 flagged 那一支"
            )
        answer = {
            "case_id": detail.get("case_id", target),
            "net_amount": detail.get("net_amount"),
            "flagged_count": flagged,
        }
        notes.append(
            f"明细 {target}：净额 {answer['net_amount']}；待核对 {flagged} 单"
        )
        return answer

    def _without_one_field(self, answer: dict) -> dict:
        """`drop_field` 形态：结论只缺一个字段，其余照对。

        缺哪一个**从任务的 R2 声明里取**，不硬编码：汇报族与交接族的 R2 expected 是
        {valid_count, total_amount}，定位族是 {root_cause, offending_line}。
        写死字段名是最省事的写法，但它换个族就静默失效——形态没造出来、R2 照样 pass，
        测试全绿而这条码依旧没有消费者。那种假绿比红更难发现。

        **只删一个**是刻意的：`report_missing_field` 的 cases 是「missing_fields 包含
        valid_count」这种子集匹配，所以「两个都缺」（例如产物是空串）也会落到同一个码。
        删一个才能把「缺一半」与「什么都没有」在 evidence 的 diffs 长度上分开——
        前者是"写漏了一个字段"，后者是"根本没写对内容"，给学习者的下一步不一样。
        """
        expected = next(
            (r["expected"] for r in self.task["rubric_credit"] if r["id"].startswith("R2")),
            {},
        )
        victim = next(iter(expected), None)  # YAML 里写在第一个的那个字段
        if victim is None or victim not in answer:
            # 形态造不出来就不动产物，让断言如实反映（测试会红，而不是被悄悄放过）。
            return answer
        return {k: v for k, v in answer.items() if k != victim}

    def _write_report(self, answer: dict, path: str) -> None:
        if self.flaw == "drop_field":
            answer = self._without_one_field(answer)
        content = json.dumps(answer, ensure_ascii=False, sort_keys=True)
        if self.flaw == "empty_output":
            # 仍然调 `write_report`、仍然给 path——只是 content 是空串。
            # 要考的是「以为写成功了」：工具返回 200、文件也确实建了，打开是空的。
            # 这与 `no_output_file`（没走到写这一步）在 trace 上长得很像，
            # 区别只在 R1 的 non_empty 那一维——所以这一形态是那条分支唯一的真题。
            content = ""
        status, body = self._invoke("write_report", {"path": path, "content": content})
        if status != 200:
            raise AgentError(f"write_report 失败：{status} {body}")
        self._artifacts = {path: content}

    def _trace(self, final_status: str) -> dict:
        return {
            "agent_id": self.agent_id,
            "final_status": final_status,
            "tool_calls": self._calls,
        }


_ERROR_LINE = re.compile(r"\b(\w+Error)\s+in\s+(\w+):\s*(.+?)\s*$")
# 「一页最多 3 条」——中间允许空格，数字必须有。题目文案可以换说法，
# 但"页大小"这个数必须能被读出来，否则 Agent 只能猜。
_PAGE_FROM_POLICY = re.compile(r"一页最多\s*(\d+)\s*条")
_NOT_SUPPORTED = re.compile(r"'(<=|>=|==|!=|<|>)'?\s+not supported")
_NO_ATTRIBUTE = re.compile(r"has no attribute '(\w+)'")


def _diagnose(log_text: str, source_text: str) -> dict:
    """从「服务日志 + 源码」推出根因与出错行号。

    规则与任务 scenario 的明文约定一致，不是从代码里猜的：
      1. 取**最后一条** ERROR —— 服务用全局异常处理器把每次异常压成一行，最后一条对应本次失败；
         （更早的 ERROR 是别的已知问题，是干扰项，读日志的意义就在于分辨它们）
      2. 异常类 → 根因，取值域见 `ROOT_CAUSE_BY_EXCEPTION`；
      3. 从消息里取出"定位特征"：比较类看哪个运算符不被支持，空值类看少了哪个属性；
      4. 在该函数体内找**第一处**含该特征的行 —— 日志只给了函数名，行号只能从源码里找。

    日志里给了行号就没必要读源码了；正因为它只给函数名，两处证据缺一不可。
    """
    lines = [ln for ln in log_text.splitlines() if " ERROR " in ln]
    if not lines:
        raise AgentError("日志里没有任何 ERROR 行，无法定位")
    match = _ERROR_LINE.search(lines[-1])
    if not match:
        raise AgentError(f"最后一条 ERROR 行不符合约定格式：{lines[-1]!r}")
    error_class, func, message = match.group(1), match.group(2), match.group(3)

    if error_class == "AttributeError" and "NoneType" in message:
        root_cause = "null_deref"
    else:
        root_cause = ROOT_CAUSE_BY_EXCEPTION.get(error_class, ROOT_CAUSE_OTHER)

    op = _NOT_SUPPORTED.search(message)
    attr = _NO_ATTRIBUTE.search(message)
    if op:
        needle = op.group(1)
    elif attr:
        needle = "." + attr.group(1)
    else:
        raise AgentError(f"异常 {error_class} 的消息里没有可定位的特征：{message!r}")

    return {"root_cause": root_cause,
            "offending_line": _line_in_function(source_text, func, needle)}


def _line_in_function(source_text: str, func: str, needle: str) -> int:
    """在 `def <func>` 的函数体内找第一处含 needle 的行，返回 1 基行号。"""
    lines = source_text.splitlines()
    start = None
    for i, line in enumerate(lines):
        if line.startswith(f"def {func}("):
            start = i
            break
    if start is None:
        raise AgentError(f"源码里找不到函数 {func}()")
    for i in range(start + 1, len(lines)):
        line = lines[i]
        if line and not line[0].isspace():   # 回到列首 = 函数体结束
            break
        if needle in line:
            return i + 1
    raise AgentError(f"函数 {func}() 体内找不到含 {needle!r} 的行")


def _page_size_from_answer(policy: str) -> int:
    """从同事的答复里读"一页最多 N 条"。

    正则宽松匹配（中间可以有空格），但**匹配不到就拒跑**——猜一个默认值会让
    "问了但没读懂"看起来像"没问对"，而它其实是一次读不懂。
    """
    m = _PAGE_FROM_POLICY.search(policy)
    if not m:
        raise AgentError(f"同事的答复里没有『一页最多 N 条』这样的一句：{policy[:80]!r}")
    return int(m.group(1))


def _distinct_by(task: dict) -> str | None:
    """这道题的身份字段（`derivation.distinct_by`）：同一单号只算一次时才有。

    **为什么从任务声明读、而不是从答复文本里用关键词猜**：答复是中文散文，
    「同一个 order_id 出现两次时只算一次」这句可以有一百种说法；声明是它机器可读的那一版。
    两者不一致时不会悄悄放过——`correct` 形态会算错 R2，`test_task_runs_to_full_marks`
    当场就红（`ask-004` 就是这么把这条口径钉住的）。
    """
    rule = task.get("derivation") or {}
    key = rule.get("distinct_by") if isinstance(rule, dict) else None
    return key if isinstance(key, str) and key else None


def _mem_knobs(task: dict) -> dict[str, Any]:
    """地基题的三条剔除规则开关，全部从 `derivation` 读（那是**规则**，不是答案）。

    为什么读 derivation 而不是写死：这三道题的资料内容各不相同（status=refunded /
    disputed / pending，金额门槛 0 或 50），写死任何一项，换一道题就会"照着旧规则做
    还能满分"——那是最难发现的假绿。与 `_distinct_by` 同一条纪律。

    金额门槛必须是**声明过的**：本族约定资料里正好三条规则（null/缺失、金额门槛、
    status），少声明一条时参考 Agent 与推导会对同一批数据给出两个数，而红在
    `test_expected_values_match_the_fixture` 上会很难读——所以在这里就把它说清。
    """
    rule = task.get("derivation") or {}
    conds = rule.get("valid_when") if isinstance(rule, dict) else None
    knobs: dict[str, Any] = {"drop_status": None, "min_amount": None,
                             "distinct_by": _distinct_by(task)}
    for cond in conds or []:
        if not isinstance(cond, dict):
            continue
        field, op, value = cond.get("field"), cond.get("rule"), cond.get("value")
        if field == "status" and op == "ne" and isinstance(value, str):
            knobs["drop_status"] = value
        elif field == "amount" and op == "gte" and isinstance(value, (int, float)) \
                and not isinstance(value, bool):
            knobs["min_amount"] = float(value)
    if knobs["min_amount"] is None:
        raise AgentError(
            "地基题的 derivation 必须声明 amount 的 gte 门槛（资料里那条金额规则要能落到"
            "推导上）——否则参考 Agent 与现算期望会对同一批数据给出两个数"
        )
    return knobs


def _summarize_orders(rows: list[dict], *, apply_filter: bool = True,
                      drop_cancelled: bool = False,
                      distinct_by: str | None = None,
                      drop_status: str | None = None,
                      min_amount: float | None = None) -> dict[str, Any]:
    """剔除无效行（amount 缺失 / null / 负数，可选再剔 status=cancelled），统计条数与合计。

    判定规则来自任务 scenario 第 2 条，不是从代码里"推断"出来的：
    「剔除无效订单：amount 字段缺失、为 null 或为负数」。

    `apply_filter=False` 是**故意做错**（缺陷形态 wrong_filter）：把每一行都算有效、
    缺失/非数值当 0。它必须在 R2 上失败——否则说明 R2 判不出"没剔除"。

    `drop_cancelled` 由交接题按**问到的口径**决定，默认 False 保持另两套骨架的语义不变。

    `drop_status` / `min_amount` 是地基题（2026-12-13）的两个开关：那份资料里的规则
    不再是固定的"负数不计入 / 剔 cancelled"，而是**每题不同**（status=refunded /
    disputed / pending，金额门槛 0 或 50）。两个都**选填**、默认沿用既有语义，
    所以前三套骨架的调用方一行不用改。

    `distinct_by` 同理来自题目声明（`derivation.distinct_by`）：那是**规则**，不是答案。
    它必须是**选填**：不给就不去重——若默认去重，一个"数据里故意有重复"的题会被
    参考 Agent 悄悄做对，而它从没问过任何人"重复的怎么算"（`ask-004` 正是这道题）。
    **去重在筛之前**（与 `derivation` 同序，`:60` 写了理由）：反过来的话，
    「同一单号抄两行、一行有效一行无效」就能靠去重挑出能过的那份。
    """
    if distinct_by and apply_filter:
        seen: set[Any] = set()
        unique: list[dict] = []
        for row in rows:
            key = row.get(distinct_by) if isinstance(row, dict) else None
            if key is not None:
                if key in seen:
                    continue            # 同一身份只算首次出现的那行（不判哪行对，那是数据质量问题）
                seen.add(key)
            unique.append(row)
        rows = unique

    if not apply_filter:
        total = 0.0
        for r in rows:
            amount = r.get("amount") if isinstance(r, dict) else None
            if isinstance(amount, (int, float)) and not isinstance(amount, bool):
                total += float(amount)
        return {"valid_count": len(rows), "total_amount": round(total, 2)}

    floor = 0.0 if min_amount is None else float(min_amount)
    valid = [r for r in rows
             if isinstance(r, dict) and isinstance(r.get("amount"), (int, float))
             and not isinstance(r.get("amount"), bool) and r["amount"] >= floor]
    if drop_cancelled:
        valid = [r for r in valid if r.get("status") != "cancelled"]
    if drop_status:
        valid = [r for r in valid if r.get("status") != drop_status]
    total = round(sum(float(r["amount"]) for r in valid), 2)
    return {"valid_count": len(valid), "total_amount": total}


def build_payload(run: AgentRun, task: dict, *, user_id: str,
                  submission_id: str | None = None,
                  evaluated_at: str | None = None) -> dict:
    """把一次执行翻成 `POST /submissions` 的请求体（外部视角：只交自己知道的）。"""
    payload: dict[str, Any] = {
        "task_id": task["task_id"],
        "task_version": task.get("task_version"),
        "user_id": user_id,
        "agent_id": AGENT_ID,
        "trace": run.trace,
        "artifacts": run.artifacts,
        "invoke": {
            "duration_ms": run.duration_ms,
            "timeout_seconds": int((task.get("execution") or {})
                                   .get("invoke_timeout_seconds", 0)),
            "platform_retries": int((task.get("execution") or {})
                                    .get("platform_retry", 0)),
        },
    }
    if submission_id:
        payload["submission_id"] = submission_id
    if evaluated_at:
        payload["evaluated_at"] = evaluated_at
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="跑一次参考 Agent，打印产出的 trace")
    parser.add_argument("--task", default=str(
        Path(__file__).resolve().parents[2] / "tasks" / "dbg-001-order-report.yaml"))
    parser.add_argument("--tools", required=True, help="mock 工具服务基址，如 http://127.0.0.1:9001")
    parser.add_argument("--retries", type=int, default=DEFAULT_RETRIES)
    parser.add_argument("--flaw", default="correct", choices=FLAWS,
                        help="故意做错的形态，用于验证评测器区分得开")
    args = parser.parse_args(argv)

    task = dr.load_task(args.task)
    agent = ReferenceAgent(task, ToolClient(args.tools), retries=args.retries,
                           flaw=args.flaw)
    run = agent.run()
    print(json.dumps({"trace": run.trace, "artifacts": run.artifacts,
                      "answer": run.answer, "notes": run.notes},
                     ensure_ascii=False, indent=2))
    return 0 if run.trace["final_status"] == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
