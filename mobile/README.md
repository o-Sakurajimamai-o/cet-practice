# 英语研习室移动端 · 构建与验证

安装发布版请看 [手机和平板安装指南](../docs/INSTALL.md)。以下为开发者本地测试步骤。

## Android 手机和平板

安装 CET-Practice-Android-local.apk。当前构建面向 Android 8 及以上，请使用近期版本的 Android System WebView。此为本地测试签名，后续覆盖安装需要使用相同的签名密钥。没有进行商店发布。

## iPhone 与 iPad

解压 CET-Practice-iOS-Xcode.zip，保留 site 目录与 CETPractice.xcodeproj 同级。使用 Mac 上的 Xcode 打开工程，选择 CETPractice 和 iPhone 或 iPad 模拟器，按 Run。最低部署版本为 iOS 16.4。连接真机时在 Signing & Capabilities 选择自己的 Team，如有标识符冲突请更换 Bundle Identifier。此 ZIP 是工程源码。发布工作流另行生成未签名 IPA，并验证模拟器启动和练习记录写入。

## 设备内数据

- 包内含四级、六级、考研试题和离线词典。练习和判分在设备内完成，不需要启动电脑。学习记录与电脑端分开。
- 听力需要在联网时主动下载。下载源依赖项目 GitHub 上 v1.1.0 的历史资源，若网络不支持返回指定范围，下载会失败。中断后回到下载页继续。请在下载时保持应用在前台。
- 设置中可导出移动版 JSON 留档。本版没有移动端记录导入、桌面同步、原始 PDF 或 AI 功能。清除应用数据或卸载会移除记录和听力。
- 移动端以桌面版的干净题库构建，不复制个人数据库或密钥。

## 从原项目重建

在仓库根目录准备 seed/cet6.db、seed/import-report.json、Python 3.12 后端依赖及 frontend 的 npm 依赖。Android 需要 JDK 17、Android API 36 和 Build Tools 36.0.0。优先使用 JAVA_HOME、ANDROID_HOME，也能读取本次开发工具所在的 build/mobile-tools。密钥保存在当前用户 .android/cet-practice-local.p12，仅供本地测试。

```powershell
.\backend\venv\Scripts\python.exe -B mobile/build.py android ios
.\backend\venv\Scripts\python.exe -B mobile/check_grades.py
```

两个目标可以单独指定，产物在 dist/mobile。iOS 工程需要用上述命令生成带资源的 ZIP。桌面版前端仍用 npm.cmd --prefix frontend run build 单独构建。

发布工作流在 Linux 以 android unsigned 参数生成对齐后的 APK，仅在签名步骤使用 GitHub Actions 加密配置 CET_ANDROID_P12 和 CET_ANDROID_PASSWORD。正式证书与本地测试证书不同，发布后不要重新生成。iOS 使用 macOS arm64 构建机，运行 mobile/ios_release.py 并传入应用版本号，打包设备版和测试模拟器版。两个平台都执行 mobile/check_grades.py 和 mobile/check_package.py。工作流将校验通过的附件上传至草稿，最后需核对提交、文件和摘要再公开。
