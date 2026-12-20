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
- B 线宽版布局已做（判定带+分数卡 960 / 明细 720，见 `breakpoints.md`）。
- 两边的 `--measure` / `--container-max` 还不一致；这是布局问题，不能靠改名解决。

## 5. 字面量迁移表（P2，2026-12-10）

**背景**：B 线组件里原有 81 处写死色值（`scripts/inventory_colors.py` 可复核）。
写死意味着换主题时它们不跟着变。本轮全部改为语义令牌，**值一律取迁移前原值，零视觉变化**。

验收口径（可复跑）：
```bash
python scripts/inventory_colors.py            # 期望：共 0 处
cd web && npm run build                       # 须过
# 计算样式前后对比：1440 / 900 / 375 三档各 126 项逐值一致
# 报告页截图 MD5 前后相同
```

**白名单（不迁移，理由）**：`AssertionMark.tsx` 的 `#fff/#000` 是四态标记的印刷墨色，
故意不带色相，属灰度/丢背景色降级的一部分；`tokens.css` / `phosphor.css` 是令牌与主题定义本身。

| 迁移前字面量 | 语义 | 目标令牌 |
|---|---|---|
| `#fff`（作背景） | 卡片/次级底 | `--color-bg-elevated` |
| `#fff`（作文字） | 反白文字 | `--color-text-inverse` |
| `#f8faff` | 输入框底 | `--color-bg-input` |
| `#fbfcffed` | 底栏玻璃 | `--color-bg-glass-panel` |
| `#ffffffb8` | 会话胶囊 | `--color-bg-elevated-translucent` |
| `rgba(255,255,255,.84)` | 底栏玻璃（移动） | `--color-bg-glass-white` |
| `rgba(255,255,255,.72)` | 图标按钮玻璃 | `--color-bg-glass-button` |
| `rgba(255,255,255,.66)` | 会话胶囊玻璃 | `--color-bg-glass-chip` |
| `#ffffffbf` | 页脚链接底 | `--color-bg-footer-link` |
| `#f8fafc` / `#f1f5f9` / `#f4f5fa` / `#f3f4fb` | 动作行底/悬停 | `--color-bg-action` / `-hover` / `-quiet` / `--color-bg-hover-soft` |
| `#eef2f8` / `#eef0fb` / `#e7e7fb` / `#fff8e8` / `#f4f7fc` / `#fdfdff` | 媒体底/提示底/选中底/通告底/渐变/氛围 | `--color-bg-media` / `-callout` / `-selected` / `-notice` / `-card-grad` / `-body-glow` |
| `#d7dfea` / `#dbe1ea` / `#dbe1eb` / `#e2e8f0` / `#e1e5f0` / `#cfd4ea` / `#ead8a8` | 发丝线细分 | `--color-border-soft` / `-nav` / `-list` / `-control` / `-action` / `-callout` / `-notice` |
| `#3543660f` / `rgba(0,0,0,.1)` / `rgba(226,232,240,.9)` / `#cbd5e1` | 极淡边框/圆点 | `--color-border-media` / `-chip` / `-glass` / `--color-border-dot` |
| `#64748b` / `#94a3b8` / `#1e293b` / `#0f172a` / `#a2a2a8` | 文字层级 | `--color-text-muted` / `-quiet` / `-strong` / `--color-text-primary` / `--color-text-dot-idle` |
| `#d9def5` / `#f0f1ff` | 深底上的浅字 | `--color-text-on-dark-soft` / `-on-dark` |
| `#eff6ff` + `#bfdbfe` + `#1d4ed8` | 信息徽章 | `--color-info-bg` + `--color-badge-info-border` + `--color-badge-info` |
| `#ecfdf5` + `#a7f3d0` + `#047857` | 通过徽章 | `--color-badge-pass-bg` + `-border` + `-pass` |
| `#fffbeb` + `#fde68a` + `#b45309` | 警示徽章 | `--color-badge-warn-bg` + `-border` + `-warn` |
| `#f5f3ff` + `#ddd6fe` + `#6d28d9` | 换题徽章 | `--color-badge-next-bg` + `-border` + `-next` |
| `#2563eb` / `#059669` / `#d97706` / `#7c3aed` + 四组 glow | 任务卡强调 | `--color-info` / `-success` / `--color-deck-review` / `-deck-next` + 同名 `-glow` |
| `#3d426a` / `#4a4e80` / `#252849` / `#15192f` / `#15193280` / `#c8ccff21` | 报告英雄卡渐变（P3 由磷光接管） | `--report-hero-*` |
| `#555786` / `#252647` / `#26254e26` | 品牌标识 | `--brand-mark-from` / `-to` / `--brand-shadow` |
| `#1e1e1e` / `#d4d4d4` | 代码块 | `--color-code-bg` / `-code-text` |
| `#059669`（内联）/ `#d32f2f`（内联） | 成功/错误 | `--color-success` / `--color-danger` |
| `rgba(0,0,0,.28)` | 模态遮罩 | `--overlay-scrim` |
| 各组阴影字面量 | 阴影分层 | `--shadow-card-sm` / `-nav` / `-bottom-nav` / `-deck` / `-deck-incoming` |
| `--font-sans`（含 PingFang/雅黑） | 中文系统字体栈 | 保留原值迁入 `tokens.css`，**不换 webfont** |
