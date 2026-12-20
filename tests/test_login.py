"""登录页（2026-12-17）：账号口令、HttpOnly cookie、退出/改密、与 token 老路互不影响。"""

from __future__ import annotations

import http.client
import importlib.util
import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import auth, store  # noqa: E402
from arena import submission_api as api  # noqa: E402

ADMIN = "k-login"
TASK_ID = "dbg-001-order-report"


# ── 纯函数层：口令哈希、账号、登录态、防猜 ──────────────────────────────


def test_password_is_hashed_with_a_per_account_salt():
    first = auth.hash_password("secret123")
    second = auth.hash_password("secret123")
    assert first != second, "两次哈希一样说明没加盐"
    assert "secret123" not in first
    assert first.startswith("scrypt$")
    assert auth.verify_password("secret123", first)
    assert not auth.verify_password("secret124", first)
    assert not auth.verify_password("secret123", "not-a-valid-hash")


def test_create_account_normalizes_username_and_rejects_duplicates(tmp_path):
    conn = store.connect(tmp_path / "a.db")
    store.init_db(conn)
    created = auth.create_account(conn, " S2025001 ", "secret123", display_name="张三")
    assert created == {"user_id": "s2025001", "username": "s2025001", "display_name": "张三"}
    assert auth.authenticate(conn, "s2025001", "secret123") == "s2025001"
    assert auth.authenticate(conn, "S2025001", "secret123") == "s2025001", "用户名不区分大小写"
    assert auth.authenticate(conn, "s2025001", "wrong-pass") is None
    assert auth.authenticate(conn, "nobody", "secret123") is None
    with pytest.raises(auth.AuthError) as exc:
        auth.create_account(conn, "S2025001", "another123")
    assert exc.value.code == "username_taken"
    with pytest.raises(auth.AuthError) as weak:
        auth.create_account(conn, "s2025002", "123")
    assert weak.value.code == "weak_password"
    conn.close()


def test_set_password_revokes_every_existing_login(tmp_path):
    conn = store.connect(tmp_path / "a.db")
    store.init_db(conn)
    auth.create_account(conn, "s1", "secret123")
    t1 = auth.issue_login(conn, "s1")
    t2 = auth.issue_login(conn, "s1")
    assert auth.resolve_login(conn, t1) == "s1"
    auth.set_password(conn, "s1", "newpass456")
    assert auth.resolve_login(conn, t1) is None
    assert auth.resolve_login(conn, t2) is None
    assert auth.authenticate(conn, "s1", "secret123") is None
    assert auth.authenticate(conn, "s1", "newpass456") == "s1"
    conn.close()


def test_login_session_expires_and_is_removed(tmp_path):
    conn = store.connect(tmp_path / "a.db")
    store.init_db(conn)
    auth.create_account(conn, "s1", "secret123")
    issued_at = "2026-12-01T00:00:00+00:00"
    token = auth.issue_login(conn, "s1", now=issued_at, ttl_days=30)
    assert auth.resolve_login(conn, token, now="2026-12-30T23:59:59+00:00") == "s1"
    assert auth.resolve_login(conn, token, now="2026-12-31T00:00:00+00:00") is None
    row = conn.execute("SELECT 1 FROM login_sessions WHERE token = ?", (token,)).fetchone()
    assert row is None, "过期行应当顺手删掉"
    assert auth.resolve_login(conn, "x" * 32) is None
    assert auth.resolve_login(conn, "") is None
    conn.close()


def test_throttle_locks_after_max_failures_and_recovers_after_window():
    clock = [0.0]
    throttle = auth.LoginThrottle(max_failures=3, window_seconds=60, clock=lambda: clock[0])
    key = "127.0.0.1|s1"
    for _ in range(3):
        assert throttle.retry_after(key) == 0
        throttle.record_failure(key)
    assert throttle.retry_after(key) == 60
    clock[0] = 30.0
    assert throttle.retry_after(key) == 30
    clock[0] = 61.0
    assert throttle.retry_after(key) == 0, "过了窗口就放行"
    throttle.record_failure(key)
    throttle.reset(key)
    assert throttle.retry_after(key) == 0


# ── HTTP 层：真起服务，带 cookie 走一遍 ───────────────────────────────────


def _server(tmp_path):
    db = tmp_path / "login.db"
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("<!doctype html><title>app</title>", encoding="utf-8")
    srv = api.make_server(db, port=0, quiet=True, admin_token=ADMIN, max_calls=20,
                          web_root=web)
    host, port = srv.server_address[:2]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()

    def call(method, path, *, body=None, headers=None, form=None):
        conn = http.client.HTTPConnection(host, port, timeout=20)
        hdrs = dict(headers or {})
        if form is not None:
            data = urlencode(form).encode("utf-8")
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        elif body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        else:
            data = None
        conn.request(method, path, body=data, headers=hdrs)
        resp = conn.getresponse()
        payload = resp.read().decode("utf-8")
        out = SimpleNamespace(
            status=resp.status, text=payload,
            location=resp.getheader("Location"),
            set_cookie=resp.getheader("Set-Cookie") or "",
            ctype=resp.getheader("Content-Type") or "",
        )
        conn.close()
        return out

    def seed(username, password, name=""):
        conn = store.connect(db)
        try:
            return auth.create_account(conn, username, password, display_name=name)
        finally:
            conn.close()

    def json_call(method, path, *, body=None, cookie=None, headers=None):
        hdrs = dict(headers or {})
        if cookie:
            hdrs["Cookie"] = cookie
        resp = call(method, path, body=body, headers=hdrs)
        return resp.status, (json.loads(resp.text) if resp.text else None)

    yield SimpleNamespace(db=db, call=call, seed=seed, json_call=json_call,
                          admin={"X-Admin-Token": ADMIN})
    srv.shutdown()
    srv.server_close()
    th.join(timeout=5)


@pytest.fixture()
def login_server(tmp_path):
    yield from _server(tmp_path)


def _cookie_from(resp) -> str:
    return resp.set_cookie.split(";", 1)[0]


def _login(server, username, password):
    resp = server.call("POST", "/login", form={"username": username, "password": password})
    assert resp.status == 303, (resp.status, resp.text[:200])
    assert resp.set_cookie, "登录成功必须种 cookie"
    return resp


def test_root_without_login_goes_to_login_page(login_server):
    resp = login_server.call("GET", "/")
    assert resp.status == 303 and resp.location == "/login"
    page = login_server.call("GET", "/login")
    assert page.status == 200 and page.ctype.startswith("text/html")
    assert '<form' in page.text and 'name="username"' in page.text and 'name="password"' in page.text
    assert "<script" not in page.text.lower(), "登录页必须零脚本"
    assert "还没有开通任何账号" in page.text


def test_login_sets_httponly_cookie_and_lands_on_own_workbench(login_server):
    login_server.seed("s2025001", "secret123", "张三")
    resp = _login(login_server, "S2025001", "secret123")
    assert resp.location.startswith("/s/") and resp.location.endswith("/app")
    cookie = resp.set_cookie
    assert cookie.startswith("arena_login=")
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie and "Path=/" in cookie
    assert "Secure" not in cookie, "现在走 HTTP，写 Secure 浏览器会直接丢弃"

    # 带着 cookie 再访问根路径 → 同一个工作台；换浏览器没 cookie → 仍然先回登录页
    again = login_server.call("GET", "/", headers={"Cookie": _cookie_from(resp)})
    assert again.status == 303 and again.location == resp.location
    token = resp.location.split("/")[2]
    conn = store.connect(login_server.db)
    try:
        row = conn.execute("SELECT user_id FROM sessions WHERE token = ?", (token,)).fetchone()
        account = conn.execute(
            "SELECT user_id FROM user_accounts WHERE username = ?", ("s2025001",)
        ).fetchone()
    finally:
        conn.close()
    assert row is not None and str(row["user_id"]) == str(account["user_id"])


def test_login_lands_on_the_session_of_the_latest_submission(login_server):
    """登录入口跟「最近一次交卷」走：不能停在最早那条会话上，否则首页「上次」会显示旧报告。"""
    login_server.seed("s1", "secret123")
    first = _login(login_server, "s1", "secret123")
    token1 = first.location.split("/")[2]
    cookie = _cookie_from(first)

    def submit_on(token: str, content: str) -> None:
        login_server.call("POST", f"/s/{token}/tools/fetch_orders",
                          body={"offset": 0, "limit": 10}, headers={"Cookie": cookie})
        login_server.call("POST", f"/s/{token}/tools/write_report",
                          body={"path": "/workspace/report.json", "content": content},
                          headers={"Cookie": cookie})
        done = login_server.call("POST", f"/s/{token}/submit", headers={"Cookie": cookie})
        assert done.status in (200, 201), done.text[:200]

    submit_on(token1, '{"valid_count": 9, "total_amount": 861.24}')
    started = login_server.call("POST", f"/s/{token1}/start/dbg-002-invoice-report",
                                headers={"Cookie": cookie}, body={})
    assert started.status == 303, (started.status, started.text[:200])
    token2 = started.location.split("/")[2]
    assert token2 != token1
    submit_on(token2, '{"valid_count": 20, "total_amount": 12804}')

    again = _login(login_server, "s1", "secret123")
    assert again.location == f"/s/{token2}/app"


def test_two_accounts_never_share_progress(login_server):
    login_server.seed("alice", "secret123", "甲")
    login_server.seed("bob", "secret456", "乙")
    alice = _login(login_server, "alice", "secret123")
    bob = _login(login_server, "bob", "secret456")
    alice_token = alice.location.split("/")[2]
    bob_token = bob.location.split("/")[2]
    assert alice_token != bob_token
    alice_cookie = _cookie_from(alice)
    bob_cookie = _cookie_from(bob)

    # 甲用自己工作台链接交一张只拉了首页的答卷（0.25）
    login_server.call("POST", f"/s/{alice_token}/tools/fetch_orders",
                      body={"offset": 0, "limit": 10})
    login_server.call("POST", f"/s/{alice_token}/tools/write_report",
                      body={"path": "/workspace/report.json",
                            "content": '{"valid_count": 9, "total_amount": 861.24}'})
    submit = login_server.call("POST", f"/s/{alice_token}/submit",
                               headers={"Cookie": alice_cookie})
    assert submit.status in (200, 201), submit.text[:200]

    # 甲看得到自己的记录，乙看不到
    _, alice_dash = login_server.json_call("GET", f"/s/{alice_token}/dashboard",
                                           cookie=alice_cookie)
    _, bob_dash = login_server.json_call("GET", f"/s/{bob_token}/dashboard",
                                         cookie=bob_cookie)
    assert alice_dash["learner"]["user_id"] == "alice"
    assert bob_dash["learner"]["user_id"] == "bob"
    assert any(item["submitted"] for item in alice_dash["recent_sessions"])
    # 乙的登录入口本身是一条未交卷的会话，但绝不能看到甲交过的卷
    assert all(not item["submitted"] for item in bob_dash["recent_sessions"])
    assert alice_token not in [item["token"] for item in bob_dash["recent_sessions"]]


def test_wrong_password_and_unknown_user_look_the_same(login_server):
    login_server.seed("s1", "secret123")
    bad = login_server.call("POST", "/login", form={"username": "s1", "password": "nope123"})
    unknown = login_server.call("POST", "/login",
                                form={"username": "ghost", "password": "secret123"})
    assert bad.status == 401 and unknown.status == 401
    assert not bad.set_cookie and not unknown.set_cookie
    assert "用户名或密码不对" in bad.text and "用户名或密码不对" in unknown.text


def test_repeated_failures_get_throttled_even_with_correct_password(login_server):
    login_server.seed("s1", "secret123")
    for _ in range(5):
        resp = login_server.call("POST", "/login",
                                 form={"username": "s1", "password": "wrong-pass"})
        assert resp.status == 401
    locked = login_server.call("POST", "/login",
                               form={"username": "s1", "password": "secret123"})
    assert locked.status == 429
    assert "试错次数太多" in locked.text


def test_logout_deletes_server_side_session_and_clears_cookie(login_server):
    login_server.seed("s1", "secret123")
    resp = _login(login_server, "s1", "secret123")
    cookie = _cookie_from(resp)
    out = login_server.call("GET", "/logout", headers={"Cookie": cookie})
    assert out.status == 303 and out.location == "/login"
    assert "arena_login=;" in out.set_cookie and "Max-Age=0" in out.set_cookie
    # 旧 cookie 被服务端删了：再拿来访问根路径进不去
    again = login_server.call("GET", "/", headers={"Cookie": cookie})
    assert again.status == 303 and again.location == "/login"


def test_password_change_requires_login_and_kicks_other_devices(login_server):
    login_server.seed("s1", "secret123")
    first = _login(login_server, "s1", "secret123")      # 设备 A
    second = _login(login_server, "s1", "secret123")     # 设备 B
    assert login_server.call("GET", "/password").status == 303

    cookie = _cookie_from(first)
    wrong_old = login_server.call("POST", "/password", headers={"Cookie": cookie},
                                  form={"old_password": "bad-old", "new_password": "newpass456",
                                        "confirm_password": "newpass456"})
    assert wrong_old.status == 400 and "当前密码不对" in wrong_old.text
    mismatch = login_server.call("POST", "/password", headers={"Cookie": cookie},
                                 form={"old_password": "secret123", "new_password": "newpass456",
                                       "confirm_password": "newpass457"})
    assert mismatch.status == 400 and "不一样" in mismatch.text
    weak = login_server.call("POST", "/password", headers={"Cookie": cookie},
                             form={"old_password": "secret123", "new_password": "123",
                                   "confirm_password": "123"})
    assert weak.status == 400 and "至少 6 位" in weak.text

    changed = login_server.call("POST", "/password", headers={"Cookie": cookie},
                                form={"old_password": "secret123", "new_password": "newpass456",
                                      "confirm_password": "newpass456"})
    assert changed.status == 303 and changed.location == "/password?changed=1"
    fresh_cookie = _cookie_from(changed)
    # 当前设备用新 cookie 继续可用；另一台设备被踢下线
    assert login_server.call("GET", "/", headers={"Cookie": fresh_cookie}).status == 303
    other = login_server.call("GET", "/", headers={"Cookie": _cookie_from(second)})
    assert other.status == 303 and other.location == "/login"
    assert login_server.call("POST", "/login",
                             form={"username": "s1", "password": "secret123"}).status == 401
    assert _login(login_server, "s1", "newpass456").status == 303


def test_human_pages_require_login_of_the_session_owner(login_server):
    """A 方案（2026-12-17）：/s/<token>/... 人的页面必须本人登录；AI 端点仍只认 token。"""
    login_server.seed("s1", "secret123")
    login_server.seed("other", "secret123")
    resp = _login(login_server, "s1", "secret123")
    token = resp.location.split("/")[2]
    cookie = _cookie_from(resp)
    other_cookie = _cookie_from(_login(login_server, "other", "secret123"))

    # 没登录（旧链接直接打开）：页面去登录页，JSON 接口 401
    for path in (f"/s/{token}", f"/s/{token}/app", f"/s/{token}/guide",
                 f"/s/{token}/problems", f"/s/{token}/progress", f"/s/{token}/review",
                 f"/s/{token}/report"):
        anon = login_server.call("GET", path)
        assert anon.status == 303 and anon.location == "/login", path
    s, body = login_server.json_call("GET", f"/s/{token}/dashboard")
    assert s == 401 and body["error"]["code"] == "login_required"
    s, body = login_server.json_call("POST", f"/s/{token}/practice/start", body={"kind": "next"})
    assert s == 401 and body["error"]["code"] == "login_required"
    # 前端静态入口也不能绕过：/app/ 与 /app/?token= 没登录都去登录页
    for path in ("/app", "/app/", f"/app/?token={token}"):
        anon = login_server.call("GET", path)
        assert anon.status == 303 and anon.location == "/login", path

    # 登录了别人：页面回自己的工作台，接口 403
    wrong = login_server.call("GET", f"/s/{token}/app", headers={"Cookie": other_cookie})
    assert wrong.status == 303 and wrong.location == "/"
    s, body = login_server.json_call("GET", f"/s/{token}/dashboard", cookie=other_cookie)
    assert s == 403 and body["error"]["code"] == "not_your_session"

    # 登录本人：全部照常
    for path in (f"/s/{token}", f"/s/{token}/app", f"/s/{token}/guide",
                 f"/s/{token}/problems"):
        assert login_server.call("GET", path, headers={"Cookie": cookie}).status == 200, path
    s, _ = login_server.json_call("GET", f"/s/{token}/dashboard", cookie=cookie)
    assert s == 200

    # AI 直连的两条端点仍只认 token，不需要 cookie
    assert login_server.call("GET", f"/s/{token}/prompt.txt").status == 200
    call = login_server.call("POST", f"/s/{token}/tools/fetch_orders",
                             body={"offset": 0, "limit": 10})
    assert call.status == 200, call.text[:200]
    # 老的 /app/?token= 在有登录 cookie 时也只是打开登录后的工作台，不会凭 token 直进别人
    still = login_server.call("GET", f"/app/?token={token}", headers={"Cookie": cookie})
    assert still.status in (200, 303)


def test_cli_imports_roster_and_never_overwrites_existing_accounts(tmp_path, capsys):
    spec = importlib.util.spec_from_file_location("accounts_cli", ROOT / "scripts" / "accounts.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    db = tmp_path / "cli.db"
    roster = tmp_path / "roster.csv"
    roster.write_text("学号,姓名\nS001,张三\nS002,李四\n", encoding="utf-8-sig")
    out = tmp_path / "passwords.csv"
    rc = module.main(["import", "--db", str(db), "--roster", str(roster), "--out", str(out)])
    assert rc == 0
    printed = capsys.readouterr().out
    assert "新开 2" in printed
    lines = out.read_text(encoding="utf-8-sig").strip().splitlines()
    assert lines[0] == "账号,姓名,初始口令" and len(lines) == 3
    first_password = lines[1].split(",")[2]

    # 重跑：已有账号保留原口令，不覆盖
    rc = module.main(["import", "--db", str(db), "--roster", str(roster)])
    assert rc == 0
    assert "新开 0、已有保留原口令 2" in capsys.readouterr().out
    conn = store.connect(db)
    try:
        assert auth.authenticate(conn, "s001", first_password) == "s001"
    finally:
        conn.close()

    # 重置口令后旧口令失效
    rc = module.main(["passwd", "--db", str(db), "--user", "S001", "--password", "reset789"])
    assert rc == 0
    conn = store.connect(db)
    try:
        assert auth.authenticate(conn, "s001", first_password) is None
        assert auth.authenticate(conn, "s001", "reset789") == "s001"
    finally:
        conn.close()
