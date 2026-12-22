"""登录页 / 修改密码页（2026-12-17）。

两张页面都是**服务端渲染、零脚本**：只有一个原生 `<form method="post">`。
理由与报告页同一条——没有脚本就没有可被注入的行为，口令也不会被前端代码碰到。
样式只用 `ui.STYLE` 里的令牌，不出现裸色值。
"""

from __future__ import annotations

import html

from . import ui

_CSS = """
.login-body {
  color-scheme: light; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Microsoft YaHei", sans-serif;
  --card: #ffffff; --ink: #111827; --ink-soft: #475569; --muted: #64748b;
  --line-input: #dbe3ef; --brand: #1769df; --brand-soft: #dbeafe; --on-brand: #ffffff;
  background: radial-gradient(ellipse at top, #dff6ff, #f5f7fb 65%); color: var(--ink);
  min-height: 100svh; display: flex; align-items: center; justify-content: center;
              padding: 24px 16px 40px; }
.login-shell { width: min(420px, 100%); max-width: none; margin: 0; }
.login-card::before { content: "Agent Arena"; display: block; color: var(--brand); font-weight: 700; margin-bottom: 20px; }
.login-card { border: 1px solid #e5e7eb; background: var(--card); border-radius: var(--radius); box-shadow: 0 14px 48px #21477412;
              padding: 28px 26px; }
.login-card h1 { color: var(--ink); margin-bottom: 6px; }
.login-lead { margin: 0 0 6px; color: var(--ink-soft); font-size: 14px; }
.login-form { display: flex; flex-direction: column; margin-top: 14px; }
.login-form label { margin-top: 12px; font-size: 14px; color: var(--ink-soft); }
.login-form input { margin-top: 5px; min-width: 0; min-height: 44px; padding: 10px 12px;
                    font: inherit; font-size: 16px; color: var(--ink);
                    background: #ffffff; border: 1px solid var(--line-input);
                    border-radius: var(--radius-sm); }
.login-form input:focus { outline: 2px solid var(--brand-soft); border-color: var(--brand); }
.login-btn { margin-top: 20px; min-height: 44px; padding: 10px 14px; font: inherit; font-weight: 600;
             color: var(--on-brand); background: var(--brand); border: 0;
             border-radius: var(--radius-sm); cursor: pointer; }
.login-note { margin: 14px 0 0; padding: 10px 12px; border-radius: var(--radius-sm);
              font-size: 14px; }
.login-note--error { background: var(--bad-bg); color: var(--bad-ink); }
.login-note--warn { background: var(--warn-bg); color: var(--warn-ink); }
.login-note--info { background: var(--ok-bg); color: var(--ok-ink); }
.login-foot { display: flex; justify-content: space-between; margin: 18px 0 0; font-size: 14px; }
.login-foot a, .login-help summary { color: var(--brand); }
.login-help { margin-top: 10px; font-size: 14px; color: var(--ink-soft); }
.login-help summary { cursor: pointer; width: fit-content; line-height: 44px; }
.login-help p { margin: 0; }
@media (max-width: 480px) {
  .login-body { padding: 16px; }
  .login-card { padding: 20px; }
  .login-card::before { margin-bottom: 12px; }
  .login-form { margin-top: 6px; }
}
"""


def _page(title: str, body: str) -> str:
    return (
        '<!DOCTYPE html>\n<html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{html.escape(title)}</title>"
        f"<style>{ui.STYLE}{_CSS}</style></head>"
        f'<body class="login-body"><main class="login-shell">{body}</main></body></html>'
    )


def render(*, error: str | None = None, notice: str | None = None,
           username: str = "", has_accounts: bool = True) -> str:
    """登录页。错误/提示文案由调用方给整句，页面不另拼逻辑。"""
    note = ""
    if error:
        note = f'<p class="login-note login-note--error" role="alert">{html.escape(error)}</p>'
    elif notice:
        note = f'<p class="login-note login-note--info" role="status">{html.escape(notice)}</p>'
    elif not has_accounts:
        note = ('<p class="login-note login-note--warn" role="status">'
                "这台服务器还没有开通任何账号，请联系老师或管理员。</p>")
    body = (
        '<div class="login-card">'
        "<h1>登录</h1>"
        f"{note}"
        '<form class="login-form" method="post" action="/login">'
        '<label for="username">用户名</label>'
        f'<input id="username" name="username" type="text" autocomplete="username" '
        f'required autofocus value="{html.escape(username)}">'
        '<label for="password">密码</label>'
        '<input id="password" name="password" type="password" '
        'autocomplete="current-password" required>'
        '<button class="login-btn" type="submit">登录</button>'
        "</form>"
        '<details class="login-help"><summary>登录遇到问题？</summary>'
        "<p>请联系老师开通账号或重置密码。</p></details>"
        "</div>"
    )
    return _page("登录 Agent Arena", body)


def render_password(*, username: str, error: str | None = None,
                    notice: str | None = None) -> str:
    """登录后才能进的「修改密码」页。"""
    note = ""
    if error:
        note = f'<p class="login-note login-note--error" role="alert">{html.escape(error)}</p>'
    elif notice:
        note = f'<p class="login-note login-note--info" role="status">{html.escape(notice)}</p>'
    body = (
        '<div class="login-card">'
        "<h1>修改密码</h1>"
        f'<p class="login-lead">{html.escape(username)}</p>'
        '<p class="login-lead">修改后，其他设备需重新登录。</p>'
        f"{note}"
        '<form class="login-form" method="post" action="/password">'
        '<label for="old_password">当前密码</label>'
        '<input id="old_password" name="old_password" type="password" '
        'autocomplete="current-password" required autofocus>'
        '<label for="new_password">新密码（至少 6 位）</label>'
        '<input id="new_password" name="new_password" type="password" '
        'autocomplete="new-password" required>'
        '<label for="confirm_password">再输一次新密码</label>'
        '<input id="confirm_password" name="confirm_password" type="password" '
        'autocomplete="new-password" required>'
        '<button class="login-btn" type="submit">保存新密码</button>'
        "</form>"
        '<p class="login-foot"><a href="/">返回工作台</a><a href="/logout">退出登录</a></p>'
        "</div>"
    )
    return _page("修改密码 Agent Arena", body)
