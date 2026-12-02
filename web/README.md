# Agent Arena Web 界面初稿

本目录收录独立的 React/Vite 视觉样本。概览、报告、练习、队列及详情页默认展示 `src/data/mockAssets.ts` 的**离线样例**；这些数字、判据和练习内容不代表当前用户的真实状态。

## 本地预览

在仓库根目录运行：

```powershell
cd web
npm ci
npm run dev
```

打开 Vite 输出的本地地址。交付前运行 `npm run build`。Node.js 与 npm 需要预先安装；`node_modules/` 和 `dist/` 不提交。

## 与后端的当前边界

顶部模式入口保留为接线占位。当前 Python `GET /s/{token}/dashboard` 返回 `learner`、`latest_submission`、`skill_states`、`review`、`recent_sessions`，**不返回**此样本所需的 `report`、`training`、`feynman`、`reminder` 数据包。输入会话令牌时，前端会明确提示数据结构不兼容，继续标记为离线样例；不会把样例冒充在线数据。

未来接线应按 [`docs/learner-backend-plan.md`](../docs/learner-backend-plan.md) 的真实接口逐页适配。开发模式下默认的 `/api` 由 Vite 转发至 `http://127.0.0.1:8000`，因此需先启动 Python 服务；生产部署需自行配置同源反向代理或后端 CORS。管理员质量页的查询需要管理口令。
