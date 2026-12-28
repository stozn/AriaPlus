"""Dispatch Chrome's stdio host before Qt or desktop single-instance handling."""

import sys

import native


def main():
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    if arg.startswith("chrome-extension://"):
        if arg != native.ORIGIN:
            return 1
        return native.run_host(arg, native.data_path(host=True))
    if arg in ("--register-browser", "--unregister-browser"):
        if arg == "--register-browser":
            native.register(native.data_path())
        else:
            native.unregister(native.data_path(host=True) if native.installed() else native.data_path())
        return 0
    from app import main as desktop

    return desktop()


if __name__ == "__main__":
    sys.exit(main())
