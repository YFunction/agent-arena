"""页面共用的设计令牌与基础样式（B-80）。

## 为什么有这个文件

三个渲染器各带一份 CSS，而且已经漂了：正文黑分别 `#111827` / `#1c1f23` / `#1f2937`
（三个都不同），行高 1.65 / 1.65 / 1.7，字体族两个带 Segoe UI、一个不带，
版心 720 / 720 / 560 三处各写一遍。改一次配色要改三处，下一屏（列表页）会再多一份。

## 分三层，不是一份大 CSS

- `TOKENS`：颜色 / 字体 / 行高 / 圆角 / 版心。**换皮肤只改这一段**。
- `BASE`：三个页面都要的排版与组件（body、标题、表格、卡片、状态标签、按钮）。
- `FORM`：只有报告页的复述表单用（textarea / button）。

各页自己拼：`ui.STYLE + 页面特有`。页面特有那些（分数大字、薄弱点列表的间距）
留在各页，因为它们是那一页的形状，不是全站约定。

## 皮肤层留白（第 7 步之前不要改 `TOKENS` 的值）

现在这些值就是各页原本在用的原值，所以本步**看起来几乎不变**。
等参考截图来了，只改 `TOKENS` 里的十六进制，三个页面同时生效，结构一行不动。

## 为什么是 CSS 变量而不是生成 class

页面要能**离线打开、无外链**（`report_html.py` 头部的硬规则）。
变量在同一个 `<style>` 里展开，导出的 .html 仍是自包含单文件，断网双击就能看。

## 脚本：全站只有一段，而且只做侧栏收起（B-91）

到 B-90 为止四页都是零脚本。B-91 加了"侧栏可收起 + Ctrl+B"，这两件事零脚本做不到，
于是**把红线收窄成一条明确的边界**，而不是悄悄放开：

- 侧栏那一段脚本是 `SIDEBAR_SCRIPT`，内容固定、可审计，**发不出任何请求**；
- 它只由 `sidebar()` 输出，所以**离线导出的报告没有它**，导出版仍是严格零脚本；
- 判据 `tests/test_shell.py` + `smoke._script_free` 都按"先摘掉这一段，再查 `<script`"来判：
  多写一段照样红。
"""

import html

# ── 令牌：唯一可以出现十六进制色值的地方 ──────────────────────────────────
TOKENS = """
:root {
  color-scheme: light;

  /* 色值取的是外部视觉参考（PR #2 的 tokens.css）的**决策**，不是它的框架：
     近黑正文、浅底、单主色、大圆角、极轻的卡片投影。
     **B-95 起有两套皮肤**（蓝白 / 粉白），另一套在下面的 `:root[data-theme="pink"]` 里。
     这里默认是蓝白：底色带一点点蓝，卡片仍是纯白，所以"白"那一半还在——
     用户原话「我挺喜欢蓝白配色或者粉白配色」，不是要一个满屏蓝的界面。 */

  --ink: #17233a;            /* 正文：带一点蓝的近黑。纯黑在浅底上发硬 */
  --ink-soft: #5a6b86;       /* 更淡的一层（提示句） */
  --ink-strong: #10203a;     /* 标题：比正文再深一档，层级靠字号与字重 */
  --muted: #7d8aa3;          /* 次要说明 */
  --line-soft: #eef4fc;      /* 表格 / 组内分隔线（卡片已经无边框，`--line` 这个死令牌已删） */
  --line-input: #cfdcf0;
  --bg: #f2f6fd;             /* 页面底色：白里透蓝，不是蓝底 */
  --card: #fff;
  --on-brand: #fff;          /* 主色上的文字 */
  --brand: #2f6bed;          /* 链接 / 主操作 */
  --brand-soft: #b9d2fb;
  --code-bg: #eef3fb;
  --chip-bg: #e9f0fc;
  --pre-bg: #17233a;         /* 代码块 */
  --pre-ink: #f2f6fd;
  --radius: 20px;            /* 卡片（参考里 card 20 / lg 24） */
  --radius-sm: 12px;         /* 按钮、输入框、代码块 */
  --measure: 720px;          /* 版心；报告页覆盖成 1080，空会话页 560 */
  --font: -apple-system, "SF Pro Text", "Helvetica Neue", "Segoe UI",
          "PingFang SC", "Microsoft YaHei", sans-serif;
  --mono: "SF Mono", ui-monospace, Consolas, monospace;
  --lh: 1.65;                /* 参考是 1.5；1080 宽的单栏中文长行用 1.5 会挤 */
  --tracking: -0.012em;      /* 标题的紧字距 */
  --shadow: 0 2px 8px rgba(0, 0, 0, 0.03), 0 4px 24px rgba(0, 0, 0, 0.06);

  /* 四态：B-79。ok/bad 是"判过了"，另两个是"没判"，但原因不同，不能共用一个身份。
     blocked = 他没跑完流程（没产物 / 崩了 / 超时）→ 蓝灰，下一步是"把流程跑完整"
     unscored = 我们没有证据（trace 截断 / 未上报）→ 中性灰，不许归因于他
     两个灰的**亮度也不同**（深蓝灰 vs 浅中灰），灰度打印仍可分，不只靠色相。 */
  --ok-bg: #e6f4ee;        --ok-ink: #188363;
  --bad-bg: #fbeaeb;       --bad-ink: #cc4148;
  --blocked-bg: #eef2f7;   --blocked-ink: #334155;
  --unscored-bg: #f3f4f6;  --unscored-ink: #4b5563;
  --warn-bg: #f9f0e4;      --warn-ink: #a66a19;   /* 非断言态的提示 */

  /* 板块色：刷题区按知识点分组时，每条板块一条彩色左边 + 浅色底（B-98）。
     只是**分类标识**，不表示状态——"哪题过了"仍由文字 + 四态色表达，
     所以这三组不随皮肤换，也不参与任何判定。对比度实测（标题色对各自的浅底）：
     5.10 / 6.07 / 6.36，都过 AA 的 4.5；灰度打印时三块亮度递减，也仍分得开。 */
  --cat-1-bar: #0f766e;  --cat-1-bg: #ecfaf7;   /* 工具参数校验 */
  --cat-2-bar: #1d4ed8;  --cat-2-bg: #eef4ff;   /* 多步任务分解 */
  --cat-3-bar: #6d28d9;  --cat-3-bg: #f5f0ff;   /* 失败重试策略 */
}

/* ── 皮肤二：粉白 ────────────────────────────────────────────────────────
   只换颜色，结构与字号一个字节都不动。**四态色（ok / bad / blocked / unscored）
   故意不跟着换**：它们表达的是"判过了 / 没判 / 为什么没判"，换配色把"失败"染成
   粉色，"失败"就读不出来了。灰度打印时两套也仍然分得开（亮度差没变）。

   怎么切：`<html data-theme="pink">`，由侧栏那段脚本写在 `<html>` 上并记在
   localStorage；没有脚本的浏览器（含离线导出的报告）永远是默认的蓝白。 */
:root[data-theme="pink"] {
  --ink: #3a2028;
  --ink-soft: #7c5a66;
  --ink-strong: #2e1620;
  --muted: #9d8490;
  --line-soft: #fceff4;
  --line-input: #eccfd9;
  --bg: #fdf3f6;
  --card: #fff;
  --brand: #b8446f;
  --brand-soft: #f0bdd0;
  --code-bg: #fbeef3;
  --chip-bg: #fbeaf0;
  --pre-bg: #3a2028;
  --pre-ink: #fdf3f6;
}
"""

# ── 基础排版与组件：三页共用 ─────────────────────────────────────────────
BASE = """
* { box-sizing: border-box; }
body {
  /* 边距随视口走：窄屏 16px（不留会贴边），宽屏最多 32px（再多整页就显空）。
     上下不对称：顶部贴标题，底部留 56px 给"翻到底"的呼吸感。 */
  margin: 0; padding: clamp(16px, 2vw, 26px) clamp(16px, 3vw, 32px) 56px;
  font: 16px/var(--lh) var(--font);
  color: var(--ink); background: var(--bg);
  -webkit-text-size-adjust: 100%;
}
main { max-width: var(--measure); margin: 0 auto; }
/* 标题的层级靠字号 + 字重 + 紧字距，不靠换颜色（参考里的做法） */
h1 { font-size: 25px; font-weight: 700; letter-spacing: var(--tracking);
     margin: 0 0 6px; color: var(--ink-strong); }
h2 { font-size: 17px; font-weight: 600; letter-spacing: var(--tracking);
     margin: 28px 0 10px; color: var(--ink-strong); }
h3 { font-size: 15px; font-weight: 600; margin: 18px 0 6px; }
a { color: var(--brand); }
/* 没有"灰色小字"这一层了（B-91）：.muted / .note / .hint / .sub / .foot 一律是
   正文色 + 15px。这些类名还留着，是因为它们在各页标记"这一段是说明"，
   但**不再有更小更淡的第二套排版**——用户原话"灰色小字都太别扭了"。
   要恢复一层次要文字，得先想清楚哪些内容只该"顺带一提"，再加回来。 */
.sub, .muted, .note, .hint, .foot { color: var(--ink); font-size: 15px; }
.sub { margin: 0 0 18px; }
.fact { margin: 4px 0; }
.ttl { font-weight: 600; margin: 2px 0 6px; }
.foot { margin-top: 26px; }
/* 卡片：白底 + 极轻投影，不描边——描边加投影会显得脏（参考里也是只留投影） */
.card { background: var(--card); border: 0;
        border-radius: var(--radius); padding: 16px 18px; margin: 12px 0;
        box-shadow: var(--shadow); }
ul { margin: 6px 0; padding-left: 20px; }
li { margin: 3px 0; }
table { width: 100%; border-collapse: collapse; font-size: 14px; }
th, td { text-align: left; padding: 7px 6px; border-bottom: 1px solid var(--line-soft);
         vertical-align: top; }
th { color: var(--muted); font-weight: 600; }
code, pre { font-family: var(--mono); font-size: 13px; }
code { background: var(--code-bg); padding: 1px 4px; border-radius: 4px; }
pre { background: var(--pre-bg); color: var(--pre-ink); padding: 12px; border-radius: var(--radius-sm);
      overflow-x: auto; white-space: pre-wrap; }
.cta { display: inline-block; margin-top: 6px; padding: 10px 16px;
       background: var(--brand); color: var(--on-brand); text-decoration: none;
       border-radius: var(--radius-sm); font-weight: 600; }
.done { color: var(--brand); text-decoration: none;
        border-bottom: 1px solid var(--brand-soft); white-space: nowrap; }

/* 四页导航（做题 / 报告 / 掌握度 / 复习）。放共享层，因为四个页面都要一份。
   当前页是 <span aria-current="page">：**不靠颜色单独区分**——无脚本页面里
   "当前页"只剩样式这一条线索，一旦只给颜色，灰度打印或色盲就分不出来；
   所以它同时是"不可点的纯文字 + 加粗 + 淡一档"。 */

/* 外壳：左侧栏 + 主区（B-90）。
   以前导航是页面顶部一排 14px 小链接——比正文还小，又挤在标题上方，
   用户原话"太小、不方便"。现在是一个常驻左栏，主区只放内容。
   零脚本做不了抽屉，所以窄屏把左栏落成顶部一条（字号不缩，点击区不缩）。 */
.shell { display: grid; grid-template-columns: 208px minmax(0, 1fr);
         gap: clamp(20px, 3vw, 40px); max-width: 1280px; margin: 0 auto;
         align-items: start; }
/* 带右栏的外壳：刷题区像洛谷那样"左边导航、中间题库、右边公告与今日待办"。
   **右栏归外壳**（不是页面自己画一列 div），否则窄屏落成一栏时它会跑到主区下面
   变成一段很长、看起来像正文的尾巴——用户点进来会以为页面没加载完。 */
.shell.with-rail { grid-template-columns: 208px minmax(0, 1fr) 280px; }
.shell > main { max-width: none; margin: 0; }
.side { position: sticky; top: 20px; align-self: start; }
/* 两个按钮同一套外观：都只在脚本跑起来之后出现（没脚本点了没用），
   都放在侧栏底下——上面是"去哪"，下面是"这页怎么显示"。 */
.side-toggle, .theme-toggle { display: none; margin: 10px 0 0 12px; padding: 6px 10px; font: inherit;
               font-size: 13px; border: 0; border-radius: 10px; cursor: pointer;
               background: var(--chip-bg); color: var(--ink-soft); }
.side-open { display: none; position: fixed; left: 14px; top: 14px; z-index: 10;
             padding: 8px 12px; font: inherit; font-size: 14px; border: 0;
             border-radius: 10px; cursor: pointer; background: var(--card);
             color: var(--ink); box-shadow: var(--shadow); }
/* 脚本跑起来之后才显示"收起"——没脚本的浏览器里不给一个点了没反应的按钮 */
html.js .side-toggle { display: inline-block; }
html.js .theme-toggle { display: inline-block; }
body[data-side="off"] .side { display: none; }
body[data-side="off"] .shell { grid-template-columns: minmax(0, 1fr); }
/* 有右栏时收起左栏，右栏留着（它是"今日待办"，不是导航）。 */
body[data-side="off"] .shell.with-rail { grid-template-columns: minmax(0, 1fr) 280px; }
body[data-side="off"] .side-open { display: inline-block; }
.brand { font-weight: 700; font-size: 15px; letter-spacing: var(--tracking);
         color: var(--ink-strong); margin: 6px 0 14px; padding: 0 12px; }
.brand span { display: block; font-weight: 400; font-size: 13px; color: var(--ink-soft);
              letter-spacing: 0; margin-top: 3px; }
.nav { display: flex; flex-direction: column; gap: 2px; margin: 0 0 4px; font-size: 15px; }
.nav a, .nav span[aria-current] { display: block; padding: 9px 12px; border-radius: 10px;
                                 text-decoration: none; color: var(--ink); }
.nav a:hover { background: var(--chip-bg); text-decoration: none; }
.nav span[aria-current] { background: var(--chip-bg); font-weight: 600; color: var(--ink-strong); }
.side-account { display: flex; flex-direction: column; gap: 2px; margin: 2px 0 6px;
                padding: 8px 12px 0; border-top: 1px solid var(--line-soft); font-size: 13px; }
.side-account a { color: var(--ink-soft); text-decoration: none; padding: 3px 0; }
.side-account a:hover { color: var(--brand); }
/* 右栏只在 1240px 以上单独成列：1280 的壳减去 208 导航与 280 右栏，
   主区只剩 700 出头，题目行里的标题会被挤成两行三行——那还不如早点落成一栏。
   **这一条必须排在 1000px 那条之前**：两条 media query 在 900px 宽度上同时命中，
   后写的赢；顺序反了，手机上就会留着"208 + 主区"两列。 */
@media (max-width: 1240px) {
  .shell.with-rail { grid-template-columns: 208px minmax(0, 1fr); }
  /* 窄了以后右栏已经落进主区，收起左栏时不该再给它留 280px 的第二列 */
  body[data-side="off"] .shell.with-rail { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 1000px) {
  .shell, .shell.with-rail { grid-template-columns: 1fr; gap: 8px; }
  .side { position: static; }
  .brand { margin: 0 0 8px; padding: 0 2px; }
  .nav { flex-direction: row; flex-wrap: wrap; gap: 4px; }
  .nav a, .nav span[aria-current] { padding: 8px 14px; }
  .side-account { flex-direction: row; gap: 16px; padding: 6px 2px 0; }
}

/* 状态标签：符号 + 文案，两样都不靠颜色（灰度打印、色盲都要能分） */
.tag { display: inline-block; font-size: 12px; padding: 1px 8px; border-radius: 999px;
       margin-bottom: 6px; font-weight: 600; }
.tag.ok::before { content: "\\2713\\00a0"; }          /* ✓ */
.tag.bad::before { content: "\\2717\\00a0"; }         /* ✗ */
.tag.blocked::before { content: "\\0021\\00a0"; }     /* !  他没跑完流程 */
.tag.unscored::before { content: "\\003F\\00a0"; }    /* ?  我们没有证据 */
.tag.warn::before { content: "\\00b7\\00a0"; }        /* ·  其它提示 */
.tag.ok { background: var(--ok-bg); color: var(--ok-ink); }
.tag.bad { background: var(--bad-bg); color: var(--bad-ink); }
.tag.blocked { background: var(--blocked-bg); color: var(--blocked-ink); }
.tag.unscored { background: var(--unscored-bg); color: var(--unscored-ink); }
.tag.warn { background: var(--warn-bg); color: var(--warn-ink); }
"""

# ── 报告页特有：总判定、分组折叠、分数大字、薄弱点 chips、复述表单 ─────────
REPORT = """
.verdict { display: inline-block; font-size: 13px; font-weight: 600;
           padding: 3px 12px; border-radius: 999px; margin-right: 10px; }
.verdict.ok { background: var(--ok-bg); color: var(--ok-ink); }
.verdict.bad { background: var(--bad-bg); color: var(--bad-ink); }
.verdict.blocked { background: var(--blocked-bg); color: var(--blocked-ink); }
.verdict.unscored { background: var(--unscored-bg); color: var(--unscored-ink); }
.verdict.voided { background: var(--warn-bg); color: var(--warn-ink); }

/* 分组：原生 <details>，不需要脚本；通过组默认收起（简报到 L1 的要求） */
.group { border: 0; border-radius: var(--radius); background: var(--card);
         margin: 12px 0; padding: 0 clamp(14px, 2vw, 24px); box-shadow: var(--shadow); }
.group > summary { cursor: pointer; padding: 13px 2px; font-weight: 600;
                   color: var(--ink-strong); list-style: none; }
.group > summary::-webkit-details-marker { display: none; }
.group > summary::before { content: "\\25B8\\00a0"; color: var(--muted); }   /* ▸ */
.group[open] > summary::before { content: "\\25BE\\00a0"; }                  /* ▾ */
.group[open] > summary { border-bottom: 1px solid var(--line-soft); margin-bottom: 8px; }
/* 组内的断言卡不再各自描边：组已经是一个框，里面再用卡片边框会变成"框套框"。
   改用细分隔线，读起来像一张列表而不是一叠卡片。
   **左右要留 10px**（用户原话「让这几个字往右边移动一点」）：之前是 `12px 0`，
   文字直接顶着组的左内边，标题看起来像贴在框线上。border-bottom 画在 padding 之外，
   所以线仍然从框的左边通到右边，只是文字退进来一点。 */
.group .card { background: transparent; border: 0; border-bottom: 1px solid var(--line-soft);
               border-radius: 0; margin: 0; padding: 12px 10px; }
.group .card:last-of-type { border-bottom: 0; }

.score { display: flex; align-items: baseline; gap: 10px; }
.score b { font-size: 36px; line-height: 1; letter-spacing: var(--tracking); }
.score span { color: var(--ink-soft); font-size: 14px; }

/* L2：期望 vs 实际。**并排是硬要求**——上下堆叠时人要来回扫行，对照就失效了。
   只有窄屏（<640）才落成一栏，那时宽度本来就不够两栏。
   **不给灰底**（B-90）：灰块每块自带 padding，字号又小，读起来像被挤在格子里；
   现在只留小标签 + 正常字号，两列之间靠间距分开。 */
.cmp { display: grid; grid-template-columns: 1fr 1fr; gap: 10px 28px; margin: 12px 0 4px; }
.cmp h4 { margin: 0 0 5px; font-size: 13px; font-weight: 600;
          color: var(--ink-soft); letter-spacing: 0; }
.cmp .v { font-size: 15px; line-height: 1.6; }
@media (max-width: 640px) { .cmp { grid-template-columns: 1fr; gap: 12px; } }

/* 逐字段对照：字段名窄、两个数值宽；差异只标"实际"那一格，
   红色指差异不指人（判据本身可能写错，页面不给判据背书） */
.diffs { margin: 12px 0 6px; }
.diffs thead th { color: var(--ink-soft); font-weight: 600; }
.diffs .k { width: 26%; }
.diffs td.off { color: var(--bad-ink); font-weight: 600; }

/* L3：证据折叠。卡内一份（只含这一项看的那几次调用）、页底一份（全部调用）。
   都是原生 details，零脚本，不记展开状态。 */
.evd { margin: 12px 0 2px; }
.evd > summary { cursor: pointer; color: var(--brand); font-size: 13px; font-weight: 500;
                 list-style: none; }
.evd > summary::-webkit-details-marker { display: none; }
.evd > summary::before { content: "\\25B8\\00a0"; color: var(--muted); }
.evd[open] > summary::before { content: "\\25BE\\00a0"; }
.evd table { margin-top: 10px; font-size: 13px; }
.evd .card { box-shadow: none; padding: 0; margin: 0; }
.chips { margin-top: 8px; display: flex; flex-wrap: wrap; gap: 6px; }
.chip { font-size: 12px; padding: 2px 8px; border-radius: 999px;
        background: var(--chip-bg); color: var(--ink-soft); }
.q { margin: 10px 0 4px; font-weight: 600; }
textarea { width: 100%; min-height: 120px; padding: 10px 12px; font: inherit; font-size: 15px;
           border: 1px solid var(--line-input); border-radius: var(--radius-sm); resize: vertical;
           background: var(--card); }
.submit-row { margin-top: 10px; display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
button { font: inherit; font-weight: 600; padding: 9px 18px; border: 0; border-radius: var(--radius-sm);
         background: var(--brand); color: var(--on-brand); cursor: pointer; }
.saved { background: var(--ok-bg); color: var(--ok-ink); border-radius: var(--radius-sm);
         padding: 10px 12px; font-size: 14px; margin: 0 0 10px; }
"""

# 报告页直接内联这一份；其它页面按需拼 TOKENS + BASE。
STYLE = TOKENS + BASE + REPORT


# ── 左侧栏：五页共用的唯一导航实现 ────────────────────────────────────────

# "用户须知"排最后：它是查手册，不是日常动作，放前面会把四页的操作路径挤开一位。
# "刷题区"紧跟"做题"：做题是手上这一道，刷题区是全部题目（B-98，参考洛谷的题库格局）。
NAV_ITEMS = (("today", "做题", ""), ("problems", "刷题区", "/problems"),
             ("report", "我的报告", "/report"),
             ("progress", "掌握度", "/progress"), ("review", "复习", "/review"),
             ("guide", "用户须知", "/guide"))


# 侧栏的收起/展开 + 配色切换。**全站唯一的一段脚本**，所以它必须一直这么小：
# 只做四件事（收起、Ctrl+B、换配色、把两个选择记在 localStorage），
# 不取任何外部资源，发不出任何请求。
# 离线导出的报告没有侧栏、也没有这一段（`report_html.render_html` 不给 nav）——
# 所以导出版永远是默认的蓝白，用户选的粉白不会跟过去。那是对的：
# 一份要能断网双击打开的单文件，不该依赖浏览器里存过什么。
SIDEBAR_SCRIPT = """
<script>
(function () {
  var KEY = "arena.side";
  var body = document.body;
  var toggles = [document.getElementById("side-toggle"), document.getElementById("side-open")];
  function apply(off) {
    body.setAttribute("data-side", off ? "off" : "on");
    for (var i = 0; i < toggles.length; i++) {
      if (toggles[i]) toggles[i].setAttribute("aria-expanded", off ? "false" : "true");
    }
  }
  function read() {
    try { return localStorage.getItem(KEY) === "off"; } catch (e) { return false; }
  }
  function save(off) {
    try { localStorage.setItem(KEY, off ? "off" : "on"); } catch (e) {}
  }
  function toggle() { var off = body.getAttribute("data-side") === "off"; apply(!off); save(!off); }

  /* 配色：写在 <html data-theme>，两套 CSS 变量按它取值（见 TOKENS）。
     记在 localStorage；取不到就当蓝白——隐私模式下 localStorage 会抛，不能让它连累收起。 */
  var TKEY = "arena.theme";
  var themeBtn = document.getElementById("theme-toggle");
  function applyTheme(name) {
    var pink = name === "pink";
    document.documentElement.setAttribute("data-theme", name);
    if (themeBtn) {
      themeBtn.setAttribute("aria-pressed", pink ? "true" : "false");
      /* 读屏只念 aria-label，念不出 aria-pressed 的含义：把"当前是哪套"写进名字里。
         title 不保证被播报，所以它不能当唯一通道。 */
      themeBtn.setAttribute("aria-label", "换配色，当前" + (pink ? "粉白" : "蓝白"));
    }
  }
  function readTheme() {
    try { return localStorage.getItem(TKEY) === "pink" ? "pink" : "blue"; } catch (e) { return "blue"; }
  }
  function saveTheme(name) {
    try { localStorage.setItem(TKEY, name); } catch (e) {}
  }

  document.documentElement.className += " js";
  apply(read());
  applyTheme(readTheme());
  for (var i = 0; i < toggles.length; i++) {
    if (toggles[i]) toggles[i].addEventListener("click", toggle);
  }
  if (themeBtn) themeBtn.addEventListener("click", function () {
    var next = document.documentElement.getAttribute("data-theme") === "pink" ? "blue" : "pink";
    applyTheme(next);
    saveTheme(next);
  });
  document.addEventListener("keydown", function (e) {
    if ((e.ctrlKey || e.metaKey) && (e.key === "b" || e.key === "B")) {
      e.preventDefault();
      toggle();
    }
  });
})();
</script>
"""


def strip_sidebar_script(page: str) -> str:
    """摘掉侧栏那一段脚本后的页面。

    判据里那句"这一页不许有脚本"要跟着 B-91 收窄：侧栏那一段是**白名单里的唯一一段**，
    摘掉它之后剩下的部分必须仍然是零脚本。这样"多写一段"照样红，
    而不用在每个测试里重复一遍"允许侧栏脚本"的例外。
    """
    return page.replace(SIDEBAR_SCRIPT, "")


def sidebar(root: str, current: str) -> str:
    """左侧栏（导航 + 品牌 + 收起按钮）。

    `root` 是 `/s/<token>`——**只有路径，不带主机**。
    不带主机是刻意的：报告页会被学生单独存下来，也可能经反向代理换个域名访问；
    写死 `http://<host>` 会在换端口、换域名那天全部失效，而只写路径在任何入口都成立。

    `<nav>` 只包链接，品牌与按钮在外——把标题也算进导航列表，"当前页"那条断言就会跟着变。
    """
    links = []
    for key, label, suffix in NAV_ITEMS:
        text = html.escape(label)
        if key == current:
            links.append(f'<span aria-current="page">{text}</span>')
        else:
            links.append(f'<a href="{html.escape(f"{root}{suffix}")}">{text}</a>')
    return (
        '<aside class="side" id="side">'
        '<div class="brand">练习台<span>这条链接就是你的编号</span></div>'
        f'<nav class="nav">{"".join(links)}</nav>'
        '<div class="side-account">'
        '<a href="/password">修改密码</a>'
        '<a href="/logout">退出登录</a>'
        '</div>'
        '<button type="button" class="side-toggle" id="side-toggle"'
        ' aria-controls="side" aria-expanded="true"'
        ' title="收起侧栏（Ctrl+B）">收起</button>'
        '<button type="button" class="theme-toggle" id="theme-toggle"'
        ' aria-pressed="false" aria-label="换配色，当前蓝白"'
        ' title="换配色（蓝白 / 粉白）">换配色</button>'
        "</aside>"
        '<button type="button" class="side-open" id="side-open"'
        ' aria-controls="side" aria-expanded="false"'
        ' title="展开侧栏（Ctrl+B）">菜单</button>'
        + SIDEBAR_SCRIPT
    )
