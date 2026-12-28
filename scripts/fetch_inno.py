"""Provision the pinned Inno Setup compiler in the ignored build directory."""

import hashlib
import subprocess
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / ".build"
URL = "https://github.com/jrsoftware/issrc/releases/download/is-7_1_1/innosetup-7.1.1-x64.exe"
SHA256 = "8a5a6711c3766a6e5fb74f280ba0e3551e719ce94538d901fdbd1f8f9920b3f0"


def main():
    ROOT.mkdir(exist_ok=True)
    setup = ROOT / URL.rsplit("/", 1)[1]
    if not setup.exists() or hashlib.sha256(setup.read_bytes()).hexdigest() != SHA256:
        with urllib.request.urlopen(URL, timeout=60) as response:
            data = response.read(64 * 1024 * 1024)
        if hashlib.sha256(data).hexdigest() != SHA256:
            raise ValueError("Inno Setup SHA-256 mismatch")
        setup.write_bytes(data)
    subprocess.run(
        [
            str(setup),
            "/PORTABLE=1",
            "/CURRENTUSER",
            "/VERYSILENT",
            "/SUPPRESSMSGBOXES",
            "/NORESTART",
            "/NOICONS",
            "/TASKS=",
            f"/DIR={ROOT / 'inno'}",
        ],
        check=True,
        timeout=120,
    )
    if not (ROOT / "inno" / "ISCC.exe").is_file():
        raise RuntimeError("Inno Setup compiler missing")


if __name__ == "__main__":
    main()
