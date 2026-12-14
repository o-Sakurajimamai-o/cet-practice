<h1 align="center">📚 英语研习室</h1>

<p align="center">
  专注于英语学习的本地化历年真题练习平台
</p>

<p align="center">
  <img src="https://img.shields.io/github/stars/o-Sakurajimamai-o/cet-practice?style=flat-square&color=EAB308" alt="Stars">
  <img src="https://img.shields.io/github/downloads/o-Sakurajimamai-o/cet-practice/total?style=flat-square&color=8B5CF6" alt="Downloads">
  <img src="https://img.shields.io/github/v/release/o-Sakurajimamai-o/cet-practice?style=flat-square&color=6366F1" alt="Release">
  <img src="https://img.shields.io/badge/Platform-Windows%20%7C%20macOS-64748B?style=flat-square" alt="Platform">
</p>

<p align="center">
  <a href="https://github.com/o-Sakurajimamai-o/cet-practice/releases/latest">
    <img src="https://img.shields.io/badge/立即下载-Download-6366F1?style=for-the-badge&logo=github" alt="Download">
  </a>
</p>

Windows / macOS 本地英语练习工具，支持四六级与考研英语，数据仅存于本地，开箱即用。

<div align="center">

| 大学英语四级 | 大学英语六级 | 考研英语 |
| :---: | :---: | :---: |
| **46 套** | **76 套** | **46 套** |
| 2020—2026.06 | 截至 2026.06 | 英一 / 英二 / 早年统考 |

</div>

在这里祝福大家都可以取得理想的成绩，之后还会持续更新和优化，如果对你有帮助，欢迎点个 star⭐~<br>
感谢 [Linux Do 社区](https://linux.do/)。

---

## ✨ 功能亮点

- **168 套历年真题**：覆盖四级 46 套、六级 76 套与考研英语 46 套，按年份、题型清晰归档。
- **听力逐句精听**：支持按每段发言独立播放与单段循环、`-5s / +5s` 步进微调、A-B 区间复读、倍速播放、听写挖空及中英原文对照。
- **阅读深度解析 & 悬浮离线词典**：左右分栏专注作答，交卷后支持中英对照切换、逐题定位解析、双击划词查义与全局悬浮离线词典（零网络依赖）。
- **复习空间 & 数据安全**：自动归集错题并支持专项重做，内置收藏、笔记、高频划词统计，支持深浅色主题与一键备份恢复。

## 🖥️ 界面预览

<p align="center">
  <img src="./docs/assets/demo.gif" width="92%" alt="英语研习室交互演示（含深色模式）"/>
</p>

<p align="center">
  <sub>试卷库切换 · 听力逐句精听 · 悬浮离线查词 · 复习空间 · 护眼深色模式</sub>
</p>

---

## 📦 下载使用

从 v1.6.0 起，应用启动后会检查 GitHub 正式版，发现新版时在右下角提醒。选择「自动更新」下载匹配的发布包，校验通过后保存练习并选择「重启并安装」。源码运行时只提供发布页链接。可以在「应用设置」中关闭自动检查，断网时仍可正常练习。

在 [Releases](https://github.com/o-Sakurajimamai-o/cet-practice/releases/latest) 选择系统及版本，无需安装 Python 或 Node.js：

- Windows 选择 `Windows-x64`；Mac M 系列选择 `macOS-arm64`，Intel 选择 `macOS-x86_64`（macOS 14 及以上）。
- `WithAudio` 附带四六级听力音频；`NoAudio` 不含音频，保留听力题目、原文和解析。
- Windows 完整解压后双击 `英语研习室.exe` 打开桌面版。使用浏览器时双击 `Start-Web.bat`，用 `Stop.bat` 退出。Mac 解压后将应用拖到「应用程序」，首次打开及退出方式见 [Mac 使用说明](docs/MACOS.md)。

包含四级 46 套、六级 76 套及考研英语 46 套，支持记录进度、错题、收藏、笔记、划词统计、听力逐句精听、离线查词和阅读中英切换。考研整卷 PDF 从练习页链接下载。四六级原 PDF 可选下载 [v1.1.0 的 Optional-PDF 补充包](https://github.com/o-Sakurajimamai-o/cet-practice/releases/tag/v1.1.0)。

Windows 旧版请解压到新目录，再通过「备份与恢复」迁移记录。Mac 数据保存在 `~/Library/Application Support/CET-Practice/data`，替换应用前建议先备份。分享时请发送原始发布压缩包。<br>
源码运行与打包见 [构建说明](docs/BUILD.md)，第三方许可见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## ⭐ Star History

[![Star History Chart](https://api.star-history.com/svg?repos=o-Sakurajimamai-o/cet-practice&type=Date)](https://www.star-history.com/#o-Sakurajimamai-o/cet-practice&Date)
