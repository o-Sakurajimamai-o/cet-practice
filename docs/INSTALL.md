# 英语研习室 · 安装与升级

[选择安装包](#packages) · [Android](#android) · [iPhone 与 iPad](#ios) · [电脑安装](#desktop) · [升级与迁移](#upgrade) · [听力管理](#audio)

<a id="packages"></a>
## 先选设备

打开 [GitHub Releases](https://github.com/o-Sakurajimamai-o/cet-practice/releases/latest)，展开 **Assets**。找文件名结尾即可。一次只需下载一个包。`Source code` 是开发源码。

| 设备 | 文件名包含 | 首次使用 |
| --- | --- | --- |
| Android 8.0+ 手机、平板 | `Android.apk` | 用系统安装器打开 |
| iPhone、iPad 16.4+ | `iOS-unsigned.ipa` | 先准备电脑和个人签名工具 |
| Windows 64 位 | `Windows-x64` | 完整解压到可写目录 |
| Mac M 系列 · macOS 14+ | `macOS-arm64` | 解压，拖到「应用程序」 |
| Mac Intel · macOS 14+ | `macOS-x86_64` | 同上 |

桌面安装包可二选一。**NoAudio** 体积较小，全套题库、听力试题和解析均保留，听力文件随用随下。**WithAudio** 含全部可用听力，适合网络不便的用户。手机和平板统一按需下载音频。

<details>
<summary>如何确认安装包完整？</summary>

在同一版发布附件下载 `SHA256SUMS.txt`。在文件所在目录打开终端，将下方文件名换成实际名称，核对同名行的 64 位摘要。若不一致，请停止安装并重新下载。

- Windows PowerShell 运行 `Get-FileHash .\文件名.apk -Algorithm SHA256`
- macOS 终端运行 `shasum -a 256 文件名.ipa`

请在给 IPA 自签之前核对。签名会改变文件摘要。

</details>

<a id="android"></a>
## Android

1. 在手机或平板下载 `Android.apk`，从浏览器下载列表或「文件」打开。若提示安装来源权限，只给当前使用的浏览器或文件管理器临时授权，装完即可关闭。
2. 打开「英语研习室」，选一份试卷，点击「开始」。若页面空白，先更新 Android System WebView 或 Chrome，再重开应用。
3. 在「下载」选一份听力，下载完后切到飞行模式试播。文字做题、判分和查词无需连接电脑。
4. 更新时用本项目新版 APK 覆盖安装。**不要先卸载**。若提示签名冲突，请先保留原应用并导出记录。开发测试包和 GitHub 正式发布的 APK 签名不同，不能直接相互覆盖。

Android 发布证书 SHA-256 为 `E435E6CE15E1A1F20B7AE62EB723C2168A2FC9E42DB4A20B8A6600D51CBC49B8`。这是证书指纹，每个版本的 APK 文件摘要另见校验文件。

<a id="ios"></a>
## iPhone 与 iPad

两个设备使用同一个 `iOS-unsigned.ipa`。这是未签名的设备包，需要自行签名。**仅将文件存入「文件」App 不会安装应用。** 以下以 AltStore Classic 为例，首次安装和后续刷新签名需要电脑配合，日常做题时可以关掉电脑。

### 第一次使用 AltStore Classic

1. 在电脑上按 [Windows 官方教程](https://faq.altstore.io/altstore-classic/how-to-install-altstore-windows) 或 [macOS 官方教程](https://faq.altstore.io/altstore-classic/how-to-install-altstore-macos) 安装 AltServer。Windows 用户尤其要按官方页面检查 iTunes 和 iCloud 的安装来源。
2. 用数据线连接设备，解锁并确认信任自己的电脑。按教程开启 Wi-Fi 同步，在电脑 AltServer 菜单选择 **Install AltStore**，选中这台 iPhone 或 iPad，按提示完成个人签名。仅在自己信任的工具中操作，项目不会要求你提供 Apple 账号、密码或验证码。
3. 如果系统提示不受信任的开发者，在「设置 → 通用 → VPN 与设备管理」核对并信任自己的开发者身份。系统要求开发者模式时，按 [Apple 官方说明](https://developer.apple.com/documentation/xcode/enabling-developer-mode-on-a-device) 操作，重启后确认。

### 安装和更新英语研习室

1. 保持电脑 AltServer 运行，设备用线连接或与电脑处于可互访的同一局域网。用 Safari 打开本项目发布页，下载 `iOS-unsigned.ipa` 并存到「文件」。
2. 打开 AltStore Classic → **My Apps** → **＋**，从「文件 → 下载项」选择刚才的 IPA，按提示签名安装。回到桌面打开「英语研习室」。
3. 免费个人签名通常需要每 7 天刷新。在到期前用 **My Apps → Refresh All**，详见 [AltStore 刷新说明](https://faq.altstore.io/altstore-classic/your-altstore)。过期打不开时先尝试刷新，避免直接删除应用。
4. 版本更新前导出学习记录，使用同一 Apple 账号、同一签名工具和相同应用标识覆盖安装。更换签名身份或标识可能产生新的应用数据区。找不到 AltServer 时可改用数据线连接，确认电脑端仍在运行。

> **移动端 Beta 的数据边界**
> 学习记录保存在当前设备，手机、平板、电脑各自独立。设置 → 导出学习记录可保存 JSON 留档。当前移动端暂不支持导入恢复、桌面同步和原卷 PDF。导出文件不含音频。卸载应用或清除数据可能永久丢失进度，升级前请保留原应用。

<a id="desktop"></a>
## 电脑安装

- **Windows** 请完整解压，保持 `_internal`、`desktop` 等目录在原位。双击 `英语研习室.exe`。窗口无法打开时检查系统 WebView2，或双击 `Start-Web.bat` 使用浏览器，在完成练习后运行 `Stop.bat`。
- **Mac** 从「关于本机」确认芯片。双击解压后的应用，浏览器会打开本地练习页。首次打开、菜单栏退出和 Apple 公证提示见 [Mac 使用说明](MACOS.md)。

<a id="upgrade"></a>
## 老用户如何升级

**先留一份原件，再检查迁移结果。** 桌面旧版进入「备份与恢复 → 下载备份文件」，退出应用。另存原安装目录及数据文件夹，尤其是 `data/cet6.db`、`resources`、`data/listening` 和自定义原卷目录。JSON 备份不含题库、音频、PDF 或完整设置。曾用自备题包的用户请保留旧版，当前仅提供四级、六级和考研入口。

### 从 v1.6.0 使用自动更新

联网启动旧版，右下角选择「自动更新」，下载校验完成后保存练习，选择「重启并安装」。首次过渡由旧版下载同类型安装包，完整版仍需下载包含音频的 ZIP。请预留解压和回滚空间。新版将优先选择轻量更新包。

程序会优先读取原资源。对更新暂存区中和当前包完全相同的官方听力，会在文件系统支持时尝试用硬链接节省空间。硬链接的两个文件名共享数据，请勿原地编辑。若卷不同、只读或校验不符，会保留原文件，可能占用额外空间。**不要在更新过程中清理隐藏的 `.cet-update-*` 文件夹。**

### 手动升级或从更早版本迁移

1. Windows 解压到新文件夹。Mac 先退出旧版，数据目录在 `$HOME/Library/Application Support/CET-Practice/data`。若旧 Mac 应用带有听力且改用轻量版，先从「显示包内容 → Contents → Resources → resources」复制资源到应用外的固定目录，或直接继续使用完整版。
2. 启动新版。打包版首次启动会尝试发现并合并常见位置的历史记录。若未发现，进入「备份与恢复」选择旧版 `data/cet6.db` 或导出的桌面 JSON，选「合并记录」并导入。请勿随意选择「替换学习记录」。
3. 在「应用设置 → 听力与资源目录」选已有 `resources` 文件夹。旧版按需下载的文件可选 `data/listening`。原卷 PDF 目录可单独设置。被引用的旧目录要保留。
4. 在「复习空间 → 练习历史」核对记录，打开一份未完成的试卷，检查笔记、收藏和错题，再试播一份旧听力。核对无误前请保留备份和旧目录。

<a id="audio"></a>
## 听力下载与清理

- 只练一套时，直接点试卷旁的「下载」。多套练习可在「听力下载」中按年份筛选、勾选后点「下载所选」。想一次备齐可选「下载全部四级」或「下载全部六级」。
- 当前四级共 27 份音频，约 275 MiB。六级共 49 份，约 564 MiB。同一份听力可能供多套试卷使用，部分试卷没有听力。一个设备只需下载缺少的文件。
- 下载会访问本项目 GitHub 历史发布资源，使用当前网络，可能消耗流量。移动端请保持应用在前台。中断时保留进度，稍后再次点下载可续传。遇到限流请稍后再试。网络不支持分段下载时会停止，桌面用户可改用 WithAudio。
- 「重新检测」可识别已有资源。「移除」只清理应用管理的对应下载，所有共用该听力的试卷都会受影响，不删除练习记录或外部目录里的文件。
