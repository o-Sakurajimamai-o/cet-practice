# 源码与构建

## Windows 源码运行

1. 首次配置请安装 Python 3.12 和 Node.js 22，运行 `scripts\install.bat`。已有可用虚拟环境和前端构建产物时可跳过。
2. 如果已有 `data\cet6.db`，保留它和整个 `data` 目录。新环境请从发布包提取干净的 `seed\cet6.db` 和 `seed\import-report.json`。首次启动会在缺少个人数据库时复制种子，后续源码启动不会自动合并种子更新。
3. 运行 `Start-App.bat` 可构建并打开 Rust / WebView2 桌面窗口，需要 Rust MSVC 和 Visual Studio C++ 构建工具。`Start.bat` 优先使用已构建的窗口程序，也支持原有 Electron 环境（或双击 `Start-Web.bat` 使用系统浏览器打开 http://127.0.0.1:8765/ ）。再次双击会唤起已运行的实例。关闭桌面窗口会自动保存并停止后端；网页模式下可双击 `Stop.bat` 停止服务。
4. 如需创建 Windows 桌面快捷方式，可运行 `powershell -ExecutionPolicy Bypass -File scripts\create_desktop_shortcut.ps1`。

开发前端时，确认后端在 8765 端口运行，在项目根目录另开 PowerShell 执行 `npm.cmd --prefix frontend run dev`，用 Vite 输出的地址预览修改（默认 http://127.0.0.1:5180/ ）。开发页和普通页面共用同一份练习数据。

普通启动读取 `frontend\dist`。修改前端后，运行 `npm.cmd --prefix frontend run build` 并刷新普通页面。修改后端后，停止并重新启动服务。

## 构建发布包

需要 Python 3.12.10、Node.js 22。macOS 需要在对应芯片架构的 Mac 上构建。仓库不包含数据库、听力或原 PDF。按上面的说明准备种子，附听力版还需从发布包准备 `resources`。请勿使用包含个人记录的数据库作为发布种子。

```sh
python -m pip install -r packaging/requirements-build.txt # Mac 使用 requirements-macos.txt
cd frontend
npm ci
npm run build
cd ..
python packaging/audit_release_seed.py seed/cet6.db
python tests/test_backend_regressions.py
```

### Windows 与 Mac

Windows 默认使用 Rust、Tao、Wry 与系统 WebView2。安装 Rust MSVC 工具链、Visual Studio C++ 构建工具和 Windows SDK 后执行下列命令。使用旧版 Electron 外壳时才需要安装 `desktop` 依赖，并在构建命令后加 `--electron`。

```sh
python packaging/build_windows.py --edition NoAudio
python packaging/package_windows.py --edition NoAudio
```

在对应架构的 Mac 上运行 `python packaging/build_macos.py --arch arm64 --edition NoAudio`。Intel Mac 使用 `--arch x86_64`。Mac 包使用 ad-hoc 签名，未经 Apple 公证，见 [Mac 使用说明](MACOS.md)。

两端的完整版均需先准备 76 份听力，命令中的 `NoAudio` 全部换成 `WithAudio`。用户从发布页下载成品后无需安装开发环境。

### 测试与发布

- 桌面端使用 `python tests/test_release.py --platform Windows-x64 --edition NoAudio` 在目标系统上验证真实压缩包。Mac 平台参数为 `macOS-arm64` 或 `macOS-x86_64`。测试需要 Playwright 和旧版公开题库夹具。请在独立构建目录准备测试数据。
- 移动端见 [构建与验证](../mobile/README.md)。iOS 真机包与模拟器包分开构建。设备包为未签名 arm64 IPA，最低 iOS 16.4。针对 [WebKit 模拟器兼容问题](https://bugs.webkit.org/show_bug.cgi?id=293831)，模拟器测试目标单独设为 18.4。模拟器验证不能代替自行签名后的真机测试。
- 发布工作流只在手动触发时运行。开启 `publish` 会把通过验证的附件上传到匹配版本的草稿，仍需核对目标提交、包名和 `SHA256SUMS.txt` 后再公开。`reuse_runs` 可填同仓库先前发布构建的运行编号，多个编号以空格隔开。工作流只复用满足来源、文件变更范围、成功状态和有效期检查的产物。
- 按需下载使用 v1.1.0 Windows 资源包中已校验的字节范围，构建使用 v1.5.0 公开题库。请保留这两个历史附件，替换或移除前应先迁移所有依赖它们的版本。
