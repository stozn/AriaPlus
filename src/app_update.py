"""Update only from this project's stable release and only for the current edition."""

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from engine_update import UpdateError, fetch, version_key
from options import VERSION

LATEST = "https://api.github.com/repos/stozn/AriaPlus/releases/latest"
ASSETS = "https://github.com/stozn/AriaPlus/releases/download"
MAX_PACKAGE = 150 * 1024 * 1024


@dataclass(frozen=True)
class Package:
    version: str
    installed: bool
    size: int
    checksum: str

    @property
    def name(self):
        suffix = "Setup.exe" if self.installed else "Portable.zip"
        return f"AriaPlus-{self.version}-{suffix}"

    @property
    def url(self):
        return f"{ASSETS}/v{self.version}/{self.name}"


def check_latest(installed, current=VERSION):
    try:
        data = json.loads(fetch(LATEST, 1024 * 1024))
    except ValueError as exc:
        raise UpdateError("无法读取 GitHub 版本信息。") from exc
    if not isinstance(data, dict) or data.get("draft") is not False or data.get("prerelease") is not False:
        raise UpdateError("未找到正式发布的 AriaPlus 版本。")
    tag = str(data.get("tag_name", ""))
    if not tag.startswith("v"):
        raise UpdateError("无法识别 AriaPlus 版本。")
    version = tag[1:]
    if version_key(version) <= version_key(current):
        return None
    assets = data.get("assets")
    for asset in assets if isinstance(assets, list) else []:
        if not isinstance(asset, dict) or asset.get("state") != "uploaded":
            continue
        if asset.get("name") != Package(version, installed, 0, "").name:
            continue
        size, digest = asset.get("size"), asset.get("digest")
        if type(size) is not int or not 0 < size <= MAX_PACKAGE:
            raise UpdateError("安装包大小异常。")
        if not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            raise UpdateError("新版尚无可验证的 SHA-256，已停止更新。")
        package = Package(version, installed, size, digest[7:])
        if asset.get("browser_download_url") != package.url:
            raise UpdateError("更新包来源异常。")
        return package
    raise UpdateError(f"AriaPlus {version} 尚未提供对应的更新包。")


def verify(path, package):
    if path.stat().st_size == package.size:
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() == package.checksum:
                return
    raise UpdateError("更新包校验失败，请重新检查更新。")


def prepare(directory, package):
    version_key(package.version)
    root = Path(directory) / "packages"
    root.mkdir(exist_ok=True)
    dest = root / package.name
    if dest.is_file():
        try:
            verify(dest, package)
            return dest
        except UpdateError:
            pass
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        staged = Path(tmp) / package.name
        staged.write_bytes(fetch(package.url, package.size, timeout=600))
        verify(staged, package)
        os.replace(staged, dest)
    return dest


def clean_old_installers(directory):
    """Drop only the installer's own completed version, after Setup has exited."""
    root = directory / "packages"
    for path in root.glob("AriaPlus-*-Setup.exe"):
        match = re.fullmatch(r"AriaPlus-([0-9]{1,5}(?:\.[0-9]{1,5}){2})-Setup\.exe", path.name)
        if match and version_key(match[1]) <= version_key(VERSION):
            try:
                path.unlink()
            except OSError:
                pass


def launch(directory, package):
    """Only called after the download service has saved its session and stopped."""
    if not package.installed or version_key(package.version) <= version_key(VERSION):
        raise UpdateError("安装包版本不匹配。")
    path = Path(directory) / "packages" / package.name
    verify(path, package)
    subprocess.Popen(
        [str(path), "/SILENT", "/NORESTART", "/UPDATE", f"/DIR={Path(sys.executable).parent}"],
        cwd=path.parent,
    )
