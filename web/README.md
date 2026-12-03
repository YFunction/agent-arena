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

原始仓库目前提供 `/s/{token}` 会话页与 `/s/{token}/report` 报告页，尚未提供本样本期待的 JSON `dashboard`、提示领取及管理员质量接口。Web 默认展示离线样例；顶部模式入口和管理员查询是后续接线的占位，尝试连接失败时会明确提示并保留样例数据。

开发模式下默认的 `/api` 由 Vite 转发至 `http://127.0.0.1:8000`。未来接线需先按现有后端定义对应的数据接口；生产部署还需配置同源反向代理或后端 CORS。
