# 外部评审请求：界面层（2026-12-05 这一轮改动）

> **只外发这一份文件就够了。** 不需要仓库、不需要跑代码、不需要版本号。

## 0 任务书

你是一位资深的 Web 前端 + 可访问性评审。下面是一套中文学习网页的**界面层片段**。
页面是服务端渲染的静态 HTML，客户端只有一段极小的内联脚本。

本轮改了四件事：① 一个页面渲染函数的结构（它刚出过一次"标签不平衡"的故障）；
② 那段侧栏脚本（新增了配色切换）；③ 配色从一套变成两套；④ 新增一页纯文字说明。

**请你只做三件事：**

1. 找出**事实上站不住**的地方：说法与代码不符、边界没处理、标签不平衡、变量存在空档；
2. 指出**行为兑现不了**的文案：页面上说了，但代码做不到或没写；
3. 对 §3 的 T1–T6 逐条判断：**成立 / 不成立 / 无法判断**（无法判断时说清缺什么）。

**请不要做：** 不要给完整改写稿，不要建议换框架，不要评价产品方向或商业价值，
不要推测你没看到的文件内容。**凡是推测，请标成「推测」；不确定就说「不确定」。**

## 1 三条约束（请拿它们当判据）

1. 服务端渲染的页面，客户端**只有一段内联脚本**（§2.2），它**不许发出任何网络请求**；
2. 离线导出的报告是**完全零脚本**的单文件 HTML，要能断网双击打开；
3. 页面上**没有"灰色小字"这一层**：所有说明文字与正文同色、同字号。

## 2 材料（原文照录，未删改）

### 2.1 掌握度页的渲染函数（Python）

```python
def render_mastery_page(user_id: str, rows: list[dict], *, root: str,
                        as_of: str | None = None) -> str:
    """掌握度页。**不排名、不出现别人的数、不出现机器码**（技能名走词表）。"""
    blocks = []
    for row in rows:
        p = row["p"]
        if p is None:
            # 只留"还没有可用的证据"这半句：为什么空着不是 0，页尾「用户须知」说一次就够，
            # 贴在每一行下面会把三个技能撑成三段同样的话，读起来像没话说。
            blocks.append(
                '<div class="skill-row"><div class="top">'
                f'<span>{html.escape(str(row["skill"]))}</span>'
                '<span class="muted">还没有可用的证据</span></div></div>'
            )
            continue
        width = max(0, min(100, round(p * 100)))
        # 开标签必须给 `.skill-row`：只写 `.top` 再把 `</div></div>` 收尾，等于每行多一个
        # 闭合标签，第一行末尾就把外层 `.card` 关掉了——后面的行直接铺到整页宽、连左栏都盖住
        # （用户截图原话「下面那一条太宽了，显得突兀」）。`p is None` 的分支一直是对的，
        # 只有有证据的这一支漏了，所以空用户那条用例看不出来。
        lines = [f'<div class="skill-row"><div class="top">'
                 f'<span>{html.escape(str(row["skill"]))}</span>'
                 f'<span class="p">{p:.2f}</span></div>',
                 f'<div class="bar"><span style="width:{width}%"></span></div>',
                 '<div class="note">'
                 f'{html.escape(str(row["observations"]))} 次观察　'
                 f'{html.escape(str(row["trend"]))}']
        if row["decayed"] is not None:
            lines.append(f'　按今天算已降到 {row["decayed"]:.2f}')
        if row["decay_note"]:
            lines.append(f'　（没按时间折旧：{html.escape(str(row["decay_note"]))}）')
        if row["gate_bad"]:
            lines.append(f'　· 其中 {row["gate_bad"]} 份整份不合格，证据仍计入')
        lines.append("</div></div>")
        blocks.append("".join(lines))

    empty = ('<div class="card muted">你还没有交过卷——掌握度不猜，'
             "等你做完第一道题。</div>") if not any(
        row["p"] is not None for row in rows) else ""

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>掌握度</title>
<style>{ui.STYLE}{_PAGES_CSS}</style></head>
<body><div class="shell">
{nav_html(root, "progress")}
<main>
<h1>掌握度</h1>
{empty}
<div class="card">{"".join(blocks) or '<div class="muted">还没有技能记录。</div>'}</div>
<details class="guide"><summary>用户须知：这张表怎么读</summary>
<div class="body">
<p><b>数是怎么来的</b>：每次交卷都会给"这个技能"加一条证据——过得多、分数高，数往上走；
错了往下走，但不会一跳到底。</p>
<p><b>为什么会往下掉</b>：时间久了会自然往下掉，所以旁边还有"按今天算"的值——
那是遗忘，不是你退步。</p>
<p><b>空着是什么意思</b>：没做过就是没做过，不写 0，也不猜。</p>
<p><b>这里没有排名</b>：别人做到多少，这张表不显示，也不参与任何评比。</p>
</div></details>
</main></div></body></html>
"""
```

### 2.2 侧栏脚本（全站唯一的一段 JS）

```javascript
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
</script>```

### 2.3 两套配色变量（CSS，全部颜色只在这里定义一次）

```css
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
}```

### 2.4 侧栏装配函数与用户须知正文（Python）

```python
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
def render_guide_page(*, root: str) -> str:
    """用户须知（B-95）：把"怎么用"从各屏的小字里收出来，单独一页挂在侧栏上。

    为什么单独一页：解释句挂在操作旁边时要跳着读，而且做完一次就不再看第二遍；
    收成一页之后侧栏里永远找得到，各页也就能把复述性的句子删干净（用户原话
    "你可以将一些操作内容写到一个文档里，这个文档可以加到侧边栏"）。

    **这一页只写操作与判读，不写承诺**：进不进档案、算不算成绩是产品口径，
    口径一改，这段文字就会第一个变成假话。所以"没有排名"照写（它是页面行为），
    但"结果进不进成绩"一个字都不提。
    """
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>用户须知</title>
<style>{ui.STYLE}{_PAGES_CSS}</style></head>
<body><div class="shell">
{nav_html(root, "guide")}
<main>
<h1>用户须知</h1>

<h2>这条链接</h2>
<div class="card">
<p>它就是你的编号：不用注册，不用登录，打开就能做题，关掉下次还能回来。</p>
<p>谁拿到这条链接，谁就是"你"。别转发给同学——你们的记录会混在一起。</p>
</div>

<h2>做一道题的顺序</h2>
<div class="card">
<p><b>1　看题面</b>　在"做题"页。要查的数都在"有哪些工具"里，调用由服务器记账，
你不用自己保存过程。</p>
<p><b>2　交卷</b>　点"交卷"就判。同一份答卷只判一次，再点看到的还是同一份报告。</p>
<p><b>3　看报告</b>　自上而下：逐项看（哪条过、哪条没过、期望与实际差多少）、
这次暴露的薄弱点（有的话，"这几项不算能力问题"会单列一段）、你实际发出去的过程、
接下来练什么；最后是"讲一遍"那一栏（第 4 步就在那里填）。</p>
<p><b>4　讲一遍</b>　报告页底下那一栏，用自己的话说清你是怎么做的。这一步不计分，
但"满分却没讲"会一直标在复习页上。</p>
</div>

<h2>另外三页</h2>
<div class="card">
<p><b>掌握度</b>　每项技能现在大概什么水平。空着表示还没做过，不是 0 分。</p>
<p><b>复习</b>　今天该复习什么、后面几天有什么。做完一项点"做完了"，它就从队列里划掉；
但这一下不算"复习成功"——下次排期来自你交的那份卷，不是这个按钮。</p>
<p><b>我的报告</b>　最近一次交卷的报告入口。</p>
</div>

<h2>这里没有的东西</h2>
<div class="card">
<p>没有排名：别人做到什么程度，这些页面都不显示。</p>
<p>没有"写得好不好"：判的是与判据一致不一致（条数算对没、金额算对没），不是文笔。</p>
</div>
</main></div></body></html>
"""
```

### 2.5 外层布局与窄屏规则（CSS，来自同一份样式表）

```css
.shell { display: grid; grid-template-columns: 208px minmax(0, 1fr);
         gap: clamp(20px, 3vw, 40px); max-width: 1280px; margin: 0 auto;
         align-items: start; }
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
@media (max-width: 1000px) {
  .shell { grid-template-columns: 1fr; gap: 8px; }
  .side { position: static; }
  .brand { margin: 0 0 8px; padding: 0 2px; }
  .nav { flex-direction: row; flex-wrap: wrap; gap: 4px; }
  .nav a, .nav span[aria-current] { padding: 8px 14px; }
}
```

## 3 中性命题（请逐条判断）

**T1** §2.1 里，两条分支（"没有证据"与"有证据"）生成的 HTML，**标签开闭是否都平衡**？
如果某一条不平衡，会导致外层容器被提前关闭——请指出具体位置与后果。

**T2** §2.2 里，如果浏览器**禁用或抛异常**了 `localStorage`（隐私模式），
"收起侧栏"与"换配色"这两个功能会**互相连累**吗？各自是否仍可用？

**T3** §2.3 里，当 `<html data-theme="pink">` 时，**有没有变量落进"没人定义"的空档**？
（即：某条规则用到的变量，只在默认块里定义、粉白块却没写——它是否仍然有值、值是否合理？）

**T4** §2.4 的用户须知正文里，**有没有一句话是页面行为兑现不了的**？
（例如承诺了某个动作、某种记录、某种不发生的后果，但没有任何代码支持。）

**T5** §2.4 的侧栏装配：五个导航项 + 两个按钮。在窄屏下（CSS 里 <1000px 时侧栏落成顶部横排），
这些元素**是否可能挤到换行、或按钮被挤到不可点的位置**？请只根据 §2.5 的规则判断。

**T6** §2.4 里两个按钮都写了 `aria-controls` / `aria-pressed`。
按可访问性的常规做法，**这两个属性的用法是否正确**？有没有该加而没加的？

### 额外一问（不加分，只是我想知道）

如果只能挑一处最可能出错的地方，你会挑哪里？为什么？

## 4 你看不到什么（请据此降低置信度）

- 你看不到浏览器里的实际行为：脚本是否真的执行、配色是否真的切换、收起是否真的隐藏；
- 你看不到测试：这些结构有没有被判据锁住，你无法确认；
- 你看不到渲染后的截图：视觉上是否好看、是否拥挤，你判断不了。

因此：**凡涉及"实际看起来怎样"的结论，请明确标为无法判断，不要给一个听着合理的猜测。**
