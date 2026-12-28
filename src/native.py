"""Chrome native messaging. Only the packaged helper sees the private desktop session."""

import base64
import hashlib
import http.client
import json
import os
import struct
import sys
import tempfile
from pathlib import Path

HOST = "com.stozn.ariaplus"
ORIGIN = "chrome-extension://laicfecnhoonlpbnfiibomogaooeengp/"
REGISTRY = rf"Software\Google\Chrome\NativeMessagingHosts\{HOST}"
SESSION = "browser.session"
MAX_REQUEST = 256 * 1024
MAX_RESPONSE = 1024 * 1024
OFFLINE = "请先启动 AriaPlus 桌面端，再重试。"


def extension_origin(key):
    digest = hashlib.sha256(base64.b64decode(key, validate=True)).hexdigest()[:32]
    extension_id = "".join(chr(ord("a") + int(c, 16)) for c in digest)
    return f"chrome-extension://{extension_id}/"


def manifest(exe):
    return {
        "name": HOST,
        "description": "AriaPlus browser integration",
        "path": str(exe),
        "type": "stdio",
        "allowed_origins": [ORIGIN],
    }


def register(directory):
    import winreg

    exe = Path(sys.executable).resolve()
    if not getattr(sys, "frozen", False):
        raise OSError("请使用 Windows 发布版启用浏览器连接")
    target = directory / (HOST + ".json")
    content = json.dumps(manifest(exe), ensure_ascii=False, indent=2).encode()
    if not target.exists() or target.read_bytes() != content:
        tmp = target.with_suffix(".tmp")
        tmp.write_bytes(content)
        os.replace(tmp, target)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REGISTRY) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, str(target))


def unregister(directory):
    import winreg

    # Never remove a registration that belongs to another portable copy.
    target = directory / (HOST + ".json")
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REGISTRY) as key:
            if Path(winreg.QueryValueEx(key, "")[0]) != target:
                return
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, REGISTRY)
    except FileNotFoundError:
        pass
    target.unlink(missing_ok=True)


def forward(directory, message):
    """No caller-controlled URLs, ports, paths or proxy settings."""
    if not isinstance(message, dict):
        return {"ok": False, "error": "请求格式错误"}
    action = message.get("action")
    body = None
    if action == "status":
        method, path = "GET", "/api/status"
    elif action == "add" and isinstance(message.get("task"), dict):
        method, path = "POST", "/api/add"
        task = message["task"]
        fields = ("url", "filename", "referer", "cookie", "user_agent")
        if not isinstance(task.get("url"), str) or not all(
            k in fields and isinstance(v, str) for k, v in task.items()
        ):
            return {"ok": False, "error": "下载参数无效"}
        size = message.get("size", 0)
        if not isinstance(size, int) or size < 0:
            return {"ok": False, "error": "文件大小无效"}
        body = json.dumps(dict(task, size=size), ensure_ascii=False).encode()
    else:
        return {"ok": False, "error": "不支持的操作"}
    try:
        session = json.loads((directory / SESSION).read_bytes())
        owner = (directory / "desktop.lock").read_bytes().splitlines()[0]
        if str(session["pid"]).encode() != owner:
            raise ValueError()
        conn = http.client.HTTPConnection("127.0.0.1", int(session["port"]), timeout=8)
        try:
            headers = {"X-AriaPlus-Token": session["secret"], "Content-Type": "application/json"}
            conn.request(method, path, body=body, headers=headers)
            response = conn.getresponse()
            reply = json.loads(response.read(MAX_RESPONSE))
            if response.status == 401 or not isinstance(reply, dict):
                raise ValueError()
            return reply
        finally:
            conn.close()
    except (OSError, ValueError, KeyError, IndexError, TypeError, OverflowError, http.client.HTTPException):
        return {"ok": False, "error": OFFLINE}


def read_exact(stream, count):
    data = bytearray()
    while len(data) < count:
        chunk = stream.read(count - len(data))
        if not chunk:
            break
        data.extend(chunk)
    return data


def serve(directory, source, target):
    while True:
        size = read_exact(source, 4)
        if not size:
            return 0
        if len(size) != 4:
            return 1
        length = struct.unpack("=I", size)[0]
        if not 0 < length <= MAX_REQUEST:
            return 1
        data = read_exact(source, length)
        if len(data) != length:
            return 1
        try:
            reply = forward(directory, json.loads(data))
        except (ValueError, RecursionError):
            return 1
        payload = json.dumps(reply, ensure_ascii=False).encode()
        if len(payload) > MAX_RESPONSE:
            return 1
        frame = memoryview(struct.pack("=I", len(payload)) + payload)
        while frame:
            count = target.write(frame)
            if not count:
                return 1
            frame = frame[count:]
        target.flush()


def run_host(origin, directory):
    if origin != ORIGIN:
        return 1
    # A PyInstaller windowed EXE has no Python stdio streams. Chrome passes
    # binary pipe handles directly, so open those before importing any Qt code.
    import ctypes
    import msvcrt
    from ctypes import wintypes

    handle = ctypes.windll.kernel32.GetStdHandle
    handle.argtypes = [wintypes.DWORD]
    handle.restype = wintypes.HANDLE

    def pipe(index, mode, flags):
        value = handle(index)
        if not value or value == wintypes.HANDLE(-1).value:
            raise OSError("Missing native messaging pipe")
        fd = msvcrt.open_osfhandle(value, os.O_BINARY | flags)
        return os.fdopen(fd, mode, buffering=0)

    try:
        with pipe(-10, "rb", os.O_RDONLY) as source, pipe(-11, "wb", os.O_WRONLY) as target:
            return serve(directory, source, target)
    except OSError:
        return 1


def installed():
    return bool(getattr(sys, "frozen", False) and Path(sys.executable).with_name("installed.flag").is_file())


def installed_profile():
    return Path(os.environ["LOCALAPPDATA"]) / "AriaPlus" / "profile"


def previous_profile():
    """Only suggest the last registered local copy or the old read-only fallback."""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REGISTRY) as key:
            target = Path(winreg.QueryValueEx(key, "")[0])
        if (
            target.is_absolute()
            and not target.drive.startswith("\\")
            and target.name == HOST + ".json"
            and target.parent != installed_profile()
            and (target.parent / "config.json").is_file()
        ):
            return target.parent
    except (OSError, TypeError, ValueError):
        pass
    fallback = installed_profile().parent
    return fallback if (fallback / "config.json").is_file() else None


def data_path(*, host=False):
    if installed():
        path = installed_profile()
        if not host:
            path.mkdir(parents=True, exist_ok=True)
        return path
    base = (
        Path(sys.executable).parent
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent.parent
    )
    path = base / "data"
    fallback = Path(os.environ.get("LOCALAPPDATA", base)) / "AriaPlus"
    if host:
        # Reading a native request must never initialize a portable profile.
        if not (path / SESSION).exists() and (fallback / SESSION).exists():
            try:
                registered = json.loads((fallback / (HOST + ".json")).read_bytes())
                if Path(registered["path"]) == Path(sys.executable):
                    return fallback
            except (OSError, KeyError, TypeError, ValueError):
                pass
        return path
    try:
        path.mkdir(exist_ok=True)
        with tempfile.TemporaryFile(dir=path):
            pass
    except OSError:
        path = fallback
        path.mkdir(parents=True, exist_ok=True)
    return path
