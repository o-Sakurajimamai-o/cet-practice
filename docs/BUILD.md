# 源码与构建

## Windows 源码运行

1. 首次配置请安装 Python 3.12 和 Node.js 22，运行 `scripts\install.bat`。已有可用虚拟环境和前端构建产物时可跳过。
2. 如果已有 `data\cet6.db`，保留它和整个 `data` 目录。新环境请从发布包提取干净的 `seed\cet6.db` 和 `seed\import-report.json`。首次启动会在缺少个人数据库时复制种子，后续源码启动不会自动合并种子更新。
3. 双击根目录的 `Start.bat` 直接打开 Electron 桌面客户端（或双击 `Start-Web.bat` 使用系统浏览器打开 http://127.0.0.1:8765/ ）。再次双击会唤起已运行的实例。关闭桌面窗口会自动保存并停止后端；网页模式下可双击 `Stop.bat` 停止服务。
4. 如需创建 Windows 桌面快捷方式，可运行 `powershell -ExecutionPolicy Bypass -File scripts\create_desktop_shortcut.ps1`。

开发前端时，确认后端在 8765 端口运行，在项目根目录另开 PowerShell 执行 `npm.cmd --prefix frontend run dev`，用 Vite 输出的地址预览修改（默认 http://127.0.0.1:5180/ ）。开发页和普通页面共用同一份练习数据。

普通启动读取 `frontend\dist`。修改前端后，运行 `npm.cmd --prefix frontend run build` 并刷新普通页面。修改后端后，停止并重新启动服务。

## 构建发布包

需要 Python 3.12.10、Node.js 22。macOS 需要在对应芯片架构的 Mac 上构建。仓库不包含数据库、听力或原 PDF。按上面的说明准备种子，附听力版还需从发布包准备 `resources`。请勿使用包含个人记录的数据库作为发布种子。

```sh
python -m pip install -r packaging/requirements-build.txt # Mac 使用 requirements-macos.txt
npm --prefix desktop ci # 仅 Windows 桌面版需要
cd frontend
npm ci
npm run build
cd ..
python packaging/audit_release_seed.py seed/cet6.db
python tests/test_backend_regressions.py
```

Windows 构建及压缩：先在 `desktop` 目录执行 `npm ci --no-audit --no-fund` 准备 Electron 桌面运行时，再运行 `python packaging/build_windows.py --edition NoAudio` 和 `python packaging/package_windows.py --edition NoAudio`（附听力版将 `NoAudio` 换成 `WithAudio` 并准备全部 76 份音频）。生成的便携压缩包内已自带免 Python 后端与免 Node Electron 桌面客户端，用户解压后双击 `Start.bat` 或 `desktop\CET-Practice-App.exe` 即可直接打开应用。

Mac 构建：`python packaging/build_macos.py --arch arm64 --edition NoAudio`；Intel 主机将 `arm64` 改成 `x86_64`，附听力版改为 `WithAudio`。分别使用对应系统运行 `python tests/test_release.py --platform Windows-x64 --edition NoAudio`，或把平台改为 `macOS-arm64` / `macOS-x86_64`。测试还需 Playwright 和旧版公开数据库夹具。

构建工作流使用经校验的清洁种子和公开听力，并在六种系统和音频组合上验证。Mac 使用 ad-hoc 签名，未经过 Apple 公证；使用方式见 [Mac 使用说明](MACOS.md)。
