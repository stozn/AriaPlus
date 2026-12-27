# 第三方组件

AriaPlus 自有代码采用 [GPL-3.0-only](LICENSE)。第三方软件保留各自的版权和许可证。

| 组件 | 用途 | 上游项目、源码与许可 |
| --- | --- | --- |
| aria2 1.37.0 | 在独立进程中运行的下载内核 | [官方发布与源码](https://github.com/aria2/aria2/releases/tag/release-1.37.0) · [构建说明](https://github.com/aria2/aria2/tree/release-1.37.0) · [COPYING](https://github.com/aria2/aria2/blob/release-1.37.0/COPYING) |
| PySide6 Essentials 和 Shiboken 6.10.3 | Qt 的 Python 绑定 | [PySide 源码](https://code.qt.io/cgit/pyside/pyside-setup.git/tag/?h=v6.10.3) · [发行包信息](https://pypi.org/project/PySide6-Essentials/6.10.3/) |
| Qt 6.10.3 | 桌面界面及插件 | [Qt 源码归档](https://download.qt.io/archive/qt/6.10/6.10.3/) · [许可证说明](https://doc.qt.io/qt-6/licensing.html) |
| CPython 3.13 | Python 运行时 | [源码](https://github.com/python/cpython/tree/3.13) · [PSF 许可证](https://docs.python.org/3.13/license.html) |
| PyInstaller 6.22.2 | Windows 打包工具和引导程序 | [源码与许可](https://github.com/pyinstaller/pyinstaller/tree/v6.22.2) |

Windows 便携包使用未修改的上游 aria2c.exe，通过本地 JSON-RPC 通信。随包的 licenses/aria2 目录包含上游发布包中的许可文件与作者信息。Qt 动态库与应用程序分开存放。

构建所需的 Python 依赖见 [requirements-dev.txt](requirements-dev.txt)。下载器内核的上游 URL 和 SHA-256 见 [scripts/fetch_engine.py](scripts/fetch_engine.py)。浏览器扩展无需额外的 JavaScript 依赖。
