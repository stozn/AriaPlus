"""Install the pinned official Windows aria2 binary without replacing custom files."""

import hashlib
import io
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from engine_update import BUNDLED_VERSION as VERSION
from engine_update import BUNDLED_ZIP_SHA as ZIP_SHA

BASENAME = f"aria2-{VERSION}-win-64bit-build1"
URL = f"https://github.com/aria2/aria2/releases/download/release-{VERSION}/{BASENAME}.zip"
EXE_SHA = "be2099c214f63a3cb4954b09a0becd6e2e34660b886d4c898d260febfe9d70c2"
ENGINE = Path(__file__).resolve().parents[1] / "engine"


def verify(blob, expected, name):
    if hashlib.sha256(blob).hexdigest() != expected:
        raise ValueError(f"{name} failed SHA-256 verification. Existing files are unchanged.")


def download():
    for attempt in range(3):
        try:
            with urllib.request.urlopen(URL, timeout=60) as response:
                return response.read(8 * 1024 * 1024)
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2**attempt)


def install(directory):
    directory.mkdir(parents=True, exist_ok=True)
    archive = directory / "aria2.zip"
    binary = directory / "aria2c.exe"
    data = archive.read_bytes() if archive.exists() else download()
    verify(data, ZIP_SHA, archive.name)
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        payload = zf.read(f"{BASENAME}/aria2c.exe")
    verify(payload, EXE_SHA, binary.name)
    if binary.exists():
        verify(binary.read_bytes(), EXE_SHA, binary.name)
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        for dest, blob in ((archive, data), (binary, payload)):
            if not dest.exists():
                source = Path(tmp) / dest.name
                source.write_bytes(blob)
                source.rename(dest)
    print(f"Verified aria2 {VERSION} (Windows x64)")


if __name__ == "__main__":
    install(ENGINE)
