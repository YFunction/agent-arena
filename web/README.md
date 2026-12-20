# Agent Arena Web

React 工作台。默认展示离线样例；打开带 Token 的链接后自动读取真实数据，不需要手动粘贴。

## 一条命令看成品

在仓库根目录：

```powershell
python scripts/preview.py
```

脚本会同时起 Python 服务和 React 工作台，并打印一条「工作台」地址：

```
http://127.0.0.1:8080/s/<token>/app
```

打开它即可。工作台与后端同源：页面把 `/s/<token>/...` 直接发给 Python 服务，不经过 Vite，也不需要另开端口。

## 构建

`web/dist` 是后端托管的静态产物，不提交到仓库。首次使用或改过前端后：

```powershell
cd web
npm ci
npm run build
```

后端会自动发现 `web/dist`：`/` 与 `/app/` 都指向它。没有构建产物时，访问 `/` 会显示构建说明，做题页与 JSON 接口不受影响。

## 连接方式

| 入口 | 行为 |
|---|---|
| `/s/<token>/app` | 从路径读 Token，自动连接；URL 会保持为这条可收藏的地址 |
| `/?token=<token>` 或 `/?token=...` | 从查询参数读 Token（Vite 开发服务器与 Android 本地资源用这种） |
| 直接打开 `/` | 优先恢复最近一次连接（`localStorage`），没有则显示离线样例 |

顶部「已连接 / 预览」按钮可以更换服务地址与会话 Token。连接失败会明确显示错误和重试入口，不会把离线样例冒充成真实数据。

从「练习」里领取下一题、复习或迁移任务时，工作台会切换到刚领取的那条会话，并在顶部提示「新练习已准备好」；做完题回到工作台会自动刷新一次，报告随即可见。

## 开发模式

两个 PowerShell 窗口：

```powershell
python scripts/preview.py --fresh --no-open
```

```powershell
cd web
npm run dev
```

打开 Vite 地址并在查询参数里带 Token（例如 `http://localhost:5173/?token=<token>`），服务地址保持 `/api`。Vite 把 `/api` 转发到 `http://127.0.0.1:8080`；如果预览脚本自动换了端口，改 `vite.config.ts` 的代理目标并重启 Vite。

前端编译检查：

```powershell
cd web
npm run build
```

## 手机 / Android

后端已允许跨源读取（CORS + OPTIONS 预检），因此 Android WebView 里的前端可以直接访问电脑上的服务：

1. 电脑上运行 `python scripts/preview.py --host 0.0.0.0`，记下打印的「局域网」地址；
2. 手机和电脑连同一个 Wi-Fi；
3. 在 App 顶部「预览」里把服务地址填成 `http://<电脑局域网 IP>:8080`，Token 填老师发给你的那串；
4. 首次可能需要在 Windows 防火墙放行 Python。

模拟器可用 `http://10.0.2.2:8080`。真机不要填 `127.0.0.1`，那指向手机自己。

### 通过 Tailscale 从手机访问

不用做路由器端口映射，Tailscale 本身就是一条私有网络：

1. 电脑和手机登录同一个 tailnet；
2. 电脑上取 Tailscale 地址：`tailscale ip -4`（如 `100.101.161.12`）；
3. 用这个地址启动：`python scripts/preview.py --host 100.101.161.12`；
4. 手机浏览器直接打开脚本打印的 `http://100.101.161.12:8080/s/<token>/app`。

Tailscale 默认的入站规则已允许该地址上的端口；服务只绑在 Tailscale 接口上，不会同时暴露到 Wi-Fi 或公网。若页面打不开，先确认手机 Tailscale 在线、电脑 `tailscale debug prefs` 里 `ShieldsUp` 为 `false`。

## 接口边界

工作台只调用已有后端接口：`/s/{token}/dashboard`、`/practice`、`/evidence`、`/hints`、`/transfer`，以及 `/submissions/{id}`。分数、四态与复习排期都由服务端计算，前端不重算。管理员质量接口不在学习者界面显示。
