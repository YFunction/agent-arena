# 设计令牌映射表（B 线提案，2026-12-08）

> 目的：把 A 线 `src/arena/ui.py` 的 CSS 变量与 B 线 `web/src/styles/tokens.css`
> 按**角色**逐项对上，而不是“看起来差不多”就替换。**本表不要求两边数值相同**：
> A 线改的是变量名/引用点，改完视觉应与改前逐像素一致；数值统一是另一件事。

## 1. 颜色与状态

| 角色 | A 线 `ui.py` | B 线 `tokens.css` | 备注 |
|---|---|---|---|
| 正文 | `--ink` `#17233a` | `--color-text-primary` `#1d1d1f` | 角色相同，色值不同 |
| 次级正文 | `--ink-soft` `#5a6b86` | `--color-text-secondary` `#6e6e73` | 同上 |
| 标题/强调 | `--ink-strong` `#10203a` | `--color-text-primary` | B 线标题靠字重/字号，不单设色 |
| 弱说明 | `--muted` `#7d8aa3` | `--color-text-tertiary` `#86868b` | 同上 |
| 页面底色 | `--bg` `#f2f6fd` | `--color-bg-secondary` `#f5f5f7` | 角色相同 |
| 卡片底 | `--card` `#ffffff` | `--color-bg-primary` `#ffffff` | 相同 |
| 主色 | `--brand` `#2f6bed` | `--color-accent` `#0071e3` | 角色相同；B 线沿用 Apple 蓝 |
| 主色浅底 | `--brand-soft` `#b9d2fb` | `--color-accent-soft` `rgba(0,113,227,.1)` | 用法不同，不可直接互换 |
| 分隔线 | `--line-soft` `#eef4fc` | `--color-border-hairline` `rgba(0,0,0,.08)` | B 线更中性 |
| 输入框边 | `--line-input` `#cfdcf0` | `--color-border-hairline` | B 线没有单独的输入框边令牌 |
| 通过 | `--ok-ink` `#188363` / `--ok-bg` `#e6f4ee` | `--color-status-pass` `#188363` / `--color-status-pass-bg` `rgba(24,131,99,.09)` | 色相一致 |
| 未通过 | `--bad-ink` `#cc4148` / `--bad-bg` `#fbeaeb` | `--color-status-fail` `#cc4148` / `--color-status-fail-bg` `rgba(204,65,72,.09)` | 色相一致 |
| 没跑完 | `--blocked-ink` `#334155` / `--blocked-bg` `#eef2f7` | `--color-status-blocked` `#334155` / `--color-status-blocked-bg` `#eef2f7` | **2026-12-08 新增**，不再落到 warn |
| 证据不足 | `--unscored-ink` `#4b5563` / `--unscored-bg` `#f3f4f6` | `--color-status-unscored` `#4b5563` / `--color-status-unscored-bg` `#f3f4f6` | **2026-12-08 新增**，零红、零归因 |
| 非断言警告 | `--warn-ink` `#a66a19` / `--warn-bg` `#f9f0e4` | `--color-status-warn` `#a66a19` / `--color-status-warn-bg` `rgba(166,106,25,.1)` | 只给提示/工具状态，不用于断言 |

## 2. 形状、字体与版心

| 角色 | A 线 `ui.py` | B 线 `tokens.css` | 备注 |
|---|---|---|---|
| 卡片圆角 | `--radius` `20px` | `--radius-card` `20px` | 相同 |
| 小圆角 | `--radius-sm` `12px` | `--radius-sm` `12px` | 相同 |
| 卡片阴影 | `--shadow` `0 2px 8px rgba(0,0,0,.03), 0 4px 24px rgba(0,0,0,.06)` | `--shadow-card` 同值 | 相同 |
| 正文行高 | `--lh` `1.65` | `--leading-body` `1.5` | A 线长中文行更松；不强行统一 |
| 字距 | `--tracking` `-0.012em` | `--tracking-tight` `-0.025em` | 标题策略不同 |
| 无衬线 | `--font` | `--font-sans` | 同一类系统字体栈 |
| 等宽 | `--mono` | `--font-mono` | 同一类 |
| 版心 | `--measure` `720px` | `--container-max` `1120px` | **布局差异，不是令牌映射**；宽版见 `breakpoints.md` |

## 3. 使用规则

1. **状态色只认四态**：`pass / fail / blocked / unscored`；`warn` 只用于非断言提示，
   `neutral` 只用于普通标签。断言组件不得再把 `unscored` 映射成 `neutral`。
2. **A 线改引用时保留原值**：上表是角色对照，不是可直接替换的变量名清单。
   如要统一命名，先在 `ui.py` 的明暗主题里按原值定义新别名，再改引用；
   明暗两套截图都应与改前一致。直接引用 web 的变量会改变现有视觉。
3. **B 线新增颜色必须先登记本表**；`blocked` / `unscored` 两档已登记，后续不得再
   用 `warn` / `neutral` 顶替。
4. **移动端建议值**：触控目标 ≥44px、正文字号 ≥16px、单列页边距 16–20px；
   此处是后续实现建议，当前尚未在两端统一验收，不塞进颜色令牌表。

## 4. 当前缺口

- A 线页面尚未把 `ui.py` 的变量名改成右列（只做了本表）。
- B 线宽版布局未做（见 `breakpoints.md` §1 的 1440 档）。
- 两边的 `--measure` / `--container-max` 还不一致；这是布局问题，不能靠改名解决。
