# Android APK

在 `android/` 目录运行 `./gradlew.bat --offline :app:assembleDebug`。构建会先编译 `web/`，再把页面和插画放进 APK。安装文件位于 `app/build/outputs/apk/debug/app-debug.apk`。

安装后默认打开 React 界面。未连接时展示离线样例；点顶部「离线样例 / 真实会话」可以填服务地址和会话 Token。真机填电脑的局域网地址（如 `http://192.168.1.20:8080`），模拟器填 `http://10.0.2.2:8080`；电脑端用 `python scripts/preview.py --host 0.0.0.0` 启动并放行防火墙。WebView 已放开明文 HTTP 与混合内容，后端也已返回 CORS 预检所需的头。旧 Compose 界面保留在 `MainActivity.kt`，但不再是启动页。

