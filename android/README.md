# Android APK

在 `android/` 目录运行 `./gradlew.bat --offline :app:assembleDebug`。构建会先编译 `web/`，再把页面和插画放进 APK。安装文件位于 `app/build/outputs/apk/debug/app-debug.apk`。

安装后默认打开可离线体验的 React 界面。当前 APK 用于查看界面和离线样例；真实会话的 `/api` 服务尚未打包进手机。旧 Compose 界面保留在 `MainActivity.kt`，但不再是启动页。
