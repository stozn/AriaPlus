"""User-initiated aria2 Windows x64 updates. No external executable paths are accepted."""

import hashlib
import io
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

BUNDLED_VERSION = "1.37.0"
# The 1.37.0 asset predates GitHub's digest field. Shared with the build-time installer.
BUNDLED_ZIP_SHA = "67d015301eef0b612191212d564c5bb0a14b5b9c4796b76454276a4d28d9b288"
LATEST = "https://api.github.com/repos/aria2/aria2/releases/latest"
ASSETS = "https://github.com/aria2/aria2/releases/download"
MAX_ZIP = 32 * 1024 * 1024
MAX_EXE = 64 * 1024 * 1024


class UpdateError(Exception):
    pass


def version_key(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,5}){2}", value):
        raise UpdateError("无法识别版本号。")
    return tuple(map(int, value.split(".")))


@dataclass(frozen=True)
class Release:
    version: str
    build: int
    size: int
    checksum: str

    @property
    def name(self):
        return f"aria2-{self.version}-win-64bit-build{self.build}"

    @property
    def url(self):
        return f"{ASSETS}/release-{self.version}/{self.name}.zip"


class ReleaseRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme != "https" or target.netloc not in {
            "github.com",
            "release-assets.githubusercontent.com",
            "objects.githubusercontent.com",
        }:
            raise UpdateError("下载地址异常，已停止更新。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url, limit, *, timeout=90):
    request = urllib.request.Request(url, headers={"User-Agent": "AriaPlus-Updater"})
    opener = urllib.request.build_opener(ReleaseRedirects())
    deadline = time.monotonic() + timeout
    try:
        with opener.open(request, timeout=15) as response:
            data = bytearray()
            while chunk := response.read(128 * 1024):
                if len(data) + len(chunk) > limit:
                    raise UpdateError("服务器返回的文件过大，已停止更新。")
                if time.monotonic() > deadline:
                    raise UpdateError("下载超时，请稍后重试。")
                data.extend(chunk)
            return bytes(data)
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429):
            raise UpdateError("GitHub 暂时限制了请求，请稍后重试。") from exc
        raise UpdateError(f"GitHub 请求失败（HTTP {exc.code}），请稍后重试。") from exc
    except OSError as exc:
        raise UpdateError("无法连接 GitHub，请检查网络后重试。") from exc


def check_latest(current):
    try:
        data = json.loads(fetch(LATEST, 1024 * 1024))
    except ValueError as exc:
        raise UpdateError("无法读取 GitHub 版本信息。") from exc
    if not isinstance(data, dict) or data.get("draft") is not False or data.get("prerelease") is not False:
        raise UpdateError("未找到正式发布的 aria2 版本。")
    version = str(data.get("tag_name", "")).removeprefix("release-")
    if version_key(version) <= version_key(current):
        return None
    assets = data.get("assets")
    candidates = {}
    for asset in assets if isinstance(assets, list) else []:
        if not isinstance(asset, dict) or asset.get("state") != "uploaded":
            continue
        match = re.fullmatch(
            rf"aria2-{re.escape(version)}-win-64bit-build([1-9][0-9]{{0,4}})\.zip", str(asset.get("name"))
        )
        if match:
            candidates[int(match[1])] = asset
    if not candidates:
        raise UpdateError(f"aria2 {version} 暂无 Windows x64 安装包。")
    build = max(candidates)
    asset = candidates[build]
    digest = asset.get("digest")
    if version == BUNDLED_VERSION and build == 1:
        digest = "sha256:" + BUNDLED_ZIP_SHA
    if not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise UpdateError(f"aria2 {version} 尚无可验证的 SHA-256，已保留当前版本。")
    size = asset.get("size")
    if type(size) is not int or not 0 < size <= MAX_ZIP:
        raise UpdateError("更新包大小异常。")
    item = Release(version, build, size, digest[7:])
    if data["tag_name"] != "release-" + version or asset.get("browser_download_url") != item.url:
        raise UpdateError("更新包来源异常。")
    return item


def unpack(release, blob):
    if len(blob) != release.size or hashlib.sha256(blob).hexdigest() != release.checksum:
        raise UpdateError("更新包校验失败，已保留当前引擎。")
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            info = archive.getinfo(release.name + "/aria2c.exe")
            if not 0 < info.file_size <= MAX_EXE:
                raise UpdateError("引擎文件大小异常。")
            return archive.read(info)
    except (KeyError, zipfile.BadZipFile, RuntimeError) as exc:
        raise UpdateError("更新包中没有可用的 aria2c.exe。") from exc


def prepare(directory, release):
    """Validate first, then commit the selection atomically without touching running binaries."""
    version_key(release.version)
    payload = unpack(release, fetch(release.url, release.size))
    digest = hashlib.sha256(payload).hexdigest()
    root = Path(directory).resolve() / "updates"
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as staging:
        exe = Path(staging) / "aria2c.exe"
        exe.write_bytes(payload)
        probe = subprocess.run(
            [str(exe), "--no-conf=true", "--version"],
            cwd=staging,
            capture_output=True,
            timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if probe.returncode or probe.stdout.splitlines()[:1] != [f"aria2 version {release.version}".encode()]:
            raise UpdateError("新引擎的版本验证失败，已保留当前引擎。")
        record = Path(staging) / "selected.json"
        record.write_text(json.dumps({"version": release.version, "sha256": digest}), encoding="ascii")
        os.replace(exe, root / f"aria2c-{digest}.exe")
        os.replace(record, root / "selected.json")


def selected(directory):
    """Validate a saved selection on startup, and prefer newer bundled versions."""
    root = Path(directory) / "updates"
    marker = root / "selected.json"
    if not marker.is_file():
        return None
    try:
        if marker.stat().st_size > 4096:
            raise ValueError()
        data = json.loads(marker.read_text(encoding="ascii"))
        version, digest = data["version"], data["sha256"]
        if version_key(version) <= version_key(BUNDLED_VERSION):
            return None
        if not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError()
        exe = root / f"aria2c-{digest}.exe"
        if exe.stat().st_size > MAX_EXE or hashlib.sha256(exe.read_bytes()).hexdigest() != digest:
            raise ValueError()
        return version, str(exe)
    except (OSError, ValueError, KeyError, TypeError, UpdateError, RecursionError) as exc:
        raise UpdateError("更新文件校验失败，已恢复内置引擎。") from exc


def reject_failed(directory, executable):
    """Do not keep retrying a failed binary or discard a newer pending update."""
    root = Path(directory) / "updates"
    marker = root / "selected.json"
    try:
        digest = json.loads(marker.read_text(encoding="ascii"))["sha256"]
        if Path(executable) == root / f"aria2c-{digest}.exe":
            os.replace(marker, root / "failed.json")
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        pass
