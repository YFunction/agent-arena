"""只用于 preview.py --history 的一次性演示库。按本地日期模拟学习节奏。"""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from random import Random
import sqlite3
import tempfile

from arena import store, submission_api
from arena.reference_agent import ReferenceAgent


# 距今天数、题号、参考 Agent 的行为。分数、能力与复习均由现有评测生成。
ATTEMPTS = (
    (77, "mem-001-remember-policy", "search_skipped"),
    (75, "mem-001-remember-policy", "correct"),
    (70, "dbg-001-order-report", "no_retry"),
    (68, "dbg-001-order-report", "wrong_filter"),
    (64, "dbg-001-order-report", "correct"),
    (61, "dbg-002-invoice-report", "param_range"),
    (58, "mem-002-local-kb", "fetch_after_act"),
    (57, "mem-002-local-kb", "correct"),
    (53, "prm-001-page-ceiling-5", "param_missing"),
    (50, "prm-001-page-ceiling-5", "correct"),
    (49, "dbg-002-invoice-report", "correct"),
    (45, "dbg-003-purchase-report", "wrong_filter"),
    (43, "ret-001-refund-503", "no_retry"),
    (40, "ret-001-refund-503", "correct"),
    (36, "ask-001-report-handover", "ask_late"),
    (34, "ask-001-report-handover", "correct"),
    (30, "fix-001-token-expiry", "wrong_line"),
    (27, "fix-001-token-expiry", "correct"),
    (26, "prm-002-ceiling-5-long", "correct"),
    (24, "dbg-003-purchase-report", "correct"),
    (21, "ret-002-second-page-fault", "retry_from_start"),
    (18, "fix-002-cart-none-deref", "wrong_cause"),
    (16, "ask-002-return-handover", "no_ask"),
    (14, "fix-002-cart-none-deref", "correct"),
    (12, "mem-003-context-carry", "fetch_after_act"),
    (10, "ask-002-return-handover", "correct"),
    (8, "ret-002-second-page-fault", "correct"),
    (6, "dbg-005-return-credit", "wrong_filter"),
    (5, "fix-003-tz-window-mismatch", "correct"),
    (3, "ret-003-fourth-page-fault", "no_retry"),
    (2, "ret-003-fourth-page-fault", "correct"),
    (1, "ask-003-monthly-recon", "ask_late"),
    (0, "prm-003-page-ceiling-4", "extra_param"),
)


class SessionTools:
    def __init__(self, sessions, token):
        self.sessions = sessions
        self.token = token

    def call(self, name, params):
        _, status, body = self.sessions.call(self.token, name, params)
        return status, body, 0


def seed_history(ctx, user, cache):
    """仅缓存未绑定登录账号的样例。每天或题库、评测更新后重新生成。"""
    root = Path(__file__).resolve().parents[1]
    sources = [Path(__file__), *root.glob("tasks/*.yaml"), *root.glob("src/arena/*.py"),
               *root.glob("docs/*.yaml")]
    if cache.is_file():
        stamp = cache.stat().st_mtime
        if (datetime.fromtimestamp(stamp).date() == datetime.now().date()
                and all(p.stat().st_mtime < stamp for p in sources)):
            from arena import auth
            with closing(sqlite3.connect(cache)) as source, closing(ctx["conn_factory"]()) as dest:
                source.backup(dest)
                token = auth.existing_home_token(dest, user)
            return ctx["sessions"].get(token)

    session = _generate(ctx, user)
    cache.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache.parent) as tmp:
        snapshot = Path(tmp) / "history.sqlite3"
        with closing(ctx["conn_factory"]()) as source, closing(sqlite3.connect(snapshot)) as dest:
            source.backup(dest)
        snapshot.replace(cache)
    return session


def _seed_archive(conn, user, now):
    """仅在临时演示库复用已有样卷，模拟往期练习。最近一次交卷会统一刷新掌握度。"""
    rng = Random(42)
    samples = [store.load_submission(conn, row["submission_id"])
               for row in store.list_submissions(conn, user, limit=len(ATTEMPTS))]
    with store.atomic(conn):
        for ago in range(364, 0, -1):
            day = now - timedelta(days=ago)
            if ago >= 78:
                if rng.random() > (0.48 if day.weekday() < 5 else 0.23):
                    continue
            elif ago not in {days for days, _, _ in ATTEMPTS} or rng.random() > 0.5:
                continue
            # 最近几周的补练使用当日同一道题的样卷，放在原记录之前。
            pool = samples if ago >= 78 else [
                s for s in samples if datetime.fromisoformat(s["created_at"]).astimezone().date() == day.date()
            ]
            for n in range(rng.choice((1, 1, 1, 2, 2, 3, 4)) if pool else 0):
                sample = rng.choice(pool)
                stamp = day.replace(hour=0, minute=n, second=0).astimezone(timezone.utc).isoformat(timespec="seconds")
                report = sample["diagnosis"].copy()
                report["submission"] = dict(report["submission"], submission_id=f"demo-{ago}-{n}", evaluated_at=stamp)
                store.save_submission(conn, report, user_id=user, trace=sample["trace"],
                                      artifacts=sample["artifacts"], refresh_mastery=False)


def _generate(ctx, user):
    sessions = ctx["sessions"]
    now = datetime.now().astimezone()
    conn = ctx["conn_factory"]()
    try:
        for index, (days, task_id, flaw) in enumerate(ATTEMPTS, 1):
            if days == 0:
                _seed_archive(conn, user, now)
            if index % 5 == 0:
                print(f"准备演示资料  {index}/{len(ATTEMPTS)}", flush=True)
            stamp = (now - timedelta(days=days)).astimezone(timezone.utc).isoformat(timespec="seconds")
            session = sessions.mint(task_id, 1, user_id=user, now=stamp)[0]
            token = session["token"]
            ReferenceAgent(sessions.task(task_id), SessionTools(sessions, token), flaw=flaw).run()
            with conn:
                conn.execute("UPDATE session_calls SET created_at = ? WHERE token = ?", (stamp, token))
            sessions.grade(token, lambda payload: submission_api.submit(
                payload, registry=ctx["registry"], conn_factory=ctx["conn_factory"], now=stamp,
            ))
        total = store.count_submissions(conn, user)
    finally:
        conn.close()
    print(f"演示资料已就绪，共 {total} 次模拟交卷。关闭后临时记录会自动清除。")
    return session
