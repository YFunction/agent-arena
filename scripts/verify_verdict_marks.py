"""四态标记的三条降级验证（灰度打印 / 丢背景色 / 200% 缩放）。

## 为什么单独一个脚本，而不是塞进 pytest

它会新增用例数，而用例数一变评审包就要重新生成（见 docs/COLLABORATION.md §7 B）。
合入后要不要把它挂进 tests/，由维护者决定；本轮先让它作为一个可复核的命令存在。

## 它验的是什么

读 web/src/components/assertion-marks.json —— 与 AssertionMark.tsx 同一份数字，
所以这里验的就是页面上真正画出来的东西，不是另一套实现。

三条降级：
1. 灰度：把磷光屏的彩色结果转成亮度，色相信息全部丢掉；
2. 丢背景色：浏览器打印默认不画 background-color，整页翻成白底黑墨；
3. 200% 缩放：把 32px 的标记放大到 64px 再验一次。

## 判据

- **对齐后仍可分**：任意两态的 16×16 亮度指纹均方根差，必须 ≥ 亚像素抖动底的 2 倍。
  抖动底 = 同一态整体挪 0.25 个 viewBox 单位后的自差（32px 下约 0.33px）。
  「对齐」= 允许其中一个标记在 ±1 个 viewBox 单位内滑动，取最像的位置再比——
  这样比的是**结构差**，不是位置差。
  （第一版拿"半像素位移"当噪声底去比两个不同标记，量错了对象，已订正。）
- **通道不重叠**：任意两态在 形状 / 填充 / 边框 / 记号 四道通道上至少差两道。
- **对比度**：正文用的墨色对底色 ≥ 4.5:1（WCAG AA）。

倍数 2.0 是选出来的，不是推导出来的：它是回归门，不是"人眼一定认得出"的证明。

## 已知边界（不要当成已验）

200% 缩放下"标记之间仍可分"是像素级结论；**"布局不被裁切"这里验不了**——
那需要真人在浏览器里按 200% 看一眼。
"""

from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
SPEC_PATH = ROOT / "web" / "src" / "components" / "assertion-marks.json"
MARK_TSX = ROOT / "web" / "src" / "components" / "AssertionMark.tsx"
STATE_TS = ROOT / "web" / "src" / "components" / "assertionState.ts"

# 屏幕态：磷光屏的真实配色（与 web/src/styles/phosphor.css 一致）。
SCREEN_INK = (255, 176, 0)
SCREEN_PAGE = (11, 10, 8)
# 打印态：白底黑墨，等价于"浏览器丢掉了所有 background-color"。
PRINT_INK = (0, 0, 0)
PRINT_PAGE = (255, 255, 255)

FINGERPRINT = 16
SUPERSAMPLE = 4
# 亚像素抖动：0.25 个 viewBox 单位，32px 下约 0.33px。
JITTER = 0.25
# 对齐搜索范围：允许其中一个标记滑动 ±1 个 viewBox 单位（32px 下约 1.3px）。
SHIFTS = (-1.0, -0.5, 0.0, 0.5, 1.0)
# 判据：任意两态「对齐后」的差，必须 ≥ 抖动底的这个倍数。
# 这个倍数是选出来的，不是推导出来的——它的作用是当回归门（谁改了几何把最弱一对拉近就红），
# 不是"人眼一定认得出"的证明；那一条靠 --sheet 出的对照图人工签收。
SEPARATION_MULTIPLIER = 2.0
MIN_CONTRAST = 4.5


def load_spec() -> dict:
    return json.loads(SPEC_PATH.read_text(encoding="utf-8"))


def outline_points(spec: dict, shape: str) -> list[tuple[float, float]]:
    """把轮廓走成一串点（viewBox 坐标），画实线与虚线都用它。"""
    if shape == "circle":
        circle = spec["shape"]["circle"]
        return [
            (
                circle["cx"] + circle["r"] * math.cos(2 * math.pi * step / 180),
                circle["cy"] + circle["r"] * math.sin(2 * math.pi * step / 180),
            )
            for step in range(181)
        ]
    square = spec["shape"]["square"]
    x0, y0 = square["x"], square["y"]
    x1, y1 = x0 + square["size"], y0 + square["size"]
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    points: list[tuple[float, float]] = []
    for (ax, ay), (bx, by) in zip(corners, corners[1:]):
        steps = 40
        for step in range(steps):
            points.append((ax + (bx - ax) * step / steps, ay + (by - ay) * step / steps))
    points.append(corners[-1])
    return points


def walk_dashes(points, dash: float, gap: float):
    """按 stroke-dasharray 把折线切成若干段，只留"画"的那几段。"""
    segments = []
    period = dash + gap
    travelled = 0.0
    current: list[tuple[float, float]] = []
    for (ax, ay), (bx, by) in zip(points, points[1:]):
        length = math.hypot(bx - ax, by - ay)
        if length == 0:
            continue
        position = 0.0
        while position < length:
            remaining = length - position
            phase = (travelled + position) % period
            in_dash = phase < dash
            step = min(remaining, (dash - phase) if in_dash else (period - phase))
            step = max(step, 1e-6)
            start = (ax + (bx - ax) * position / length, ay + (by - ay) * position / length)
            end = (ax + (bx - ax) * (position + step) / length, ay + (by - ay) * (position + step) / length)
            if in_dash:
                if not current:
                    current.append(start)
                current.append(end)
            elif current:
                segments.append(current)
                current = []
            position += step
        travelled += length
    if current:
        segments.append(current)
    return segments


def stroke(draw: ImageDraw.ImageDraw, points, width: float, colour, scale: float, dx: float, dy: float):
    scaled = [((x + dx) * scale, (y + dy) * scale) for x, y in points]
    pixel_width = max(1, round(width * scale))
    draw.line(scaled, fill=colour, width=pixel_width)
    radius = pixel_width / 2
    for x, y in scaled:
        draw.ellipse([x - radius, y - radius, x + radius, y + radius], fill=colour)


def render(spec: dict, state: str, size: int, ink, page, dx: float = 0.0, dy: float = 0.0) -> Image.Image:
    mark = spec["states"][state]
    box = spec["viewBox"]
    scale = size * SUPERSAMPLE / box
    canvas = Image.new("RGB", (size * SUPERSAMPLE, size * SUPERSAMPLE), page)
    draw = ImageDraw.Draw(canvas)
    points = outline_points(spec, mark["shape"])

    if mark["fill"] in ("full", "half"):
        layer = Image.new("L", canvas.size, 0)
        layer_draw = ImageDraw.Draw(layer)
        scaled = [((x + dx) * scale, (y + dy) * scale) for x, y in points]
        layer_draw.polygon(scaled, fill=255)
        if mark["fill"] == "half":
            # 左半填充：与 TSX 里的 clipPath（宽度 box/2）同一口径。
            left = Image.new("L", canvas.size, 0)
            left.paste(255, (0, 0, canvas.size[0] // 2, canvas.size[1]))
            layer = Image.composite(layer, Image.new("L", canvas.size, 0), left)
        canvas.paste(ink, (0, 0), layer)
        draw = ImageDraw.Draw(canvas)

    if mark["border"] != "none":
        if mark["border"] == "corners":
            for polyline in mark["borderPolylines"]:
                stroke(draw, polyline, mark["strokeWidth"], ink, scale, dx, dy)
        elif mark["border"] == "dashed":
            dash, gap = mark["dash"]
            for segment in walk_dashes(points, dash, gap):
                stroke(draw, segment, mark["strokeWidth"], ink, scale, dx, dy)
        else:
            stroke(draw, points, mark["strokeWidth"], ink, scale, dx, dy)

    # cutout 的记号是"挖穿"，在纯色页面上等价于用页色盖回去。
    glyph_colour = page if mark["glyphMode"] == "cutout" else ink
    for polyline in mark["polylines"]:
        stroke(draw, polyline, mark["strokeWidth"], glyph_colour, scale, dx, dy)

    return canvas.resize((size, size), Image.LANCZOS)


def fingerprint(image: Image.Image) -> list[float]:
    small = image.convert("L").resize((FINGERPRINT, FINGERPRINT), Image.BOX)
    return [value / 255 for value in small.getdata()]


def rms(left: list[float], right: list[float]) -> float:
    return math.sqrt(sum((a - b) ** 2 for a, b in zip(left, right)) / len(left))


def relative_luminance(colour) -> float:
    channels = []
    for value in colour:
        channel = value / 255
        channels.append(channel / 12.92 if channel <= 0.03928 else ((channel + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast(ink, page) -> float:
    a, b = relative_luminance(ink), relative_luminance(page)
    lighter, darker = max(a, b), min(a, b)
    return (lighter + 0.05) / (darker + 0.05)


def check_channels(spec: dict) -> list[str]:
    problems = []
    states = list(spec["states"])
    channels = ("shape", "fill", "border", "glyph")
    for index, left in enumerate(states):
        for right in states[index + 1:]:
            differing = [name for name in channels if spec["states"][left][name] != spec["states"][right][name]]
            if len(differing) < 2:
                problems.append(f"{left} 与 {right} 只差 {len(differing)} 道通道（{differing}）")
    return problems


def check_no_geometry_literals() -> list[str]:
    """TSX 里不许有坐标字面量，否则这里验的数字和页面画的就不是一套。"""
    source = MARK_TSX.read_text(encoding="utf-8")
    problems = []
    if re.search(r'\bd="[^"]*\d', source):
        problems.append("AssertionMark.tsx 里出现了带数字的 d=\"…\" 字面量（路径应全部来自 JSON）")
    for attribute in ("cx", "cy", "r"):
        if re.search(rf'\b{attribute}="\d', source):
            problems.append(f"AssertionMark.tsx 里出现了 {attribute}=\"数字\" 字面量")
    if "background" in source:
        problems.append("AssertionMark.tsx 里出现了 background —— 标记不得依赖背景色")
    return problems


def check_labels_match(spec: dict) -> list[str]:
    source = STATE_TS.read_text(encoding="utf-8")
    problems = []
    for state, mark in spec["states"].items():
        if f"{state}: '{mark['label']}'" not in source:
            problems.append(f"{state} 的文案与 assertionState.ts 不一致：{mark['label']!r}")
    return problems


def contact_sheet(spec: dict, path: Path) -> None:
    """把四态在三种降级 × 三档尺寸下排成一张对照图，给人眼验收用。

    脚本能量化"两两差多少"，量不了"人眼认不认得出"——这张图就是留给人的那一半。
    """
    states = list(spec["states"])
    sizes = (16, 32, 64)
    modes = [(SCREEN_INK, SCREEN_PAGE), (PRINT_INK, PRINT_PAGE)]
    pad, label_width = 12, 76
    cell = 64 + pad
    width = label_width + cell * len(sizes)
    height = pad + (cell + pad) * len(states) * len(modes)
    sheet = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(sheet)
    for mode_index, (ink, page) in enumerate(modes):
        for state_index, state in enumerate(states):
            top = pad + (mode_index * len(states) + state_index) * (cell + pad)
            draw.text((8, top + 8), f"{state}\n{'屏' if mode_index == 0 else '印'}", fill=(0, 0, 0))
            for size_index, size in enumerate(sizes):
                mark = render(spec, state, size, ink, page)
                left = label_width + size_index * cell + (cell - size) // 2
                sheet.paste(mark, (left, top + (cell - size) // 2))
    sheet.save(path)


def main() -> int:
    spec = load_spec()
    states = list(spec["states"])
    failures: list[str] = []

    print("== 1. 结构：四道通道两两至少差两道 ==")
    channel_problems = check_channels(spec)
    for line in channel_problems:
        print(f"  ✗ {line}")
    failures.extend(channel_problems)
    if not channel_problems:
        print("  ✓ 形状 / 填充 / 边框 / 记号，任意两态至少差两道")

    print("== 2. 结构：TSX 无坐标字面量、标记不依赖背景色 ==")
    literal_problems = check_no_geometry_literals()
    for line in literal_problems:
        print(f"  ✗ {line}")
    failures.extend(literal_problems)
    if not literal_problems:
        print("  ✓ 几何全部来自 assertion-marks.json；无 background 依赖")

    print("== 3. 文案与 assertionState.ts 对齐 ==")
    label_problems = check_labels_match(spec)
    for line in label_problems:
        print(f"  ✗ {line}")
    failures.extend(label_problems)
    if not label_problems:
        print("  ✓ 四态文案与 assertionState.ts 逐字一致")

    print("== 4. 像素：三种降级 × 三档尺寸下四态两两可分 ==")
    if "--sheet" in sys.argv:
        target = Path(sys.argv[sys.argv.index("--sheet") + 1])
        contact_sheet(spec, target)
        print(f"  对照图已写出：{target}")
    if "--matrix" in sys.argv:
        prints = {state: fingerprint(render(spec, state, 32, PRINT_INK, PRINT_PAGE)) for state in states}
        print("  32px 白底黑墨的两两差矩阵：")
        for index, left in enumerate(states):
            for right in states[index + 1:]:
                print(f"    {left:<9} vs {right:<9} {rms(prints[left], prints[right]):.4f}")
    modes = {
        "灰度（磷光屏转亮度）": (SCREEN_INK, SCREEN_PAGE, True),
        "丢背景色（白底黑墨）": (PRINT_INK, PRINT_PAGE, False),
    }
    sizes = (16, 32, 64)
    header = f"  {'模式':<22}{'尺寸':>6}{'最小两两差':>12}{'噪声底':>10}{'倍数':>8}  结论"
    print(header)
    for mode_name, (ink, page, to_grey) in modes.items():
        for size in sizes:
            prints = {state: fingerprint(render(spec, state, size, ink, page)) for state in states}
            # 噪声底＝亚像素抖动：同一态整体挪 0.25 个 viewBox 单位（32px 下约 0.33px）。
            jitter = max(
                rms(
                    prints[state],
                    fingerprint(render(spec, state, size, ink, page, JITTER, JITTER)),
                )
                for state in states
            )
            # 对齐后仍可分：让其中一个标记在 ±1 单位内滑动，取最"像"的位置再比。
            # 这样比的是结构差，不是位置差——第一版拿半像素位移当噪声底，量错了对象。
            shifted = {
                state: [fingerprint(render(spec, state, size, ink, page, dx, dy)) for dx in SHIFTS for dy in SHIFTS]
                for state in states
            }
            pairs = {}
            for index, left in enumerate(states):
                for right in states[index + 1:]:
                    pairs[f"{left}/{right}"] = min(rms(prints[left], other) for other in shifted[right])
            weakest_pair = min(pairs, key=pairs.get)
            smallest = pairs[weakest_pair]
            ratio = smallest / jitter if jitter else float("inf")
            ok = ratio >= SEPARATION_MULTIPLIER
            note = "✓" if ok else "✗"
            print(f"  {mode_name:<22}{size:>6}{smallest:>12.4f}{jitter:>10.4f}{ratio:>8.1f}  {note}  最弱 {weakest_pair}")
            if not ok:
                failures.append(f"{mode_name} @ {size}px：{weakest_pair} 对齐后只差抖动底的 {ratio:.1f} 倍")
            if to_grey and size == 32:
                # 灰度这条是"把色相丢掉"，这里顺手确认亮度确实被压平了。
                colour = render(spec, "fail", size, ink, page)
                spread = max(colour.convert("L").getdata()) - min(colour.convert("L").getdata())
                print(f"    （该模式亮度跨度 {spread}，色相已不参与区分）")

    print("== 5. 200% 缩放 ==")
    print("  64px 就是 32px 的 200%，已在上表同一口径里验过；")
    print("  但「放大后布局不被裁切」脚本量不了，需要真人在浏览器里按 200% 看。")

    print("== 6. 对比度（WCAG AA，正文 ≥ 4.5:1）==")
    pairs = {
        "磷光墨 / 磷光底": (SCREEN_INK, SCREEN_PAGE),
        "打印墨 / 打印底": (PRINT_INK, PRINT_PAGE),
    }
    for name, (ink, page) in pairs.items():
        ratio = contrast(ink, page)
        ok = ratio >= MIN_CONTRAST
        print(f"  {name:<20}{ratio:>7.2f}:1  {'✓' if ok else '✗'}")
        if not ok:
            failures.append(f"{name} 对比度 {ratio:.2f}:1 低于 {MIN_CONTRAST}:1")

    print()
    if failures:
        print(f"RESULT: FAIL（{len(failures)} 条）")
        for line in failures:
            print(f"  - {line}")
        return 1
    print("RESULT: PASS")
    print("未验的部分：200% 缩放下布局是否被裁切——需要真人在浏览器里看。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
