"""账号与登录态（2026-12-17）：名单 + 初始口令的登录页后端。

## 为什么有这一层

在这之前"一个人是谁"只有两种答复：

1. **链接里的 token**（`/s/<token>/...`）：一人一条、转发即冒用；演示时所有人
   共用一条链接，进度全串在同一个用户名下。
2. **nginx 的口令弹框**：全站一个公共口令，分不清谁是谁，手机上每次弹框也难用。

登录页把"拿到链接 → 就是这个人"改成"用账号口令登录 → 进自己的工作台"：
`/login` 校验账号，成功后设一张 HttpOnly cookie 指向登录会话，再由服务端把
登录会话换成**这个人的工作台链接**（`/s/<home_token>/app`）跳过去。

## 三条边界

- **不动 token 那条线**：`/s/<token>/...`、`/s/<token>/tools/...`、`prompt.txt`
  一个字节不改——AI 直连托管会话仍靠 token，登录页只是人走的那扇门。
- **口令不存明文**：`hashlib.scrypt` + 每账号独立盐；库被拿走也不能直接读出密码。
- **登录态可撤销**：`login_sessions` 是服务端的一张表，退出登录删一行、改密码
  清掉该用户全部登录会话；不是签名 cookie 那种"知道密钥就能伪造"的形态。
"""

from __future__ import annotations

import hashlib
import hmac
import math
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Callable

from . import store

LOGIN_COOKIE = "arena_login"
LOGIN_TTL_DAYS = 30
MIN_USERNAME_LEN = 2
MAX_USERNAME_LEN = 64
MIN_PASSWORD_LEN = 6

# scrypt 参数：n=2^14、r=8、p=1 约 16 MiB 内存 / 每次几十毫秒，
# 对"名单里每人一个口令"的登录频率足够，也不至于在低配云主机上卡住。
_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_DKLEN = 32

# 初始口令字母表：去掉了 0/O/1/l/I 这类手抄容易看错的字符，老师念、学生输都少出错。
_PASSWORD_ALPHABET = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ23456789"


class AuthError(ValueError):
    """账号操作的前置条件不成立（用户名重复、口令太短等）。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _expire_stamp(stamp: str, days: int) -> str:
    base = datetime.fromisoformat(stamp)
    if base.tzinfo is None:
        base = base.replace(tzinfo=timezone.utc)
    return (base + timedelta(days=days)).isoformat(timespec="seconds")


def normalize_username(username: str) -> str:
    """登录名不区分大小写：存与查都用小写。"""
    if not isinstance(username, str):
        raise AuthError("bad_username", "用户名必须是字符串")
    value = username.strip().lower()
    if not (MIN_USERNAME_LEN <= len(value) <= MAX_USERNAME_LEN):
        raise AuthError(
            "bad_username",
            f"用户名长度要在 {MIN_USERNAME_LEN}–{MAX_USERNAME_LEN} 个字符之间",
        )
    if any(ch.isspace() or ord(ch) < 32 for ch in value):
        raise AuthError("bad_username", "用户名不能包含空白或控制字符")
    return value


def _check_password(password: str) -> None:
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LEN:
        raise AuthError("weak_password", f"密码至少 {MIN_PASSWORD_LEN} 位")


def generate_password(length: int = 10) -> str:
    """给新账号生成初始口令（只在开账号/重置时输出一次，库里只留哈希）。"""
    return "".join(secrets.choice(_PASSWORD_ALPHABET) for _ in range(length))


def _derive(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt,
        n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=_DKLEN,
    )


def hash_password(password: str) -> str:
    """`scrypt$n$r$p$salt_hex$digest_hex`；参数随哈希一起存，以后调参也能验旧口令。"""
    _check_password(password)
    salt = secrets.token_bytes(16)
    digest = _derive(password, salt)
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """校验口令。格式不认识时一律返回 False，不抛异常把登录接口打成 500。"""
    try:
        scheme, n, r, p, salt_hex, digest_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
        actual = hashlib.scrypt(
            password.encode("utf-8"), salt=salt,
            n=int(n), r=int(r), p=int(p), dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


# ── 账号 ────────────────────────────────────────────────────────────────────


def create_account(conn: sqlite3.Connection, username: str, password: str, *,
                   display_name: str = "", user_id: str | None = None) -> dict:
    """开一个账号。`user_id` 缺省就等于规范化后的用户名（与 host.py 的名单口径一致）。

    已存在的用户名直接抛 `AuthError`——批量导入时重复一行不能静默覆盖原口令。
    """
    name = normalize_username(username)
    _check_password(password)
    owner = (user_id or name).strip()
    if not owner:
        raise AuthError("bad_username", "user_id 不能为空")
    stamp = _utcnow()
    password_hash = hash_password(password)
    with store.atomic(conn):
        existing = conn.execute(
            "SELECT user_id FROM user_accounts WHERE username = ?", (name,)
        ).fetchone()
        if existing is not None:
            raise AuthError("username_taken", f"用户名已存在：{name}")
        conn.execute(
            "INSERT INTO users (user_id, display_name, created_at) VALUES (?, ?, ?) "
            "ON CONFLICT(user_id) DO NOTHING",
            (owner, display_name or name, stamp),
        )
        conn.execute(
            "INSERT INTO user_accounts (user_id, username, password_hash, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (owner, name, password_hash, stamp, stamp),
        )
    return {"user_id": owner, "username": name, "display_name": display_name or name}


def get_account(conn: sqlite3.Connection, username: str) -> dict | None:
    try:
        name = normalize_username(username)
    except AuthError:
        return None
    row = conn.execute(
        "SELECT a.user_id, a.username, a.password_hash, u.display_name "
        "FROM user_accounts a LEFT JOIN users u ON u.user_id = a.user_id "
        "WHERE a.username = ?", (name,),
    ).fetchone()
    return dict(row) if row is not None else None


def get_account_by_user(conn: sqlite3.Connection, user_id: str) -> dict | None:
    row = conn.execute(
        "SELECT a.user_id, a.username, u.display_name "
        "FROM user_accounts a LEFT JOIN users u ON u.user_id = a.user_id "
        "WHERE a.user_id = ?", (user_id,),
    ).fetchone()
    return dict(row) if row is not None else None


def list_accounts(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT a.user_id, a.username, u.display_name, a.created_at, a.updated_at "
        "FROM user_accounts a LEFT JOIN users u ON u.user_id = a.user_id "
        "ORDER BY a.username"
    ).fetchall()
    return [dict(row) for row in rows]


def has_accounts(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM user_accounts LIMIT 1").fetchone() is not None


def authenticate(conn: sqlite3.Connection, username: str, password: str) -> str | None:
    """用户名 + 口令 → `user_id`；失败返回 None（不区分"没这个用户"与"口令不对"）。

    用 `dummy` 哈希对不存在的用户也跑一次 scrypt，避免响应时间泄露用户名是否存在。
    """
    try:
        name = normalize_username(username)
    except AuthError:
        return None
    row = conn.execute(
        "SELECT user_id, password_hash FROM user_accounts WHERE username = ?", (name,)
    ).fetchone()
    if row is None:
        verify_password(password if isinstance(password, str) else "", _DUMMY_HASH)
        return None
    if not isinstance(password, str) or not verify_password(password, str(row["password_hash"])):
        return None
    return str(row["user_id"])


def set_password(conn: sqlite3.Connection, username: str, password: str) -> str:
    """改口令（管理员重置或本人修改），并把该用户所有登录会话踢下线。"""
    _check_password(password)
    name = normalize_username(username)
    password_hash = hash_password(password)
    stamp = _utcnow()
    with store.atomic(conn):
        row = conn.execute(
            "SELECT user_id FROM user_accounts WHERE username = ?", (name,)
        ).fetchone()
        if row is None:
            raise AuthError("no_account", f"没有这个账号：{name}")
        owner = str(row["user_id"])
        conn.execute(
            "UPDATE user_accounts SET password_hash = ?, updated_at = ? WHERE username = ?",
            (password_hash, stamp, name),
        )
        conn.execute("DELETE FROM login_sessions WHERE user_id = ?", (owner,))
    return owner


# 对不存在的用户做一次等价的 scrypt，抹平"用户名存不存在"的时间差。
_DUMMY_HASH = hash_password("arena-dummy-password-not-a-real-account")


# ── 登录会话（服务端可撤销的 cookie 状态） ─────────────────────────────────


def issue_login(conn: sqlite3.Connection, user_id: str, *,
                now: str | None = None, ttl_days: int = LOGIN_TTL_DAYS) -> str:
    token = secrets.token_urlsafe(24)
    stamp = now or _utcnow()
    expires = _expire_stamp(stamp, ttl_days)
    with store.atomic(conn):
        conn.execute(
            "INSERT INTO login_sessions (token, user_id, created_at, expires_at) "
            "VALUES (?, ?, ?, ?)",
            (token, user_id, stamp, expires),
        )
    return token


def resolve_login(conn: sqlite3.Connection, token: str | None, *,
                  now: str | None = None) -> str | None:
    """cookie 里的登录凭据 → `user_id`；过期/不存在都返回 None（顺手删过期行）。"""
    if not isinstance(token, str) or not (16 <= len(token) <= 128):
        return None
    stamp = now or _utcnow()
    row = conn.execute(
        "SELECT user_id, expires_at FROM login_sessions WHERE token = ?", (token,)
    ).fetchone()
    if row is None:
        return None
    if str(row["expires_at"]) <= stamp:
        with store.atomic(conn):
            conn.execute("DELETE FROM login_sessions WHERE token = ?", (token,))
        return None
    return str(row["user_id"])


def revoke_login(conn: sqlite3.Connection, token: str | None) -> None:
    if not isinstance(token, str) or not token:
        return
    with store.atomic(conn):
        conn.execute("DELETE FROM login_sessions WHERE token = ?", (token,))


def purge_expired_logins(conn: sqlite3.Connection, *, now: str | None = None) -> int:
    stamp = now or _utcnow()
    with store.atomic(conn):
        cur = conn.execute("DELETE FROM login_sessions WHERE expires_at <= ?", (stamp,))
    return int(cur.rowcount or 0)


def existing_home_token(conn: sqlite3.Connection, user_id: str) -> str | None:
    """这个人的工作台入口：最近一次交卷所在的那条会话；没交过卷则取最近开的会话。

    2026-12-18 由「最早一条」改成这样：最早那条永远停在第一道题，后来用别的会话
    又交了十几份卷，重新登录回到首页，「最近一次」是新的 100%，「上次」却还停在
    第一道的 25%。交卷排序与首页 `latest_submission` 同口径；一条交卷都没有时才退到
    最近一条会话（继续手上那条）。还没有会话返回 None，由调用方用默认题补开。
    """
    row = conn.execute(
        "SELECT s.token FROM sessions s JOIN submissions u ON u.submission_id = s.submission_id "
        "WHERE s.user_id = ? "
        "ORDER BY u.created_at DESC, u.submission_id DESC, s.rowid DESC LIMIT 1",
        (user_id,),
    ).fetchone()
    if row is None:
        row = conn.execute(
            "SELECT token FROM sessions WHERE user_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (user_id,),
        ).fetchone()
    return str(row["token"]) if row is not None else None


def cookie_header(token: str, *, max_age: int = LOGIN_TTL_DAYS * 86400) -> str:
    """登录 cookie：HttpOnly 防脚本读、SameSite=Lax 挡跨站 POST、Path=/ 全站可用。

    现在线上走 HTTP，所以**不写 `Secure`**（写了浏览器会直接丢弃 cookie）；
    上了 HTTPS 之后在这一个函数里补上即可。
    """
    return (f"{LOGIN_COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax; "
            f"Max-Age={int(max_age)}")


def clear_cookie_header() -> str:
    return f"{LOGIN_COOKIE}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"


# ── 防猜口令（内存滑窗，不落库） ───────────────────────────────────────────


class LoginThrottle:
    """同一来源对同一用户名连续失败 `max_failures` 次后锁 `window_seconds`。

    只存在进程内存里：重启即清空，够挡住在线猜口令；不写库是为了不让
    "试错记录"变成又一张要清理的表。键用 `ip|用户名`，一个人疯狂试不会
    把同一个 IP 下的别人一起锁死。
    """

    def __init__(self, *, max_failures: int = 5, window_seconds: int = 300,
                 clock: Callable[[], float] = time.monotonic):
        self.max_failures = max_failures
        self.window_seconds = window_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._fails: dict[str, list[float]] = {}

    def retry_after(self, key: str) -> int:
        """还要等多少秒（0 = 可以继续试）。"""
        now = self._clock()
        with self._lock:
            items = [t for t in self._fails.get(key, []) if now - t < self.window_seconds]
            if items:
                self._fails[key] = items
            else:
                self._fails.pop(key, None)
            if len(items) < self.max_failures:
                return 0
            remaining = self.window_seconds - (now - items[0])
            return max(1, int(math.ceil(remaining)))

    def record_failure(self, key: str) -> None:
        now = self._clock()
        with self._lock:
            items = [t for t in self._fails.get(key, []) if now - t < self.window_seconds]
            items.append(now)
            self._fails[key] = items

    def reset(self, key: str) -> None:
        with self._lock:
            self._fails.pop(key, None)
