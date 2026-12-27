# AriaPlus

[![Windows CI & Release](https://github.com/stozn/AriaPlus/actions/workflows/ci.yml/badge.svg)](https://github.com/stozn/AriaPlus/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/stozn/AriaPlus)](https://github.com/stozn/AriaPlus/releases/latest)
[![License](https://img.shields.io/badge/license-GPL--3.0--only-blue)](LICENSE)

Windows 多线程下载器，支持换链续传、批量下载、浏览器接管和资源列表。界面使用 Python 与 PySide6，实际传输由独立的 aria2c 1.37.0 进程处理。

**[下载最新版本](https://github.com/stozn/AriaPlus/releases/latest)** · [查看全部版本](https://github.com/stozn/AriaPlus/releases) · [反馈问题](https://github.com/stozn/AriaPlus/issues)

![AriaPlus 任务管理界面，使用示例数据](docs/preview.png)

## 在 Windows 上启动

发布页的 win64.zip 包含桌面程序及配套扩展。只需要扩展时可以单独下载 extension.zip。Windows 用户可用 PowerShell 的 Get-FileHash 命令计算 SHA-256，再与同一版本的 SHA256SUMS.txt 比对。

- **使用便携包**　将 ZIP 解压到可写目录，保持 EXE 与同目录的 _runtime-1.1 文件夹在一起，双击 AriaPlus.exe。
- **从 1.0 升级**　先在托盘中退出旧版，再备份 data 文件夹。将新版放入原目录时，可把新版可执行文件改名为 AriaPlus-1.1.exe 来保留旧版。两个版本不能同时使用同一份数据。
- **使用独立数据**　将便携包解压到一个新目录即可。默认优先读写程序旁的 data 文件夹，目录不可写时改用 %LOCALAPPDATA%\AriaPlus。
- **退出**　默认点击窗口的关闭按钮会缩至托盘，右键托盘图标选择“退出”即可停止内核并保存进度。

## 常用操作

| 操作 | 说明 |
| --- | --- |
| Ctrl+N 或拖入链接 | 新建任务，每行一个链接。勾选合并镜像时，请确保所有地址指向完全相同的文件 |
| Ctrl+F | 搜索文件名或来源地址 |
| Ctrl+U | 换链续传。可批量选择，按当前表格顺序每行一个链接 |
| Ctrl+, | 打开设置，调整连接数、代理、限速和浏览器配对 |
| 双击任务 | 已完成时定位文件，失败时换链，暂停时继续，其他状态查看详情 |
| 移除 | 只移除任务记录。删除文件需要在右键菜单中选择并确认 |

每个任务可请求 1–64 个分片，同一服务器连接上限为 1–16。实际连接数还取决于文件体积、最小分片大小和服务端支持。换链只适用于未完成的单文件直链任务。取消勾选保留进度后，会使用带 restart 标记的新文件名，原断点和文件保留。新地址需要与原文件内容一致，且服务端需支持 Range 才能续传。

## 浏览器扩展

1. 打开浏览器的扩展管理页，开启开发者模式，加载已解压的 extension 目录。已加载该目录时点击扩展的重新加载按钮。
2. 在桌面端左下角打开“设置”，选择“浏览器扩展”，复制连接配置。
3. 在扩展弹窗里打开“设置”，粘贴配置并保存。更换通信端口后先重启桌面端再复制配置。
4. 在“嗅探资源”里选择需要的文件，或右键发送链接。M3U8 只下载播放列表文件，不合并视频分片。

扩展只向本机发送任务。自动接管需要桌面端返回已创建任务的编号。任务创建后仍可能发生链接过期、远端拒绝或磁盘空间不足等下载错误。

Cookie 转交默认关闭，确实需要登录的下载可在扩展中手动开启。任务元数据不保存 Cookie，应用在保存内核会话时会过滤 Cookie 请求头。重启后部分下载需要重新提供授权。链接本身仍可能包含临时参数，配对令牌也保存在本地配置中。请勿分享 data 目录和签名私钥。程序异常退出时可能留下尚未清理的临时会话文件。

## 开发与验证

在 Windows x64 上使用 Python 3.13 和 PowerShell。开发依赖安装到项目虚拟环境。Node.js 24 用于运行扩展测试。

~~~powershell
git clone https://github.com/stozn/AriaPlus.git
Set-Location AriaPlus
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe scripts\fetch_engine.py
.venv\Scripts\python.exe src\app.py
~~~

本地测试使用临时目录与回环 HTTP 服务，不读取真实下载记录。

~~~powershell
$env:PYTHONPATH = 'src'
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\python.exe src\self_test.py
.venv\Scripts\python.exe src\app.py --smoke-test
node tests\test_extension.js
.venv\Scripts\ruff.exe check src tests scripts build.py
~~~

运行 `python build.py` 会构建独立的 Windows 文件夹，执行离屏启动与退出测试，并生成 dist 下的便携 ZIP。使用项目虚拟环境的 Python 运行构建命令。需要 CRX 时另外运行 `python src/pack_crx.py`，默认使用 local/signing 下的本机密钥，保留已有签名密钥才能保持扩展 ID。分发时仅使用生成的发布包。

## 自动测试和发布

- **推送分支和 Pull Request**　运行 Python 静态检查、扩展交接模拟、Windows 离屏界面测试和本机下载测试。用 PyInstaller 构建可执行文件，验证启动和退出，再上传两个 ZIP 和 SHA-256 清单到 [Actions](https://github.com/stozn/AriaPlus/actions)。构建产物保留 14 天。
- **发布新版本**　同步更新 src/options.py 中的 VERSION 和 extension/manifest.json 中的 version，例如 1.2.0。合并进 main 并通过所有检查后，自动创建 v1.2.0 标签及 GitHub Release。已发布的版本不会被覆盖。
- **手动触发**　也可推送与代码版本一致的 v 开头标签，或在 Actions 页面选择 Run workflow。只有 main 和匹配的版本标签允许发布。PR 没有发布权限。
- **扩展签名**　CI 提供解压版扩展。签名私钥只留在开发者本地，禁止将其加入仓库或构建产物。

## 代码结构

- **docs/**　界面预览图
- **scripts/**　内核获取与校验工具
- **dist/**　本机构建的发布产物，Git 忽略此目录
- **local/**　可选的本机程序、历史版本及签名资料，Git 忽略此目录
- **src/app.py**　窗口控制器、后台任务调度、托盘和生命周期
- **src/dialogs.py、src/widgets.py**　表单、任务列表绘制、图标、速度曲线与样式
- **src/service.py**　串行任务操作、状态合并、元数据和设置持久化
- **src/options.py**　下载参数、文件名及链接校验
- **src/engine.py**　aria2c 进程、JSON-RPC、换链、断点与会话
- **src/bridge.py**　本地浏览器接口与任务确认
- **extension/**　Manifest V3 扩展，资源列表仅保留在浏览器会话中


## 许可证

Copyright © 2026 stozn 和 AriaPlus 贡献者。项目源码采用 [GNU GPL 第 3 版（GPL-3.0-only）](LICENSE)。第三方软件使用各自的许可证，详见 [第三方组件](THIRD_PARTY.md)。
