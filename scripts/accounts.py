"""账号管理入口（2026-12-17，登录页配套）。

    python scripts/accounts.py add    --db arena.db --user 20253001 --name 张三
    python scripts/accounts.py import --db arena.db --roster 学生名单.csv --out 初始口令.csv
    python scripts/accounts.py passwd --db arena.db --user 20253001
    python scripts/accounts.py list   --db arena.db

三种动作都**只在需要时打印一次口令**（生成的初始口令），库里只存 scrypt 哈希。
`import` 的名单 CSV：第一列账号（学号/昵称），第二列姓名（可缺）；已存在的账号不覆盖、
不重置口令——重跑名单是安全的，要改口令走 `passwd`。
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import auth, store  # noqa: E402


def _open(db: str):
    conn = store.connect(db)
    store.init_db(conn)
    return conn


def _cmd_add(args) -> int:
    password = args.password or auth.generate_password()
    conn = _open(args.db)
    try:
        account = auth.create_account(conn, args.user, password,
                                      display_name=args.name or "")
    except auth.AuthError as exc:
        print(f"没开成：{exc.message}")
        return 1
    finally:
        conn.close()
    print(f"已开通：{account['username']}  姓名：{account['display_name'] or '—'}")
    print(f"初始口令：{password}    （只显示这一次，请发给本人并提醒登录后修改）")
    if args.out:
        with open(args.out, "w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["账号", "姓名", "初始口令"])
            writer.writerow([account["username"], account["display_name"], password])
        print(f"已写出 {args.out}（含明文口令，发完就删，不要进仓库）")
    return 0


def _read_roster(path: str) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        for index, row in enumerate(csv.reader(handle), start=1):
            if not row or not any(cell.strip() for cell in row):
                continue
            first = row[0].strip()
            # 表头行：第一列写着"学号/账号/用户名"之类时跳过
            if index == 1 and first.lower() in ("学号", "账号", "用户名", "姓名", "user", "username",
                                               "student_id", "id", "name"):
                continue
            name = row[1].strip() if len(row) > 1 else ""
            if first:
                rows.append((first, name))
    return rows


def _cmd_import(args) -> int:
    roster = _read_roster(args.roster)
    if not roster:
        print("名单是空的：第一列账号，第二列姓名（可缺）")
        return 1
    conn = _open(args.db)
    created: list[dict] = []
    kept: list[dict] = []
    failed: list[tuple[str, str]] = []
    try:
        for username, name in roster:
            try:
                key = auth.normalize_username(username)
            except auth.AuthError as exc:
                failed.append((username, exc.message))
                continue
            existing = auth.get_account(conn, key)
            if existing is not None:
                kept.append({"username": key, "name": existing.get("display_name") or name})
                continue
            password = auth.generate_password()
            try:
                auth.create_account(conn, key, password, display_name=name or key)
            except auth.AuthError as exc:
                failed.append((username, exc.message))
                continue
            created.append({"username": key, "name": name or key, "password": password})
    finally:
        conn.close()

    print(f"名单 {len(roster)} 行：新开 {len(created)}、已有保留原口令 {len(kept)}、失败 {len(failed)}")
    for item in created:
        print(f"  {item['username']:<16} {item['name']:<10} 初始口令 {item['password']}")
    for username, reason in failed:
        print(f"  失败 {username}：{reason}")
    if args.out and created:
        with open(args.out, "w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["账号", "姓名", "初始口令"])
            for item in created:
                writer.writerow([item["username"], item["name"], item["password"]])
        print(f"已写出 {args.out}（仅含新开账号的明文口令，发完就删，不要进仓库）")
    return 1 if failed else 0


def _cmd_passwd(args) -> int:
    password = args.password or auth.generate_password()
    conn = _open(args.db)
    try:
        auth.set_password(conn, args.user, password)
    except auth.AuthError as exc:
        print(f"没改成：{exc.message}")
        return 1
    finally:
        conn.close()
    print(f"已重置 {auth.normalize_username(args.user)} 的口令：{password}")
    print("该账号在其他设备上的登录已失效。口令只显示这一次。")
    return 0


def _cmd_list(args) -> int:
    conn = _open(args.db)
    try:
        accounts = auth.list_accounts(conn)
    finally:
        conn.close()
    if not accounts:
        print("还没有任何账号。")
        return 0
    width = max(8, *(len(str(a["username"])) for a in accounts))
    print(f"{'账号':<{width}}  {'姓名':<10}开通时间")
    for account in accounts:
        print(f"{account['username']:<{width}}  "
              f"{(account.get('display_name') or '—'):<10}{account['created_at']}")
    print(f"\n共 {len(accounts)} 个账号。")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="练习台账号管理（登录页）")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--db", default="arena.db", help="SQLite 文件（不存在会自动建）")

    add_p = sub.add_parser("add", help="开一个账号（口令不给就随机生成）")
    common(add_p)
    add_p.add_argument("--user", required=True, help="登录名（学号或昵称，不区分大小写）")
    add_p.add_argument("--name", default="", help="显示名（姓名/昵称）")
    add_p.add_argument("--password", help="指定初始口令；不给就随机生成")
    add_p.add_argument("--out", help="把账号与初始口令写成 CSV")

    import_p = sub.add_parser("import", help="按名单 CSV 批量开账号（可重跑，不覆盖已有账号）")
    common(import_p)
    import_p.add_argument("--roster", required=True, help="CSV：第一列账号，第二列姓名（可缺）")
    import_p.add_argument("--out", help="把新开账号与初始口令写成 CSV")

    passwd_p = sub.add_parser("passwd", help="重置某账号口令并踢下线其所有登录")
    common(passwd_p)
    passwd_p.add_argument("--user", required=True)
    passwd_p.add_argument("--password", help="指定新口令；不给就随机生成")

    list_p = sub.add_parser("list", help="列出全部账号（不含口令）")
    common(list_p)

    args = parser.parse_args(argv)
    handlers = {"add": _cmd_add, "import": _cmd_import,
                "passwd": _cmd_passwd, "list": _cmd_list}
    return handlers[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
