"""掌握度 / 复习页 / 导航的变异检验（B-87）。

判定三档由 `_runner.judge()` 统一给（**只认 `rc == 1`**）：

    DETECTED  变异后 pytest 退出码 1 —— 真被抓住
    MISSED    变异后仍全绿 —— 这条测试没在管这事
    INVALID   锚点没命中 / 收集失败 —— **不算抓住**

## 每条变异对应一种"页面看着挺像、其实在骗人"的形态

- M1 没证据写成 0：刚注册的人一上来就是"三门不及格"；
- M2 页面自己重算 P（不读重放）：页面与成绩单两个数，改判据后只动一边；
- M3 折旧读不出来时编一个值：时间倒着用也画出一条"在下降"的曲线；
- M4 今天那一块也列出没到期的项：「今天」与「后面几天」两份清单重了；
- M5 当前页也做成链接：无脚本页面里"我在哪一页"就只剩颜色一条线索；
- M6 导出的报告也塞导航：点了三个 404；
- M7 每行底下再加回那句解释：三个技能就是三段一模一样的话（B-89 用户原话"小字太多，冗余"）；
- M8 复习页副标题加回来：标题下一行把标题复述一遍；
- M9 用户须知整块丢掉：规则没了，"空着不是 0"这件事只能靠人自己猜。
"""

from __future__ import annotations

import os
from pathlib import Path

_ROOT = next(p for p in Path(__file__).resolve().parents if (p / "src" / "arena").is_dir())
os.chdir(_ROOT)

from _runner import run_mutations  # 同目录；判定只有一处实现

HS = Path("src/arena/hosting.py")
UI = Path("src/arena/ui.py")
API = Path("src/arena/submission_api.py")
T = "tests/test_personal_pages.py"

MUTATIONS = [
    ("M1 没证据写成 0（新人一上来三门不及格）",
     HS,
     '            "p": series.p,',
     '            "p": series.p if series.p is not None else 0.0,',
     f"{T}::test_empty_learner_gets_none_not_zero"),

    ("M2 页面自己重算 P（不读重放的值）",
     HS,
     '            "p": series.p,',
     '            "p": (sum(s.c for s in series.steps) / len(series.steps)) if series.steps else None,',
     f"{T}::test_mastery_is_the_replayed_value_not_a_second_guess"),

    ("M3 折旧读不出来时编一个值",
     HS,
     '                row["decay_note"] = str(exc)',
     '                row["decayed"] = row["p"] * 0.9',
     f"{T}::test_decay_is_read_or_explained_never_invented"),

    ("M4 已到期的项也塞进「还没到点」（两份清单重叠）",
     HS,
     "        if due <= now:",
     "        if False:  # 变异：今天与还没到点不再按时刻互斥",
     f"{T}::test_review_page_separates_today_from_later"),

    ("M5 当前页也做成链接（只剩颜色区分我在哪）",
     UI,
     '            links.append(f\'<span aria-current="page">{text}</span>\')',
     '            links.append(f\'<a href="{html.escape(f\"{root}{suffix}\")}" '
     'aria-current="page">{text}</a>\')',
     f"{T}::test_all_four_pages_carry_the_same_nav"),

    ("M6 导出的报告也塞导航（点了三个 404）",
     API,
     '            nav=(hosting.nav_html(f"/s/{token}", "report") if token else None),',
     '            nav=hosting.nav_html(f"/s/{token or \'\'}", "report"),',
     f"{T}::test_the_exported_report_has_no_nav"),

    ("M7 每行底下再加回那句解释（三个技能三段同样的话）",
     HS,
     "                '<span class=\"muted\">还没有可用的证据</span></div></div>'",
     "                '<span class=\"muted\">还没有可用的证据</span></div>'\n"
     "                '<div class=\"note\">做过带这个技能的题之后，这里才会有数——空着不是 0 分。</div></div>'",
     f"{T}::test_the_empty_explanation_is_written_once_not_once_per_skill"),

    ("M8 复习页副标题加回来（标题下一行复述标题）",
     HS,
     '<h1>复习</h1>\n{today or',
     '<h1>复习</h1>\n<div class="sub">今天做什么、还有哪些在排队、哪些题你讲得出来。</div>\n{today or',
     f"{T}::test_the_review_page_does_not_repeat_a_subtitle_line"),

    ("M9 用户须知整块丢掉（规则没了，只能自己猜）",
     HS,
     '<details class="guide"><summary>用户须知：这张表怎么读</summary>',
     '<!-- 变异：须知被删-->',
     f"{T}::test_the_mastery_page_keeps_its_rules_in_one_place"),
]


def main() -> int:
    return run_mutations(MUTATIONS, temp_prefix="pt-pages-")


if __name__ == "__main__":
    raise SystemExit(main())
