"""Run the actual installer on a clean Windows test account. No existing install allowed."""

import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time
import winreg
from ctypes import wintypes
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.native import HOST, REGISTRY
from src.options import VERSION

ROOT = Path(__file__).resolve().parents[1]
UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\stozn.AriaPlus_is1"


def registry_value(key, name=""):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
            return winreg.QueryValueEx(handle, name)[0]
    except FileNotFoundError:
        return None


def close_test_window(profile):
    # Target only the window belonging to the PID from the isolated profile's lock.
    lock = profile / "desktop.lock"
    deadline = time.monotonic() + 35
    while time.monotonic() < deadline:
        if lock.exists() and (profile / "engine_data/aria2.session").exists():
            target = int(lock.read_bytes().splitlines()[0])
            closed = []
            user32 = ctypes.windll.user32

            @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
            def visit(hwnd, _):
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value == target and user32.IsWindowVisible(hwnd):
                    title = ctypes.create_unicode_buffer(128)
                    user32.GetWindowTextW(hwnd, title, len(title))
                    if title.value == "AriaPlus":
                        closed.append(user32.PostMessageW(hwnd, 0x0010, 0, 0))
                return True

            user32.EnumWindows(visit, 0)
            if any(closed):
                break
        time.sleep(0.25)
    else:
        raise RuntimeError("Updated app did not restart")
    while lock.exists() and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not lock.exists(), "Test desktop failed to save and stop"
    time.sleep(1)


def run(root):
    setup = ROOT / f"dist/AriaPlus-{VERSION}-Setup.exe"
    dest = root / "安装测试 AriaPlus"
    exe = dest / "AriaPlus.exe"
    uninstaller = dest / "unins000.exe"
    profile = root / "appdata/AriaPlus/profile"
    env = dict(os.environ, LOCALAPPDATA=str(root / "appdata"))
    common = ["/VERYSILENT", "/NORESTART", "/SUPPRESSMSGBOXES"]
    args = [setup, *common, "/NOICONS", "/TASKS=", f"/DIR={dest}"]
    original_host = registry_value(REGISTRY)

    def execute(command):
        subprocess.run(command, check=True, timeout=90, cwd=root, env=env)

    try:
        execute(args)
        assert exe.is_file() and uninstaller.is_file()
        assert (dest / "installed.flag").read_text() == VERSION
        assert Path(registry_value(UNINSTALL, "InstallLocation")) == dest
        assert not (dest / "data").exists()
        execute([exe, "--smoke-test"])
        if original_host is None:
            execute([exe, "--register-browser"])
            assert Path(registry_value(REGISTRY)) == profile / (HOST + ".json")
        print("Per-user installation and smoke test passed")

        profile.mkdir(parents=True, exist_ok=True)
        cfg = dict(browser_enabled=False, check_app_updates=False, close_to_tray=False, max_active=7)
        cfg["default_dir"] = str(root / "downloads")
        (profile / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
        (profile / "meta.json").write_text('{"example":{"status_cache":"complete"}}')
        execute([*args, "/UPDATE"])
        close_test_window(profile)
        assert json.loads((profile / "config.json").read_bytes())["max_active"] == 7
        assert "example" in json.loads((profile / "meta.json").read_bytes())
        assert not (dest / "data").exists()
        if original_host is None:
            execute([exe, "--register-browser"])
        print("Upgrade, automatic restart and profile preservation passed")
    finally:
        if uninstaller.exists():
            execute([uninstaller, *common])
    assert not exe.exists() and not registry_value(UNINSTALL, "InstallLocation")
    assert registry_value(REGISTRY) == original_host
    assert (profile / "config.json").is_file() and (profile / "meta.json").is_file()
    print("Uninstall kept the profile and preserved unrelated Chrome registrations")


if __name__ == "__main__":
    if registry_value(UNINSTALL, "UninstallString") is not None:
        raise RuntimeError("An existing installation must not be used for the installer test")
    with tempfile.TemporaryDirectory(dir=ROOT / ".build", prefix="setup-test-") as tmp:
        run(Path(tmp))
