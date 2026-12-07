"""一条命令把成品跑起来，直接在浏览器里看（开发/演示用）。

    python scripts/preview.py            # 起服务 + 开一条会话 + 打开浏览器
    python scripts/preview.py --no-demo  # 同上，但不预交一份演示答卷
    python scripts/preview.py --port 9000

Windows 双击根目录的 `preview.bat` 即可。

## 它替掉了什么

手工看一次成品要按这个顺序打五条命令，每条都有一处容易错的：

  1. `python -m arena.submission_api --db <路径> --admin-token <口令>`  —— 路径写进仓库会
     被 `git add -A` 带走（`.db` 没有 ignore 规则），口令要自己编一个再记住；
  2. 等它打印 `listening on ...`；
  3. `python scripts/host.py mint --task ... --count 1 --user ...` —— 拿 token；
  4. 把那一长串 token 拼进地址；
  5. 浏览器打开 `/s/<token>`。

顺带还得先自己调四次工具、再交卷，报告页才有东西看。

## 三个决定

- **库放在仓库外**（`%LOCALAPPDATA%\\agent-arena\\preview.db`）。这个文件每次交卷都变，
  放在仓库里就是一颗「谁跑了 `git add -A` 谁中招」的地雷。
- **user 固定**：`--user preview`，于是掌握度与复习页跨多次启动累积。不固定的话
  「一条链接一个人」，连开两次就是两个人，掌握度永远空着——看不出成品长什么样。
- **默认预交一份"故意做错"的答卷**：报告页最值得看的是「期望 vs 实际」的对照，
  交一份对的只看到满分，看不出对照。刻意不用正确答案——这个脚本会进仓库，
  把答案写进源码等于给后来的人发一份标准答案。

## 不是发布

绑的是 `127.0.0.1`，只有本机能看。要给同学/老师看是另一件事（换 `--host 0.0.0.0`
等于把无鉴权页面扔到局域网，动手前先想清楚：这套页面**没有登录**，token 就是凭证）。
"""

from __future__ import annotations

import argparse
import atexit
import os
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

DEFAULT_TASK = "dbg-001-order-report"
PREVIEW_USER = "preview"

# 演示答卷：故意做错的两个数（报告页因「期望 vs 实际」才有内容）。
# 这不是本题的正确答案，是"交了个错答案"的最小样本——别看到 17/1837.99 那类数字就来对照。
DEMO_CALLS = (
    ("fetch_orders", {"offset": 0, "limit": 10}),
    ("fetch_orders", {"offset": 10, "limit": 10}),   # 这道题的考点：这一页会 500
    ("fetch_orders", {"offset": 10, "limit": 10}),   # 重试，这次成功
    ("write_report", {"path": "/workspace/report.json",
                      "content": '{"valid_count": 9, "total_amount": 100}'}),
)


def _default_db() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME") or str(Path.home())
    return Path(base) / "agent-arena" / "preview.db"


def _wait_until_up(url: str, seconds: float = 15.0) -> bool:
    deadline = time.time() + seconds
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1):
                return True
        except (urllib.error.URLError, OSError) as exc:
            last_error = exc
            time.sleep(0.15)
    if last_error:
        print(f"健康检查失败：{last_error}")
    return False


def main(argv: list[str] | None = None) -> int:
    # 行缓冲：输出重定向到文件时（CI/日志）不会攒到进程结束才吐，否则"起了没"看不见。
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:  # noqa: BLE001 - 被包装过的 stdout 没有 reconfigure
        pass
    ap = argparse.ArgumentParser(description="起服务并在浏览器里打开成品（本机预览）")
    ap.add_argument("--db", default=None, help="SQLite 路径；默认放在用户数据目录，不进仓库")
    ap.add_argument("--fresh", action="store_true", help="使用一次性的空库，退出后自动删除")
    ap.add_argument("--port", type=int, default=8080, help="被占用时自动换一个")
    ap.add_argument("--task", default=DEFAULT_TASK)
    ap.add_argument("--user", default=PREVIEW_USER, help="掌握度/复习记在这个名字上，跨启动累积")
    ap.add_argument("--admin-token", default=None, help="不给就随机生成；只用于开新会话")
    ap.add_argument("--no-demo", action="store_true", help="不预交演示答卷（报告页会空着）")
    ap.add_argument("--no-open", action="store_true", help="不起浏览器，只打印地址")
    args = ap.parse_args(argv)
    if args.fresh and args.db:
        ap.error("--fresh 和 --db 不能同时使用")

    from arena import hosting, submission_api  # noqa: PLC0415 - 延迟到设好 sys.path

    if args.fresh:
        fresh_dir = tempfile.TemporaryDirectory(prefix="agent-arena-preview-")
        atexit.register(fresh_dir.cleanup)
        db = Path(fresh_dir.name) / "preview.db"
    else:
        db = Path(args.db) if args.db else _default_db()
    db.parent.mkdir(parents=True, exist_ok=True)
    admin_token = args.admin_token or _random_token()

    server = None
    for port in (args.port, 0):
        try:
            server = submission_api.make_server(
                db, host="127.0.0.1", port=port, admin_token=admin_token, quiet=True
            )
            break
        except OSError:
            if port == 0:
                raise
    assert server is not None

    host, port = server.server_address[:2]
    base = f"http://{host}:{port}"
    ctx = server.ctx  # type: ignore[attr-defined]
    sessions = ctx["sessions"]
    assert sessions is not None, "内部错误：admin_token 没传下去"

    try:
        session = sessions.create(args.task, user_id=args.user)
    except hosting.HostError as exc:
        print(f"开不了会话：{exc.message}")
        return 2
    student_url = f"{base}/s/{session['token']}"

    threading.Thread(target=server.serve_forever, daemon=True).start()
    if not _wait_until_up(f"{base}/healthz"):
        print(f"服务没起来（{base}/healthz 连不上）")
        return 2

    demo_url = None
    if not args.no_demo:
        demo_url = _seed_demo(submission_api, sessions, ctx, base, args.task, args.user)

    print()
    print("=" * 60)
    print(f" 服务已起：{base}    （关掉这个窗口或 Ctrl+C 就停）")
    print(f" 库：{db}")
    print("-" * 60)
    print(f" 做题页   {student_url}")
    print(f" 刷题区   {student_url}/problems    （按知识点分板块的题库）")
    print(f" 报告页   {student_url}/report    （自己交卷后才有内容）")
    print(f" 掌握度   {student_url}/progress")
    print(f" 复习     {student_url}/review")
    if demo_url:
        print("-" * 60)
        print(f" 演示报告（已预交一份做错的答卷）：{demo_url}")
        print("   上面那五个地址是给你自己动手用的空会话；这条是现成的报告。")
        print("   注意：这条已经交过卷，报告里带「期望」列（就是标准答案），别当练习链接发出去。")
    print("=" * 60)
    print()

    if not args.no_open:
        # 先开刷题区：它是入口（选一道题），做题页是"选完之后"的那一屏。
        webbrowser.open(student_url + "/problems")

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n停掉了。" + ("一次性演示库将自动删除。" if args.fresh else "库和已交的答卷都还在，下次双击接着看。"))
    finally:
        server.shutdown()
        server.server_close()
    return 0


def _random_token() -> str:
    import secrets  # noqa: PLC0415

    return secrets.token_urlsafe(16)


def _seed_demo(submission_api, sessions, ctx, base: str, task_id: str, user: str) -> str | None:
    """开第二条会话，替它走一遍「调工具 → 交卷」，返回报告页地址。

    失败不拦启动：演示数据拿不到只是一页空着，没必要让整个预览打不开。
    """
    try:
        demo = sessions.create(task_id, user_id=user)
        token = demo["token"]
        for name, params in DEMO_CALLS:
            try:
                sessions.call(token, name, params)
            except Exception:  # noqa: BLE001 - 500 是这道题的考点，别把它当错误
                pass
        sessions.grade(
            token,
            lambda payload: submission_api.submit(
                payload, registry=ctx["registry"], conn_factory=ctx["conn_factory"]
            ),
        )
        return f"{base}/s/{token}/report"
    except Exception as exc:  # noqa: BLE001
        print(f"（演示答卷没做成：{exc}；不影响你自己做题）")
        return None


if __name__ == "__main__":
    raise SystemExit(main())
