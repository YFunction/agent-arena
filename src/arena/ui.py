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

页面要能**离线打开、无外链、无脚本**（`report_html.py` 头部的硬规则，`hosting.py:1004` 同一条）。
变量在同一个 `<style>` 里展开，导出的 .html 仍是自包含单文件，断网双击就能看。
"""

# ── 令牌：唯一可以出现十六进制色值的地方 ──────────────────────────────────
TOKENS = """
:root {
  color-scheme: light;
  --ink: #1f2937;            /* 正文 */
  --ink-soft: #4b5563;       /* 正文里更淡的一层（提示句） */
  --ink-strong: #111827;     /* 标题 */
  --muted: #6b7280;          /* 次要说明 */
  --line: #e5e7eb;           /* 卡片边框 */
  --line-soft: #eef0f2;      /* 表格分隔线 */
  --line-input: #d6d9dd;     /* 输入框边框 */
  --bg: #f6f7f9;             /* 页面底色 */
  --card: #fff;
  --on-brand: #fff;          /* 主色上的文字 */
  --brand: #1d4ed8;          /* 链接 / 主操作 */
  --brand-soft: #bfdbfe;
  --code-bg: #f3f4f6;        /* 行内代码底 */
  --chip-bg: #f1f2f4;
  --pre-bg: #0f172a;         /* 代码块 */
  --pre-ink: #e2e8f0;
  --radius: 12px;
  --radius-sm: 8px;
  --measure: 720px;          /* 版心；空会话页单独覆盖成 560 */
  --font: -apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
  --mono: ui-monospace, Consolas, monospace;
  --lh: 1.65;

  /* 四态：B-79。ok/bad 是"判过了"，另两个是"没判"，但原因不同，不能共用一个身份。
     blocked = 他没跑完流程（没产物 / 崩了 / 超时）→ 蓝灰，下一步是"把流程跑完整"
     unscored = 我们没有证据（trace 截断 / 未上报）→ 中性灰，不许归因于他
     两个灰的**亮度也不同**（深蓝灰 vs 浅中灰），灰度打印仍可分，不只靠色相。 */
  --ok-bg: #e8f5ec;        --ok-ink: #1f7a3d;
  --bad-bg: #fdeaea;       --bad-ink: #b3261e;
  --blocked-bg: #eef2f7;   --blocked-ink: #334155;
  --unscored-bg: #f3f4f6;  --unscored-ink: #4b5563;
  --warn-bg: #fdf3e2;      --warn-ink: #8a5a00;   /* 非断言态的提示 */
}
"""

# ── 基础排版与组件：三页共用 ─────────────────────────────────────────────
BASE = """
* { box-sizing: border-box; }
body {
  margin: 0; padding: 18px 16px 40px;
  font: 16px/var(--lh) var(--font);
  color: var(--ink); background: var(--bg);
  -webkit-text-size-adjust: 100%;
}
main { max-width: var(--measure); margin: 0 auto; }
h1 { font-size: 22px; margin: 0 0 6px; color: var(--ink-strong); }
h2 { font-size: 16px; margin: 26px 0 10px; color: var(--ink-strong); }
h3 { font-size: 15px; margin: 18px 0 6px; }
a { color: var(--brand); }
.sub { color: var(--muted); font-size: 13px; margin: 0 0 18px; }
.muted { color: var(--muted); font-size: 13px; }
.note { color: var(--muted); font-size: 13px; }
.hint { color: var(--ink-soft); font-size: 14px; }
.fact { margin: 4px 0; }
.ttl { font-weight: 600; margin: 2px 0 6px; }
.foot { color: var(--muted); font-size: 12px; margin-top: 26px; }
.card { background: var(--card); border: 1px solid var(--line);
        border-radius: var(--radius); padding: 14px 16px; margin: 10px 0; }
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
.group { border: 1px solid var(--line); border-radius: var(--radius); background: var(--card);
         margin: 10px 0; padding: 0 16px; }
.group > summary { cursor: pointer; padding: 13px 2px; font-weight: 600;
                   color: var(--ink-strong); list-style: none; }
.group > summary::-webkit-details-marker { display: none; }
.group > summary::before { content: "\\25B8\\00a0"; color: var(--muted); }   /* ▸ */
.group[open] > summary::before { content: "\\25BE\\00a0"; }                  /* ▾ */
.group[open] > summary { border-bottom: 1px solid var(--line-soft); margin-bottom: 8px; }
/* 组内的断言卡不再各自描边：组已经是一个框，里面再用卡片边框会变成"框套框"。
   改用细分隔线，读起来像一张列表而不是一叠卡片。 */
.group .card { background: transparent; border: 0; border-bottom: 1px solid var(--line-soft);
               border-radius: 0; margin: 0; padding: 12px 0; }
.group .card:last-of-type { border-bottom: 0; }

.score { display: flex; align-items: baseline; gap: 10px; }
.score b { font-size: 34px; line-height: 1; }
.score span { color: var(--muted); font-size: 13px; }
.chips { margin-top: 8px; display: flex; flex-wrap: wrap; gap: 6px; }
.chip { font-size: 12px; padding: 2px 8px; border-radius: 999px;
        background: var(--chip-bg); color: var(--ink-soft); }
.q { margin: 10px 0 4px; font-weight: 600; }
textarea { width: 100%; min-height: 120px; padding: 10px 12px; font: inherit; font-size: 15px;
           border: 1px solid var(--line-input); border-radius: 10px; resize: vertical;
           background: var(--card); }
.submit-row { margin-top: 10px; display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
button { font: inherit; font-weight: 600; padding: 9px 18px; border: 0; border-radius: 9px;
         background: var(--brand); color: var(--on-brand); cursor: pointer; }
.saved { background: var(--ok-bg); color: var(--ok-ink); border-radius: 10px;
         padding: 10px 12px; font-size: 14px; margin: 0 0 10px; }
"""

# 报告页直接内联这一份；其它页面按需拼 TOKENS + BASE。
STYLE = TOKENS + BASE + REPORT
