# -*- coding: utf-8 -*-
"""
End-to-end self test for AriaEngine (multi-thread, resume, replace URL mid-download).
Run: python self_test.py
"""

import hashlib
import http.server
import os
import shutil
import socket
import struct
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from engine import AriaEngine

SIZE = 40 * 1024 * 1024  # 40MB
PATTERN = bytes(range(256)) * 4096
DATA = (PATTERN * (SIZE // len(PATTERN) + 1))[:SIZE]
SHA = hashlib.sha256(DATA).hexdigest()


class Stats:
    def __init__(self):
        self.lock = threading.Lock()
        self.active_conns = 0
        self.max_conns = 0
        self.mirror_bytes_served = 0
        self.mirror_ranges = []


STATS = Stats()


class QS(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, r, c):
        pass


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_HEAD(self):
        self.handle_req(True)

    def do_GET(self):
        self.handle_req(False)

    def handle_req(self, head):
        rng = self.headers.get("Range")
        s, e = 0, len(DATA) - 1
        if rng:
            spec = rng.split("=")[1].split(",")[0]
            a, b = spec.split("-")
            s = int(a)
            e = min(e, int(b)) if b else e
        full = e - s + 1
        path = self.path.split("?")[0]

        with STATS.lock:
            STATS.active_conns += 1
            STATS.max_conns = max(STATS.max_conns, STATS.active_conns)

        try:
            self.send_response(206 if rng else 200)
            self.send_header("Content-Length", str(full))
            self.send_header("Accept-Ranges", "bytes")
            if rng:
                size = len(DATA) + 1 if path == "/wrong-size" else len(DATA)
                self.send_header("Content-Range", f"bytes {s}-{e}/{size}")
            self.end_headers()
            if head:
                return

            limit = full
            if path.startswith("/fail"):
                limit = min(full, full // 5)
            pos = s
            sent = 0
            throttle = path.startswith("/slow") or path.startswith("/mirror") or path.startswith("/fail")
            while sent < limit:
                n = min(32768, limit - sent)
                self.wfile.write(b"Z" * n if path == "/wrong-content" else DATA[pos : pos + n])
                self.wfile.flush()
                pos += n
                sent += n
                if path.startswith("/mirror"):
                    with STATS.lock:
                        STATS.mirror_bytes_served += n
                if throttle:
                    time.sleep(0.06 if not path.startswith("/fail") else 0.01)
            if path.startswith("/mirror") and s > 0:
                with STATS.lock:
                    STATS.mirror_ranges.append((s, e))
            if path.startswith("/fail"):
                self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                self.connection.close()
                self.close_connection = True
        except Exception:
            pass
        finally:
            with STATS.lock:
                STATS.active_conns -= 1


def wait_status(eng, gid, targets, timeout=45):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            st = eng.tell_status(gid, ["status", "completedLength", "totalLength"])
            if st.get("status") in targets:
                return st
        except Exception:
            pass
        time.sleep(0.3)
    raise TimeoutError(f"No matching status for {gid} after {timeout}s")


def main():
    srv = QS(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    tmp = tempfile.mkdtemp(prefix="ariaplus_test_")
    settings = {"default_dir": tmp, "min_split_mb": 1, "split": 16}
    eng = AriaEngine(os.path.join(tmp, "eng"), settings)
    try:
        eng.start()
        print("[OK] aria2 engine started on RPC port", eng.port)
        base = f"http://127.0.0.1:{port}"
        dl = os.path.join(tmp, "downloads")
        os.makedirs(dl, exist_ok=True)

        # 1. Multi-thread & pause/resume & paused replace (via replace_urls on paused -> readd path)
        g1 = eng.add_download(
            [f"{base}/slow_1.bin"],
            {
                "dir": dl,
                "out": "t1.bin",
                "split": "16",
                "max-connection-per-server": "16",
                "min-split-size": "1M",
            },
        )
        time.sleep(2.0)
        with STATS.lock:
            mc = STATS.max_conns
        print(f"[TEST 1] max concurrent connections on slow server: {mc} (expect >= 8)")
        assert mc >= 8, "Multi-thread connections not observed!"

        eng.pause(g1)
        time.sleep(0.6)
        stp = eng.tell_status(g1, ["status", "completedLength"])
        print("[TEST 1] paused at:", stp)
        assert stp["status"] == "paused" and int(stp["completedLength"]) > 0

        original = Path(dl) / "t1.bin"
        control = Path(dl) / "t1.bin.aria2"
        before = (hashlib.sha256(original.read_bytes()).digest(), control.read_bytes())
        for endpoint, expected in (("wrong-size", "大小"), ("wrong-content", "内容")):
            try:
                eng.replace_urls(g1, [f"{base}/{endpoint}"], resume=True)
            except ValueError as exc:
                assert expected in str(exc), exc
            else:
                raise AssertionError(f"Accepted mismatched {endpoint}")
            assert eng.tell_status(g1, ["status", "completedLength"]) == stp
            assert before == (hashlib.sha256(original.read_bytes()).digest(), control.read_bytes())
        print("[OK] Refused wrong size and same-size wrong content, preserved payload and checkpoint")
        new_g1, method = eng.replace_urls(g1, [f"{base}/mirror_1.bin"], resume=True)
        print(
            f"[TEST 1] paused -> replace_urls -> method={method}, new_gid={new_g1}, engine alive={eng.is_running()}"
        )
        assert eng.is_running(), "Engine crashed after paused replace!"
        st1 = wait_status(eng, new_g1, ("complete", "error"))
        sha1 = hashlib.sha256((Path(dl) / "t1.bin").read_bytes()).hexdigest()
        print("[TEST 1] final:", st1["status"], "sha match:", sha1 == SHA)
        assert st1["status"] == "complete" and sha1 == SHA

        # 2. Active changeUri replace (in-place)
        STATS.mirror_bytes_served = 0
        STATS.mirror_ranges = []
        g2 = eng.add_download(
            [f"{base}/slow_2.bin"],
            {
                "dir": dl,
                "out": "t2.bin",
                "split": "8",
                "max-connection-per-server": "8",
                "min-split-size": "1M",
            },
        )
        # changeUri needs a complete piece to probe without pausing the active job.
        deadline = time.monotonic() + 12
        while not eng.tell_status(g2, ["bitfield"]).get("bitfield", "").strip("0"):
            assert time.monotonic() < deadline, "No complete piece for active check"
            time.sleep(0.08)
        st_pre2 = eng.tell_status(g2, ["status", "completedLength"])
        print("[TEST 2] active before changeUri:", st_pre2)
        try:
            eng.replace_urls(g2, [f"{base}/wrong-content"], keep_old=True)
        except ValueError as exc:
            assert "内容" in str(exc), exc
        else:
            raise AssertionError("Unexpected changeUri with a different file")
        assert all("wrong-content" not in u["uri"] for u in eng.get_files(g2)[0]["uris"])
        print("[OK] Refused a wrong mirror before changing the active transfer")
        new_g2, method2 = eng.replace_urls(g2, [f"{base}/mirror_2.bin"], resume=True)
        assert new_g2 == g2 and method2 == "changeUri", f"Expected changeUri path, got {method2}"
        st2 = wait_status(eng, new_g2, ("complete", "error"))
        sha2 = hashlib.sha256((Path(dl) / "t2.bin").read_bytes()).hexdigest()
        print(
            f"[TEST 2] active changeUri final: {st2['status']}, sha match: {sha2 == SHA}, engine alive: {eng.is_running()}"
        )
        assert st2["status"] == "complete" and sha2 == SHA and eng.is_running()

        # 3. Mid-download network failure (error state) -> replace URL & resume
        g3 = eng.add_download(
            [f"{base}/fail_3.bin"],
            {
                "dir": dl,
                "out": "t3.bin",
                "split": "8",
                "max-connection-per-server": "8",
                "min-split-size": "1M",
                "max-tries": "1",
                "retry-wait": "0",
            },
        )
        st3 = wait_status(eng, g3, ("error",), timeout=30)
        partial3 = int(st3["completedLength"])
        assert 0 < partial3 < SIZE
        print(
            f"[TEST 3] task failed mid-download: status={st3['status']}, partial completedLength={partial3}"
        )

        with STATS.lock:
            STATS.mirror_bytes_served = 0
            STATS.mirror_ranges = []
        new_g3, method3 = eng.replace_urls(g3, [f"{base}/mirror_3.bin"], resume=True)
        st3f = wait_status(eng, new_g3, ("complete", "error"))
        sha3 = hashlib.sha256((Path(dl) / "t3.bin").read_bytes()).hexdigest()
        with STATS.lock:
            mb = STATS.mirror_bytes_served
        total_mb = 40 * 1024 * 1024
        print(
            f"[TEST 3] after replace URL: status={st3f['status']}, sha match={sha3 == SHA}, "
            f"mirror served {mb / 1024 / 1024:.2f} MB out of 40.00 MB"
        )
        assert st3f["status"] == "complete" and sha3 == SHA
        assert 0 < mb < total_mb * 0.9, f"Re-downloaded whole file instead of resuming! mirror served {mb}"

        print("\nALL 3 END-TO-END TESTS PASSED SUCCESSFULLY.")
    finally:
        eng.stop(force=True)
        srv.shutdown()
        srv.server_close()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
