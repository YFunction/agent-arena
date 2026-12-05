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
- M6 导出的报告也塞导航：点了三个 404。
"""

from __future__ import annotations

import os
from pathlib import Path

_ROOT = next(p for p in Path(__file__).resolve().parents if (p / "src" / "arena").is_dir())
os.chdir(_ROOT)

from _runner import run_mutations  # 同目录；判定只有一处实现

HS = Path("src/arena/hosting.py")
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

    ("M4 今天那一块也列出没到期的项（两份清单重叠）",
     HS,
     "        if str(item[\"review_id\"]) in shown:\n            continue",
     "        if False:  # 变异：今天与后面几天不再互斥\n            continue",
     f"{T}::test_review_page_separates_today_from_later"),

    ("M5 当前页也做成链接（只剩颜色区分我在哪）",
     HS,
     '            parts.append(f\'<span aria-current="page">{text}</span>\')',
     '            parts.append(f\'<a href="{html.escape(f"{root}{suffix}")}" '
     'aria-current="page">{text}</a>\')',
     f"{T}::test_all_four_pages_carry_the_same_nav"),

    ("M6 导出的报告也塞导航（点了三个 404）",
     API,
     '            nav=(hosting.nav_html(f"/s/{token}", "report") if token else None),',
     '            nav=hosting.nav_html(f"/s/{token or \'\'}", "report"),',
     f"{T}::test_the_exported_report_has_no_nav"),
]


def main() -> int:
    return run_mutations(MUTATIONS, temp_prefix="pt-pages-")


if __name__ == "__main__":
    raise SystemExit(main())
