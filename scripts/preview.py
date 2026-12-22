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
import socket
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


def _lan_ips() -> list[str]:
    """本机在局域网里的候选地址，常见的真实网卡排在 VPN / 虚拟网卡前面。

    UDP connect 不真发包，只让系统选出默认出口网卡；单靠它会被 VPN 抢先，
    所以再并上主机名解析出来的地址，按网段粗排。
    """
    found: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.add(str(info[4][0]))
    except OSError:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("8.8.8.8", 80))
            found.add(probe.getsockname()[0])
    except OSError:
        pass

    def rank(ip: str) -> int:
        if ip.startswith(("192.168.", "10.", "172.")):
            return 0
        if ip.startswith(("127.", "169.254.")):
            return 9
        if ip.startswith("100."):
            return 2          # Tailscale / CGNAT：手机通常到不了
        if ip.startswith("198.18."):
            return 3          # 基准测试网段，常被 VPN 占用
        return 1

    return sorted((ip for ip in found if ip and not ip.startswith("127.")),
                  key=lambda ip: (rank(ip), ip))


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
    ap.add_argument("--history", action="store_true", help="在独立临时库生成近一年的学习记录")
    ap.add_argument("--host", default="127.0.0.1",
                    help="绑定地址；手机真机联调时用 0.0.0.0（无鉴权，别在不可信网络上开）")
    ap.add_argument("--port", type=int, default=8080, help="被占用时自动换一个")
    ap.add_argument("--task", default=DEFAULT_TASK)
    ap.add_argument("--user", default=PREVIEW_USER, help="掌握度/复习记在这个名字上，跨启动累积")
    ap.add_argument("--admin-token", default=None, help="不给就随机生成；只用于开新会话")
    ap.add_argument("--no-demo", action="store_true", help="不预交演示答卷（报告页会空着）")
    ap.add_argument("--no-open", action="store_true", help="不起浏览器，只打印地址")
    args = ap.parse_args(argv)
    if args.history:
        if args.host != "127.0.0.1" or args.db or args.no_demo:
            ap.error("--history 只用于本机临时预览，不能与 --db、--no-demo 或其他监听地址合用")
        args.fresh = True
        args.user = "demo-history"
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
            # Windows 的 HTTPServer 允许重用正在监听的端口，可能把演示登录送到旧库。
            if args.history and port and os.name == "nt":
                with socket.socket() as probe:
                    probe.bind((args.host, port))
            server = submission_api.make_server(
                db, host=args.host, port=port, admin_token=admin_token, quiet=True
            )
            break
        except OSError:
            if port == 0:
                raise
    assert server is not None

    host, port = server.server_address[:2]
    # 绑 0.0.0.0 时浏览器不能打开 0.0.0.0；本机展示统一用 127.0.0.1，另印局域网地址。
    local_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    # 本机历史演示用独立主机名，避免覆盖平常在 127.0.0.1 上使用的登录 cookie。
    base = f"http://{'localhost' if args.history else local_host}:{port}"
    lan_ips = _lan_ips() if host in ("0.0.0.0", "::") else []
    lan_base = f"http://{lan_ips[0]}:{port}" if lan_ips else None
    web_ready = (ROOT / "web" / "dist" / "index.html").is_file()
    ctx = server.ctx  # type: ignore[attr-defined]
    sessions = ctx["sessions"]
    assert sessions is not None, "内部错误：admin_token 没传下去"

    try:
        if args.history:
            from preview_history import seed_history
            print("正在生成演示记录，使用临时库，不会修改已有账号。", flush=True)
            session = seed_history(ctx, args.user, _default_db().with_name("history-demo.sqlite3"))
        else:
            session = sessions.create(args.task, user_id=args.user)
    except hosting.HostError as exc:
        print(f"开不了会话：{exc.message}")
        return 2
    student_url = f"{base}/s/{session['token']}"
    app_url = f"{student_url}/app"

    # 本机预览也开一个能登录的账号（口令随机生成、只打印在窗口里）；
    # 已有同名账号就沿用原口令，不覆盖。
    from arena import auth  # noqa: PLC0415
    login_account = None
    conn = ctx["conn_factory"]()
    try:
        if auth.get_account(conn, args.user) is None:
            try:
                pwd = auth.generate_password()
                auth.create_account(conn, args.user, pwd, display_name=args.user)
                login_account = (args.user, pwd)
            except auth.AuthError:
                login_account = None
    finally:
        conn.close()

    threading.Thread(target=server.serve_forever, daemon=True).start()
    if not _wait_until_up(f"{base}/healthz"):
        print(f"服务没起来（{base}/healthz 连不上）")
        return 2

    demo_url = None
    if not args.no_demo and not args.history:
        demo_url = _seed_demo(submission_api, sessions, ctx, base, args.task, args.user)

    print()
    print("=" * 60)
    print(f" 服务已起：{base}    （关掉这个窗口或 Ctrl+C 就停）")
    print(f" 库：{db}")
    print("-" * 60)
    if web_ready:
        print(f" 工作台   {app_url}    （React 界面，直接读真实数据）")
    else:
        print(" 工作台   未构建（cd web; npm ci; npm run build）")
    print(f" 登录页   {base}/login" + (f"    （账号 {login_account[0]} / 口令 {login_account[1]}）"
                                     if login_account else ""))
    print(f" 做题页   {student_url}")
    print(f" 刷题区   {student_url}/problems    （按知识点分板块的题库）")
    print(f" 报告页   {student_url}/report" + ("    （最近一次模拟交卷）" if args.history else "    （自己交卷后才有内容）"))
    print(f" 掌握度   {student_url}/progress")
    print(f" 复习     {student_url}/review")
    # 须知页必须印出来：三种跑法都写在那一页上，而它最容易被漏（侧栏第六项，不是日常动作）。
    # 昨天的屏幕上就没有这一行，等于把"怎么用"藏起来了。
    print(f" 用户须知 {student_url}/guide    （三种跑法都写在这一页）")
    if lan_base:
        print("-" * 60)
        print(f" 局域网   {lan_base}/s/{session['token']}/app")
        if len(lan_ips) > 1:
            print("   本机其他地址：" + "、".join(f"http://{ip}:{port}" for ip in lan_ips[1:4]))
        print("   手机与电脑同一 Wi-Fi 时用这一条；首次可能要在防火墙放行 Python。")
    if demo_url:
        print("-" * 60)
        print(f" 演示报告（已预交一份做错的答卷）：{demo_url}")
        print("   上面那些做题链接是给你自己动手用的空会话；这条是现成的报告。")
        print("   注意：这条已经交过卷，报告里带「期望」列（就是标准答案），别当练习链接发出去。")
    print("=" * 60)
    print()

    if not args.no_open:
        # 有构建产物就开 React 工作台（它才是真的产品界面）；没有就退回刷题区。
        webbrowser.open(app_url if web_ready else student_url + "/problems")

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
        next_cursor = None
        for name, original in DEMO_CALLS:
            params = dict(original)
            if name == "fetch_orders" and params.get("offset", 0) > 0:
                params["cursor"] = next_cursor
            try:
                _index, status, body = sessions.call(token, name, params)
                if name == "fetch_orders" and status == 200:
                    next_cursor = body.get("next_cursor")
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
