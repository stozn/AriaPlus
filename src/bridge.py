"""Local extension transport. Success means aria2 accepted the job and returned a GID."""

import http.server
import json
import secrets
import threading
from concurrent.futures import TimeoutError

from options import VERSION, clean_urls


class BridgeHTTPServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, port, token, status_cb, submit):
        self.bridge_token = token
        self.status_cb = status_cb
        self.submit = submit
        super().__init__(("127.0.0.1", port), BridgeHandler)


class BridgeHandler(http.server.BaseHTTPRequestHandler):
    timeout = 8

    def log_message(self, *args):
        pass

    def _send(self, code, obj=None):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8") if obj is not None else b""
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            if code != 204:
                self.send_header("Content-Length", str(len(body)))
            origin = self.headers.get("Origin", "")
            if origin.startswith("chrome-extension://"):
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Access-Control-Allow-Headers", "Content-Type, X-AriaPlus-Token")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Private-Network", "true")
            self.end_headers()
            if body:
                self.wfile.write(body)
        except OSError:
            pass

    def _authorized(self):
        token = self.headers.get("X-AriaPlus-Token", "")
        if token and secrets.compare_digest(token.encode(), self.server.bridge_token.encode()):
            return True
        self._send(401, {"ok": False, "error": "invalid_token"})
        return False

    def do_OPTIONS(self):
        self._send(204)

    def do_GET(self):
        path = self.path.split("?", 1)[0].rstrip("/")
        if path in ("/api/ping", ""):
            return self._send(200, {"app": "AriaPlus", "ok": True, "version": VERSION})
        if path != "/api/status":
            return self._send(404, {"ok": False, "error": "not_found"})
        if self._authorized():
            self._send(200, dict(self.server.status_cb(), ok=True, app="AriaPlus", version=VERSION))

    def do_POST(self):
        if not self._authorized():
            return
        if self.path.rstrip("/") != "/api/add":
            return self._send(404, {"ok": False, "error": "not_found"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 256 * 1024:
                return self._send(413, {"ok": False, "error": "请求大小无效"})
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError()
            urls = clean_urls(data.get("urls") or [data.get("url")], web_only=True)
            spec = {"urls": urls}
            for key in ("filename", "dir", "referer", "user_agent", "cookie", "proxy", "split"):
                value = str(data.get(key) or "").strip()
                if any(c in value for c in "\r\n\0"):
                    raise ValueError()
                spec[key] = value
        except (ValueError, TypeError, OSError):
            return self._send(400, {"ok": False, "error": "请检查链接与下载参数"})
        try:
            pending = self.server.submit(spec)
            try:
                gid = pending.result(timeout=6)
            except TimeoutError:
                pending.cancel()
                raise
            if not gid:
                raise RuntimeError()
        except ValueError as exc:
            return self._send(400, {"ok": False, "error": str(exc)})
        except Exception:
            return self._send(503, {"ok": False, "error": "内核未确认任务，请检查桌面端"})
        self._send(200, {"ok": True, "count": len(urls), "gid": gid})


def start_bridge(preferred_port, token, status_cb, submit):
    try:
        server = BridgeHTTPServer(int(preferred_port), token, status_cb, submit)
    except OSError:
        server = BridgeHTTPServer(0, token, status_cb, submit)
    threading.Thread(target=server.serve_forever, args=(0.1,), daemon=True).start()
    return server
