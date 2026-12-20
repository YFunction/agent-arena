"""列出 web 产品面里所有「写死」的色值，供去字面量化用。

为什么要有这个脚本：把颜色写死在组件里，换主题时这些地方不会跟着变，
只会「吃变量的部分变深、写死的部分还浅」，更乱。所以先把它们全部找出来、
逐个映射到语义令牌，再谈换主题。本脚本只做「列出」，不做替换。

口径（都可复核）：
- 只扫 web/src 下的 *.css 与 *.tsx（React 产品面；服务端渲染的 src/arena 不在本轮范围）。
- 匹配 hex（#rgb / #rgba / #rrggbb / #rrggbbaa）与 rgb()/rgba() 函数写法。
- 排除三个文件：tokens.css（令牌定义本身）、phosphor.css（已是磷光主题映射层）、
  AssertionMark.tsx（四态标记的 #fff/#000 是印刷墨色，故意不带色相，属降级白名单）。

用法：
    python scripts/inventory_colors.py             # 打印完整清单（文件:行号: 上下文）
    python scripts/inventory_colors.py --count     # 只打印总数
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB_SRC = ROOT / "web" / "src"

# 白名单文件：不扫（理由见 docstring）
EXCLUDE = {"tokens.css", "phosphor.css", "AssertionMark.tsx"}

_HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")
_RGB = re.compile(r"rgba?\(\s*[0-9.,%\s-]+\)")


def scan() -> list[tuple[str, int, str]]:
    hits: list[tuple[str, int, str]] = []
    for path in sorted(WEB_SRC.rglob("*")):
        if path.suffix not in (".css", ".tsx"):
            continue
        if path.name in EXCLUDE:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith("//") or stripped.startswith("/*") or stripped.startswith("*"):
                continue
            for match in _HEX.finditer(line):
                hits.append((str(path.relative_to(ROOT)), lineno, match.group(0)))
            for match in _RGB.finditer(line):
                hits.append((str(path.relative_to(ROOT)), lineno, match.group(0)))
    return hits


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", action="store_true", help="只打印总数")
    args = ap.parse_args(argv)

    hits = scan()
    if args.count:
        print(len(hits))
        return 0

    for fname, lineno, value in hits:
        print(f"{fname}:{lineno}: {value}")
    print(f"\n共 {len(hits)} 处字面量色值（已排除 tokens.css / phosphor.css / AssertionMark.tsx）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
