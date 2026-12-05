"""做题页版式的变异检验（B-90，接替 B-86 的「三栏」）。

判定三档由 `_runner.judge()` 统一给（**只认 `rc == 1`**）：

    DETECTED  变异后 pytest 退出码 1 —— 真被抓住
    MISSED    变异后仍全绿 —— 这条测试没在管这事
    INVALID   锚点没命中 / 收集失败 —— **不算抓住**

## 每条变异对应一种"真会犯的错"

- M1 序号写错：五块的先后乱了，人在还不知道要做什么时先读到"会被怎么判"；
- M2 判分预告"顺手写得更有用一点"，把期望值写进去——最像好意的一次泄题；
- M3 题面压成一段：1/2/3 步的结构没了，读起来是一坨要求；
- M4 忘了判"已交卷"：回访的人看到的是"你还没做"的五块，报告入口被挤到下面；
- M5 窄屏不把侧栏落成横条：手机上侧栏仍占一整列，正文被挤成细条；
- M6 做题页自己再写一套列数：外壳已经做了这件事，下一屏改布局要改两处；
- M7 五块并成四块（交卷埋进工具块）：交卷是动作，埋进说明里就找不到；
- M8 工具表塞进"交给助手"那一块：复制的那段与查参数混成一件事。
"""

from __future__ import annotations

import os
from pathlib import Path

_ROOT = next(p for p in Path(__file__).resolve().parents if (p / "src" / "arena").is_dir())
os.chdir(_ROOT)

from _runner import run_mutations  # 同目录；判定只有一处实现

HS = Path("src/arena/hosting.py")
API = Path("src/arena/submission_api.py")
UI = Path("src/arena/ui.py")
T = "tests/test_landing_columns.py"

MUTATIONS = [
    ("M1 块序号写错（顺序不再是读的顺序）",
     HS,
     "'<h2><span class=\"num\">4</span>交卷</h2>'",
     "'<h2><span class=\"num\">2</span>交卷</h2>'",
     f"{T}::test_five_blocks_in_reading_order"),

    ("M2 判分预告顺手把期望值写进去（最像好意的一次泄题）",
     API,
     '"产物里的数值要和题面算出来的一致"',
     '"产物里的 total_amount 要是 1837.99"',
     f"{T}::test_the_preview_never_leaks_the_answer_or_the_machine_names"),

    ("M3 题面压成一段（1/2/3 步的结构没了）",
     HS,
     'f"<p>{html.escape(line)}</p>" for line in paragraphs',
     'f"<p>{html.escape(line)}</p>" for line in [" ".join(paragraphs)]',
     f"{T}::test_the_scenario_block_keeps_its_line_breaks"),

    ("M4 忘了判「已交卷」（回访的人先看到「你还没做」的五块）",
     HS,
     "    submitted = bool(report_url)",
     "    submitted = False",
     f"{T}::test_the_revisited_page_has_no_five_blocks"),

    ("M5 窄屏不把侧栏落成横条（正文被挤成细条）",
     UI,
     "  .nav { flex-direction: row; flex-wrap: wrap; gap: 4px; }",
     "  /* 变异：窄屏不落成横条 */",
     f"{T}::test_narrow_screens_put_the_sidebar_on_top"),

    ("M6 做题页自己再写一套列数（外壳已经做了这件事）",
     HS,
     ".stack { display: flex; flex-direction: column; gap: 16px; }",
     ".stack { display: grid; grid-template-columns: 1fr 1fr; }",
     f"{T}::test_only_the_shell_declares_columns"),

    ("M7 交卷并进工具块（五块变四块，动作藏进说明里）",
     HS,
     'f"{\'\'.join(tool_rows)}</table>"\n            "</section>"\n            \'<section class="block">\'\n            \'<h2><span class="num">4</span>交卷</h2>\'',
     'f"{\'\'.join(tool_rows)}</table>"\n            \'<h2><span class="num">4</span>交卷</h2>\'',
     f"{T}::test_the_submit_entry_has_its_own_block"),

    ("M8 工具表塞进「交给你的助手」那一块",
     HS,
     "'<section class=\"block\">'\n            '<h2><span class=\"num\">3</span>这道题有哪些工具</h2>'",
     "'<h2><span class=\"num\">3</span>这道题有哪些工具</h2>'",
     f"{T}::test_the_tool_table_is_its_own_block"),

    ("M9 侧栏脚本偷偷发请求（token 就在地址里）",
     UI,
     '  var KEY = "arena.side";',
     '  var KEY = "arena.side";\n  fetch("http://example.com/" + location.pathname);',
     "tests/test_shell.py::test_the_script_cannot_reach_the_network"),

    ("M10 Ctrl+B 不拦浏览器默认行为（会同时触发别的功能）",
     UI,
     "      e.preventDefault();\n      toggle();",
     "      toggle();",
     "tests/test_shell.py::test_ctrl_b_toggles_the_sidebar"),

    ("M11 收起只藏字、不藏那一列（右边空一条）",
     UI,
     'body[data-side="off"] .side { display: none; }',
     'body[data-side="off"] .side .nav { display: none; }',
     "tests/test_shell.py::test_collapsed_state_really_hides_the_column"),
]


def main() -> int:
    return run_mutations(MUTATIONS, temp_prefix="pt-landing-")


if __name__ == "__main__":
    raise SystemExit(main())
