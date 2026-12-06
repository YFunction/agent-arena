#!/usr/bin/env python
"""一键流水线：把散落的几条命令收成一个入口。

## 为什么需要它

每轮改完都要按固定顺序打这几条，而且每条都带着一个容易记错的细节：

  1. `PYTEST_DEBUG_TEMPROOT=<本轮新建的空目录> python -m pytest tests/ -q -n 4 --dist loadfile`
     不换新目录的下场：pytest 开场清理旧编号目录时被沙箱批量删除守卫拦下，收尾
     SystemExit(1)，**汇总行还会被 traceback 顶掉**——看起来像测试挂了，其实全绿。
  2. `python src/arena/review_packet.py`（重生成评审包，内部自己再跑一遍全量测试）
     但它不是每轮都要跑：只有「用例数 / 代码行为 / 任务库或夹具」变了才需要，
     纯文档改动直接 `--check` 就能确认。为一句措辞白等一刻钟不值得。
  3. `python scripts/push_gate.py` 必须 `PUSH_GATE=CLEAN`
  4. 提交 → SSH 推送

本脚本把 1-3 收起来，并顺手解决两件手工流程做不到的事：

  - **整轮只跑一次全量测试。** 先花一秒 `--check` 问「评审包还准吗」：要重建就
    直接重建（测试由它内部跑），不用重建才单独跑一次。手工流程里两条都走一遍
    就是两倍时间。
  - **按失败代价排序。** 闸门是秒级的，排最前面；别等十几分钟跑完测试才发现
    待推历史里有个提交不能推。

## 用法

    python scripts/one.py            # 默认：闸门 -> 判包 -> 跑一次全量 -> 汇总
    python scripts/one.py gate       # 只跑推送内容闸门（秒级）
    python scripts/one.py docs       # 只问「评审包还准吗」（秒级）
    python scripts/one.py test       # 只跑全量测试，不碰评审包
    python scripts/one.py pack       # 强制重生成评审包 + 自检（含一次全量测试）

Windows 上直接双击仓库根目录的 go.bat。

退出码：0 全绿（可提交、可推）；1 有红项；2 环境或用法的错。
"""

from __future__ import annotations

import argparse
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
PY = sys.executable
REVIEW = ROOT / "src" / "arena" / "review_packet.py"
GATE = ROOT / "scripts" / "push_gate.py"
LOG_DIR = ROOT / "logs"

# 子进程超过这么多秒没有任何输出就打一个进度标记：评审包生成期间 pytest 的输出被
# 它自己 capture 了，终端会长时间静止，不打点会被当成卡死。
HEARTBEAT = 60


def _utf8_stdio() -> None:
    """cmd 的默认代码页不一定是 UTF-8；不显式设，中文会打成乱码或直接抛 UnicodeEncodeError。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001 - 老的/被包装的 stdout 没有 reconfigure
            pass


def _say(msg: str = "") -> None:
    sys.stdout.write(msg + "\n")
    sys.stdout.flush()


def _rule(title: str) -> None:
    _say("")
    _say("=" * 64)
    _say(title)
    _say("=" * 64)


class Runner:
    """跑一个子进程：逐行回显 + 落日志 + 无事可报时打点。"""

    def __init__(self, log_path: Path, echo: bool = True) -> None:
        self.log_path = log_path
        self.echo = echo
        self.log = log_path.open("a", encoding="utf-8", newline="\n")

    def close(self) -> None:
        self.log.close()

    def run(self, cmd: list[str], *, env: dict[str, str] | None = None) -> tuple[int, str]:
        started = time.time()
        self.log.write(f"\n$ {' '.join(cmd)}\n")
        self.log.flush()
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                bufsize=1,
            )
        except FileNotFoundError as exc:
            self.log.write(f"[spawn failed] {exc}\n")
            return 127, str(exc)

        q: queue.Queue[str | None] = queue.Queue()

        def _pump() -> None:
            assert proc.stdout is not None
            for line in proc.stdout:
                q.put(line)
            q.put(None)

        threading.Thread(target=_pump, daemon=True).start()

        chunks: list[str] = []
        last_report = time.time()
        while True:
            try:
                line = q.get(timeout=5)
            except queue.Empty:
                if time.time() - last_report >= HEARTBEAT:
                    last_report = time.time()
                    mark = f"      ... 已用 {int((time.time() - started) / 60)} 分钟，仍在跑"
                    _say(mark)
                    self.log.write(mark.strip() + "\n")
                continue
            if line is None:
                break
            chunks.append(line)
            self.log.write(line)
            self.log.flush()
            if self.echo:
                sys.stdout.write(line)
                sys.stdout.flush()

        rc = proc.wait()
        elapsed = time.time() - started
        tail = f"（用时 {_dur(elapsed)}，退出码 {rc}）"
        self.log.write(f"{tail}\n")
        self.log.flush()
        _say(f"      {tail.strip()}")
        return rc, "".join(chunks)


def _dur(seconds: float) -> str:
    m, s = divmod(int(seconds), 60)
    return f"{m} 分 {s} 秒" if m else f"{s} 秒"


# 末行形如 `2834 passed, 69 skipped in 720.31s`。从尾部往前找第一行带计数的，
# 不取「最后一行」：警告汇总可能排在后面，取最后一行会解析成空。
_COUNT_RE = re.compile(r"\b\d+\s+(?:passed|failed|error|errors|skipped)\b")


def _summary(text: str) -> str:
    for line in reversed(text.splitlines()):
        if _COUNT_RE.search(line) and "warning" not in line.lower():
            return line.strip().strip("=").strip()
    return ""


def _pytest_cmd() -> tuple[list[str], str]:
    """命令从评审包模块里取，不在这里抄一遍。

    评审包的实测行要能被 `--check` 重放，前提是「生成」和「复核」用的是同一条命令。
    两处各写一遍，就等着某天一边 `-n 4` 一边串行，两边逻辑都对、结果对不上。
    """
    if str(SRC) not in sys.path:
        sys.path.insert(0, str(SRC))
    from arena.review_packet import _pytest_cmd as impl  # noqa: PLC0415 - 故意延迟到用时

    cmd, mode = impl()
    return cmd, mode


def _child_env(with_pythonpath: bool) -> dict[str, str]:
    env = dict(os.environ)
    if with_pythonpath:
        env["PYTHONPATH"] = str(SRC) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return env


# --------------------------------------------------------------------------- 各阶段


def stage_gate(r: Runner) -> str:
    """返回 ok / skip / fail。

    NO_COMMITS 单列一个 skip：它既不是 CLEAN（没有任何提交被验过），也不该判红
    （否则每轮刚推完就红一次）。把它当"还没东西可验"，逼下一轮带着提交再跑。
    """
    _rule("[1/3] 推送内容闸门 —— 扫 origin..HEAD 里每个提交的树与新增行")
    rc, out = r.run([PY, str(GATE)], env=_child_env(True))
    hits = re.findall(r"PUSH_GATE=(\w+)", out)
    verdict = hits[-1] if hits else "ERROR"
    if verdict == "CLEAN":
        _say("      => CLEAN：待推历史干净，可以推。")
        return "ok"
    if verdict == "NO_COMMITS":
        _say("      => NO_COMMITS：还没有待推提交，这一关没有验证过任何东西。")
        _say("         这不是 CLEAN。先把改动提交，再跑一次 `go.bat gate` 才算数。")
        return "skip"
    _say(f"      => {verdict}：不要推。上面那几行就是命中的提交、文件与位置。")
    return "fail"


def stage_docs(r: Runner) -> bool:
    """评审包是否还与仓库一致。秒级，且不会重跑测试。"""
    _rule("[2/3] 评审包是否还与仓库一致（--check，不重跑测试）")
    rc, _ = r.run([PY, str(REVIEW), "--check"], env=_child_env(True))
    if rc == 0:
        _say("      => OK：包里的用例数、实测行、评分表、任务结构都对得上，不用重生成。")
        return True
    _say("      => STALE：包过期了，需要重生成（重生成会跑一次全量测试）。")
    return False


def stage_pack(r: Runner) -> bool:
    _rule("[*] 重生成评审包（内部跑一次全量测试）")
    rc, _ = r.run([PY, str(REVIEW)], env=_child_env(True))
    if rc != 0:
        _say("      => 生成失败，见上面的 FAIL 行。包没被改动。")
        return False
    _rule("[*] 复检刚写出的包")
    rc2, _ = r.run([PY, str(REVIEW), "--check"], env=_child_env(True))
    if rc2 != 0:
        _say("      => 复检不一致。包刚由脚本写出却对不上，先分两种：")
        _say("         ① 你在它跑的时候动过文件（用例数/任务库一变，这轮就跑废了）→ 别改任何东西，重跑一次；")
        _say("         ② 没动过还这样 → 生成逻辑本身有问题，那是真 bug。")
        return False
    _say("      => OK：新包自洽。")
    return True


def stage_test(r: Runner) -> bool:
    cmd, mode = _pytest_cmd()
    title = f"[3/3] 全量测试（pytest tests/ -q {mode}）" if mode != "串行" else "[3/3] 全量测试（串行）"
    _rule(title)
    if mode == "串行":
        _say("      注意：没装 pytest-xdist，退回串行，会慢很多（历史实测串行 46 分 vs 并行 12 分）。")
    rc, out = r.run(cmd, env=_child_env(False))
    line = _summary(out)
    if line:
        _say(f"      实测：{line}")
    if rc == 0:
        _say("      => 全绿。")
        return True
    _say("      => 有红项，上面失败用例的 traceback 就是原因。先修再谈提交。")
    _say("         （如果全绿却被判红：多半是临时目录里攒了上一轮的垃圾，本脚本每轮都新建，不会碰到）")
    return False


def _dirty() -> list[str]:
    """工作区还没提交的路径（最多列 5 条）。只用来把结论说得准确，不参与判定。"""
    try:
        out = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [line.strip() for line in out.splitlines() if line.strip()][:5]


# --------------------------------------------------------------------------- 编排


def main(argv: list[str] | None = None) -> int:
    _utf8_stdio()
    ap = argparse.ArgumentParser(
        description="agent-arena 一键流水线：闸门 -> 判包 -> 一次全量测试 -> 汇总",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="不带参数就全套；也可以只跑某一段，见文件头的用法。",
    )
    ap.add_argument(
        "stage",
        nargs="?",
        default="all",
        choices=["all", "gate", "docs", "test", "pack"],
        help="默认 all",
    )
    ap.add_argument("-q", "--quiet", action="store_true", help="不回显子进程输出，只留日志")
    args = ap.parse_args(argv)

    if not REVIEW.exists() or not GATE.exists():
        _say(f"ERROR: 找不到 {REVIEW} 或 {GATE}——请在仓库根目录下运行。")
        return 2

    # 每轮一个全新的空临时根。复用同一个目录时，pytest 开场清理里面的旧编号目录会被
    # 沙箱的批量删除守卫拦掉，收尾 SystemExit(1) 还会把汇总行顶掉——那个假红最难查，
    # 因为每条用例其实都过了。
    temp_root = Path(tempfile.mkdtemp(prefix="one-pt-"))
    os.environ["PYTEST_DEBUG_TEMPROOT"] = str(temp_root)

    LOG_DIR.mkdir(exist_ok=True)
    log_path = LOG_DIR / f"one-{time.strftime('%Y%m%d-%H%M%S')}.log"
    r = Runner(log_path, echo=not args.quiet)

    _say(f"仓库：{ROOT}")
    _say(f"日志：{log_path}")
    _say(f"解释器：{PY}")

    started = time.time()
    verdict: dict[str, str] = {}
    try:
        if args.stage in ("all", "gate"):
            verdict["闸门"] = stage_gate(r)

        if args.stage == "docs":
            verdict["评审包"] = "ok" if stage_docs(r) else "fail"

        elif args.stage == "pack":
            verdict["评审包"] = "ok" if stage_pack(r) else "fail"

        elif args.stage == "test":
            verdict["全量测试"] = "ok" if stage_test(r) else "fail"

        elif args.stage == "all":
            # 闸门红了就别往下跑：十几分钟的测试跑完了也推不了。
            if verdict["闸门"] == "fail":
                _say("")
                _say("闸门没过，后面的测试不跑了——先处理那个提交。")
            else:
                fresh = stage_docs(r)
                if fresh:
                    verdict["全量测试"] = "ok" if stage_test(r) else "fail"
                else:
                    # 包要重建：重建过程本身就带一次全量测试，不必再单独跑
                    verdict["评审包"] = "ok" if stage_pack(r) else "fail"
    except KeyboardInterrupt:
        _say("")
        _say("中断。日志留在上面那个路径。")
        return 1
    finally:
        r.close()
        # 只删本轮自己建的那一个目录，失败就算了（沙箱可能拦删除，不影响结论）。
        shutil.rmtree(temp_root, ignore_errors=True)

    _rule("汇总")
    marks = {"ok": "[ok]", "skip": "[--]", "fail": "[!!]"}
    for name, state in verdict.items():
        _say(f"  {marks[state]} {name}")
    _say("")
    _say(f"总用时 {_dur(time.time() - started)}；日志 `{log_path.relative_to(ROOT)}`")

    if any(state == "fail" for state in verdict.values()):
        _say("")
        _say("结论：有红项，先修。别用 --no-verify 绕过，也别手改评审包。")
        return 1

    pending = _dirty()
    if args.stage != "all":
        # 单跑一段时不能替整条流水线下结论：只验了包就说"可以提交、可以推"是过度声称。
        _say("")
        _say("结论：这一段过了。要跑完整条流水线，直接 `go.bat`（不带参数）。")
        return 0

    if verdict.get("闸门") == "skip":
        _say("")
        _say("结论：代码这一关过了，但闸门没有验过任何提交。")
        if pending:
            _say("      工作区还有未提交的改动：")
            for line in pending:
                _say(f"        {line}")
            _say("      提交之后跑一次 `go.bat gate`，看到 PUSH_GATE=CLEAN 再推。")
        else:
            _say("      本地也和远端一致，没什么可推的。")
        return 0

    _say("")
    _say("结论：全绿 —— 可以提交，然后 SSH 推送。")
    if pending:
        _say("      还没提交的改动：")
        for line in pending:
            _say(f"        {line}")
        _say("      提交后再跑一次 `go.bat gate`（闸门只扫已提交的历史）。")
    else:
        _say("      推送命令：git push origin main")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
