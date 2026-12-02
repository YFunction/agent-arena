# Agent Arena Android UI 初稿 v2

> 2026-12-02。以 Agent Arena 的「真实任务 → 确定性评测 → 证据复盘 → 下一次练习」为主线。
> 这是可编译、可导航的 Android 界面初稿。当前仍用离线样例；需要会话凭证的动作只展示入口和状态，尚未接入 HTTP。

## 页面与路径

底部三处主入口：**概览 / 报告 / 练习**。概览先给最近一次表现，再给下一档和今日复习；报告保留完整评分、技能缺口与断言；练习页把证据、提示、下一档与陌生变体排成一条可以理解的路径。

二级页面：证据地图、三级提示、陌生变体、训练单、费曼复述、今日复习。任务质量属于**作者视角**，单独从练习页页尾进入，不与学习者成绩混为一张看板。现有的报告、训练单、复述和复习内容保留原有数据口径；新增页面在 `DraftScreens.kt`。

## 视觉规则

- 浅灰底 `#F5F5F7`，白色卡片，主文字 `#1D1D1F`，蓝色只用于当前操作与导航。红、绿、琥珀只表达判据结果，不用作大面积装饰。
- 卡片、按钮、导航高亮采用 `ContinuousCornerShape`。曲线与直边相接处曲率回到零；短边限制半径，窄屏不会自交。胶囊标签使用按高度取半的百分比圆角。
- 卡片半径 26dp，页面边距 22dp。内层面板与外轮廓保持足够留白；当内层与外层组成同心容器时，半径按 `内半径 ≈ 外半径 − 间距` 调整。按钮属于独立触控对象，半径按自身尺寸选取。
- 字阶为 42/31/17/15/13/11sp。大数字与标题采用略紧的字距；正文用 23sp 行高，说明文字用 20sp。英文眉题只承载小节身份，不能代替中文标题。
- 可点击的主按钮高度至少 48dp；底部导航给系统手势区域留白。优先使用描边、留白和低对比度光晕营造层次，避免重阴影。
- 卡片转角、渐变光晕和嵌套控件在实体设备上需做光学检查：角落是否发胖、白卡是否贴边、文字与图标是否看起来在同一基线。

## 新功能与接口对应

| UI | 服务端接口 | 初稿状态 |
|---|---|---|
| 概览 | `GET /s/{token}/dashboard` | 暂用本地报告、训练单、提醒样例；明显标注「离线样例」 |
| 下一档领取、今日复习领取 | `GET /s/{token}/practice`、`POST /s/{token}/practice/start` | 显示训练单与复习清单；不伪造领取成功 |
| 证据地图 | `GET /s/{token}/evidence` | 用本地报告展示判据与观察；因本地样例缺完整 trace，调用轨迹显示不可用 |
| 分层提示 | `GET /s/{token}/hints`、`POST /s/{token}/hints/reveal` | 展示三级卡片；正文不打包，离线状态不提供假领取按钮 |
| 陌生变体 | `GET /s/{token}/transfer`、`POST /s/{token}/transfer/start`、`GET /s/{token}/transfer/result` | 展示验证流程；没有候选时不编造题名或结果 |
| 作者质量 | `GET /admin/tasks/quality?task_id=...` | 管理端预览；没有授权数据时指标显示「—」 |

接线时只接受服务端的状态、分数、今日顺序和候选题；UI 不重算判据、不自行排序复习、不把提示正文预装进 APK。`/s/{token}` 的 token 作为学习者凭证，作者质量接口另用 `X-Admin-Token`。错误显示沿用 `{error:{code,message}}`，其中 404 统一作为不可访问，不透出他人会话是否存在。

## 当前验证与展示图

- Windows PowerShell：`cd android; .\gradlew.bat :app:assembleDebug --offline --console=plain`，`BUILD SUCCESSFUL`。
- 产物：`android/app/build/outputs/apk/debug/app-debug.apk`。
- Android 35 Pixel 6 模拟器：APK 安装成功，概览、练习路径、证据、提示、迁移验证、作者质量和报告页均已打开并截图检查。领取流程须等 HTTP 接线后才验收。
- 截图：`docs/images/ui-v2-home.png`、`ui-v2-report.png`、`ui-v2-journey.png`、`ui-v2-evidence.png`、`ui-v2-hints.png`、`ui-v2-transfer.png`、`ui-v2-quality.png`。
