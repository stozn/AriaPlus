"""Build Windows Setup, portable and extension packages from a clean payload."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from src.native import ORIGIN, extension_origin
from src.options import VERSION

ROOT = Path(__file__).resolve().parent
# In-place Setup upgrades must not accumulate a new Qt runtime on every minor release.
RUNTIME_DIR = "_runtime"


def check_version():
    manifest = json.loads((ROOT / "extension/manifest.json").read_text(encoding="utf-8"))
    if not re.fullmatch(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)", VERSION):
        raise ValueError("Expected a numeric major.minor.patch version")
    if manifest["version"] != VERSION:
        raise ValueError("Set matching versions in src/options.py and extension/manifest.json")
    if extension_origin(manifest["key"]) != ORIGIN or "nativeMessaging" not in manifest["permissions"]:
        raise ValueError("Native host and extension identity or permission mismatch")
    return VERSION


def build_installer(dist):
    compiler = ROOT / ".build/inno/ISCC.exe"
    if not compiler.is_file():
        raise RuntimeError("Run python scripts/fetch_inno.py first")
    (ROOT / ".build/installed.flag").write_text(VERSION, encoding="ascii")
    subprocess.run(
        [str(compiler), "/Qp", f"/DVersion={VERSION}", str(ROOT / "scripts/AriaPlus.iss")],
        check=True,
    )
    setup = dist / f"AriaPlus-{VERSION}-Setup.exe"
    if setup.stat().st_size < 1024 * 1024:
        raise RuntimeError("Installer is incomplete")
    return setup


def package_files(package):
    """Use a fresh build tree and package only explicit release files."""
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    archive = dist / f"AriaPlus-{VERSION}-Portable.zip"
    extension = dist / f"AriaPlus-{VERSION}-Extension.zip"
    with zipfile.ZipFile(extension, "w", zipfile.ZIP_DEFLATED) as z:
        folder = package / "extension"
        for src in sorted(folder.rglob("*")):
            if src.is_file():
                z.write(src, src.relative_to(folder))
        z.write(ROOT / "LICENSE", "LICENSE")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for src in sorted(package.rglob("*")):
            if src.is_file():
                z.write(src, src.relative_to(package.parent))
    hashes = []
    for path, required in (
        (
            archive,
            {
                "AriaPlus/AriaPlus.exe",
                "AriaPlus/LICENSE",
                "AriaPlus/extension/manifest.json",
                "AriaPlus/extension/confirm.html",
                f"AriaPlus/{RUNTIME_DIR}/engine/aria2c.exe",
            },
        ),
        (
            extension,
            {
                "manifest.json",
                "popup.html",
                "confirm.html",
                "confirm.js",
                "confirm.css",
                "background.js",
                "content.js",
                "LICENSE",
            },
        ),
    ):
        with zipfile.ZipFile(path) as z:
            if z.testzip() or not required.issubset(z.namelist()):
                raise RuntimeError(f"Invalid release: {path.name}")
            for name in z.namelist():
                file = Path(name.lower())
                if (
                    file.suffix in {".key", ".pem", ".pfx", ".session", ".pending", ".env"}
                    or file.name in {"config.json", "meta.json", ".env", "installed.flag"}
                    or "data" in file.parts[:2]
                ):
                    raise RuntimeError(f"Unexpected private file: {name}")
        hashes.append(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}")
        print("Verified", path, path.stat().st_size, "bytes")
    setup = build_installer(dist)
    hashes.append(f"{hashlib.sha256(setup.read_bytes()).hexdigest()}  {setup.name}")
    (dist / "SHA256SUMS.txt").write_text("\n".join(hashes) + "\n", encoding="ascii", newline="\n")


def verify_native_host(exe):
    """Check the actual GUI executable inherits binary stdio, without any registry changes."""
    import struct

    payload = b'{"action":"status"}'
    request = struct.pack("=I", len(payload)) + payload
    result = subprocess.run(
        [str(exe), ORIGIN, "--parent-window=0"], input=request, capture_output=True, check=True, timeout=12
    )
    frame = result.stdout
    if (
        len(frame) < 4
        or struct.unpack("=I", frame[:4])[0] != len(frame) - 4
        or json.loads(frame[4:]).get("ok") is not False
    ):
        raise RuntimeError("Native host stdio smoke test failed")


def build():
    check_version()
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from src.widgets import icon

    os.chdir(ROOT)
    work = ROOT / ".build"
    work.mkdir(exist_ok=True)
    os.environ["PYINSTALLER_CONFIG_DIR"] = str(work / "pyinstaller")
    os.environ["TEMP"] = os.environ["TMP"] = str(work)
    app = QApplication([])
    logo = work / "ariaplus.ico"
    if not icon("brand").pixmap(128, 128).save(str(logo)):
        raise RuntimeError("Unable to create icon")
    name = "AriaPlus"
    # Isolate PyInstaller's output so rebuilding cannot remove a user's portable data.
    stage = work / "stage"
    if (stage / name / "data").exists():
        raise RuntimeError("Build folder contains app data")
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--onedir",
            "--windowed",
            "--noupx",
            "--name",
            name,
            "--icon",
            str(logo),
            "--contents-directory",
            RUNTIME_DIR,
            "--add-binary",
            str(ROOT / "engine/aria2c.exe") + os.pathsep + "engine",
            "--distpath",
            str(stage),
            "--workpath",
            str(work / "work"),
            "--specpath",
            str(work),
            "--log-level",
            "WARN",
            str(ROOT / "src/launcher.py"),
        ],
        check=True,
    )
    package = stage / name
    verify_native_host(package / "AriaPlus.exe")
    subprocess.run([str(package / "AriaPlus.exe"), "--smoke-test"], check=True, timeout=40)
    for rel in (
        "manifest.json",
        "background.js",
        "content.js",
        "popup.js",
        "popup.css",
        "popup.html",
        "confirm.html",
        "confirm.js",
        "confirm.css",
        "icons/icon16.png",
        "icons/icon32.png",
        "icons/icon48.png",
        "icons/icon128.png",
    ):
        dest = package / "extension" / rel
        dest.parent.mkdir(exist_ok=True, parents=True)
        shutil.copy2(ROOT / "extension" / rel, dest)
    with zipfile.ZipFile(ROOT / "engine/aria2.zip") as engine:
        for f in engine.namelist():
            filename = Path(f).name
            if filename in ("COPYING", "LICENSE.OpenSSL", "AUTHORS", "README.html"):
                dest = package / "licenses" / "aria2" / filename
                dest.parent.mkdir(exist_ok=True, parents=True)
                dest.write_bytes(engine.read(f))
    for rel in (
        "README.md",
        "LICENSE",
        "THIRD_PARTY.md",
        "docs/preview.png",
        "docs/confirm.png",
        "docs/connections.png",
        "docs/engine.png",
        "docs/migration.png",
    ):
        dest = package / rel
        dest.parent.mkdir(exist_ok=True, parents=True)
        shutil.copy2(ROOT / rel, dest)
    package_files(package)
    app.quit()


if __name__ == "__main__":
    build()
