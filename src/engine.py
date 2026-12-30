# -*- coding: utf-8 -*-
"""
AriaPlus engine wrapper: manages the official open-source aria2c daemon and
provides high-level task operations including safe mid-download URL replacement.
"""

import http.client
import json
import os
import secrets
import socket
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path

import engine_update
import resume_check
from options import clean_urls, connection_options, guess_name, origin


class RpcError(Exception):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def find_free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def get_aria2_path():
    root = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
    binary = root / "engine" / "aria2c.exe"
    if not binary.is_file():
        raise FileNotFoundError("缺少内置下载引擎，请重新安装 AriaPlus 或解压完整的便携包。")
    return str(binary)


def clean_session(data):
    return b"".join(
        line
        for line in data.splitlines(keepends=True)
        if not line.lstrip().lower().startswith((b"header=cookie:", b"header=authorization:"))
    )


class AriaEngine:
    def __init__(self, data_dir, settings):
        self.data_dir = data_dir
        self.settings = settings
        self.port = find_free_port()
        self.secret = secrets.token_hex(16)
        self.proc = None
        self.version = ""
        self._req_id = 0
        os.makedirs(self.data_dir, exist_ok=True)
        self.session_file = Path(self.data_dir) / "aria2.session"
        self.pending = Path(self.data_dir) / "aria2.pending"
        self.last_checkpoint = 0
        self.update_warning = ""
        self._selected = None
        self._checked_update = False

    def _publish_session(self):
        # aria2 can serialize arbitrary headers. Never keep cookies in the restore file.
        source = self.pending if self.pending.is_file() else self.session_file
        if not source.exists():
            self.session_file.touch()
            return
        data = source.read_bytes()
        clean = clean_session(data)
        if data != clean or source == self.pending:
            staging = self.session_file.with_suffix(".tmp")
            staging.write_bytes(clean)
            os.replace(staging, self.session_file)
            self.pending.unlink(missing_ok=True)

    def checkpoint(self, force=False):
        if force or time.monotonic() - self.last_checkpoint >= 15:
            self.rpc("aria2.saveSession", timeout=2)
            self._publish_session()
            self.last_checkpoint = time.monotonic()

    def start(self):
        # A completed update is picked up only by a new desktop session.
        if not self._checked_update:
            self._checked_update = True
            try:
                self._selected = engine_update.selected(self.data_dir)
            except engine_update.UpdateError as exc:
                self.update_warning = str(exc)
        if self._selected:
            expected, exe = self._selected
            try:
                self._launch(exe)
                if self.version != expected:
                    raise RuntimeError("引擎版本不匹配")
                return
            except (OSError, RuntimeError, subprocess.SubprocessError):
                self.stop(force=True)
                engine_update.reject_failed(self.data_dir, exe)
                self._selected = None
                self.update_warning = "新版引擎启动失败，已恢复内置版本。"
                self.port = find_free_port()
                self.secret = secrets.token_hex(16)
        self._launch(get_aria2_path())

    def _launch(self, exe):
        self._publish_session()
        env = os.environ.copy()
        # Avoid inheriting IDE/sandbox proxy env vars silently for downloads
        for k in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy"):
            env.pop(k, None)

        default_dir = self.settings.get("default_dir") or os.path.join(os.path.expanduser("~"), "Downloads")
        os.makedirs(default_dir, exist_ok=True)
        options = connection_options(self.settings)

        args = [
            exe,
            "--enable-rpc=true",
            f"--rpc-listen-port={self.port}",
            f"--rpc-secret={self.secret}",
            "--rpc-listen-all=false",
            f"--max-concurrent-downloads={int(self.settings.get('max_active', 5))}",
            *(f"--{k}={v}" for k, v in options.items()),
            "--no-conf=true",
            "--console-log-level=error",
            "--max-resume-failure-tries=0",
            "--max-tries=5",
            "--retry-wait=3",
            "--connect-timeout=15",
            "--timeout=30",
            "--auto-save-interval=5",
            "--save-session-interval=0",
            f"--input-file={self.session_file}",
            f"--save-session={self.pending}",
            f"--dir={default_dir}",
            "--continue=true",
            "--allow-overwrite=false",
            "--auto-file-renaming=false",
            "--remove-control-file=false",
            "--file-allocation=prealloc",
            "--summary-interval=0",
            "--no-proxy=127.0.0.1,localhost",
        ]
        limit_kb = int(self.settings.get("global_speed_limit_kb", 0) or 0)
        if limit_kb > 0:
            args.append(f"--max-overall-download-limit={limit_kb}K")
        proxy = (self.settings.get("proxy") or "").strip()
        if proxy:
            args.append(f"--all-proxy={proxy}")
        dht_port = int(self.settings.get("listen_port", 0) or 0)
        if dht_port > 0:
            args.append(f"--listen-port={dht_port}-{dht_port}")

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        self.proc = subprocess.Popen(
            args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env, creationflags=creationflags
        )
        deadline = time.time() + 12
        last_err = None
        while time.time() < deadline:
            if self.proc.poll() is not None:
                _, err = self.proc.communicate()
                raise RuntimeError("aria2 内核启动失败：\n" + (err.decode("utf-8", errors="replace")[-1500:]))
            try:
                self.version = self.rpc("aria2.getVersion", timeout=1.5)["version"]
                return
            except Exception as e:
                last_err = e
                time.sleep(0.15)
        self.stop(force=True)
        raise RuntimeError(f"连接 aria2 RPC 超时: {last_err}")

    def stop(self, force=False):
        proc = self.proc
        if proc is None:
            return
        try:
            if self.is_running() and not force:
                with suppress(Exception):
                    self.checkpoint(True)
                with suppress(Exception):
                    self.rpc("aria2.forceShutdown", timeout=2)
                    proc.wait(timeout=6)
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=3)
        finally:
            if proc.stderr:
                proc.stderr.close()
            self.proc = None
            if self.pending.exists():
                self._publish_session()

    def is_running(self):
        return self.proc is not None and self.proc.poll() is None

    def ensure_running(self):
        if not self.is_running():
            self.stop()
            self.port = find_free_port()
            self.secret = secrets.token_hex(16)
            self.start()

    def rpc(self, method, params=None, timeout=4):
        self._req_id += 1
        p = params or []
        payload = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": str(self._req_id),
                "method": method,
                "params": ["token:" + self.secret] + p,
            }
        ).encode("utf-8")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            conn.request("POST", "/jsonrpc", body=payload, headers={"Content-Type": "application/json"})
            resp_raw = conn.getresponse().read()
            resp = json.loads(resp_raw.decode("utf-8", errors="replace"))
        except http.client.HTTPException as e:
            raise RpcError(f"RPC 通信失败: {e}")
        finally:
            conn.close()
        if "error" in resp:
            err = resp["error"]
            raise RpcError(err.get("message", "unknown rpc error"), err.get("code"))
        return resp.get("result")

    def multicall(self, calls, timeout=4):
        """calls: list of (method, params) where params excludes token."""
        inner = []
        for m, p in calls:
            inner.append({"methodName": m, "params": ["token:" + self.secret] + list(p)})
        payload = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": "mc",
                "method": "system.multicall",
                "params": [inner],
            }
        ).encode("utf-8")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            conn.request("POST", "/jsonrpc", body=payload, headers={"Content-Type": "application/json"})
            data = json.loads(conn.getresponse().read().decode("utf-8", errors="replace"))
        finally:
            conn.close()
        if "error" in data:
            raise RpcError(data["error"].get("message", "multicall failed"), data["error"].get("code"))
        results = data.get("result", [])
        out = []
        for item in results:
            if isinstance(item, list) and item and isinstance(item[0], dict) and "faultCode" in item[0]:
                raise RpcError("内核未能返回完整任务状态")
            elif isinstance(item, list) and item:
                out.append(item[0])
            else:
                raise RpcError("内核未能返回完整任务状态")
        return out

    # ---------- high-level operations ----------

    def add_download(self, urls, options):
        return self.rpc("aria2.addUri", [urls, options])

    def pause(self, gid):
        try:
            return self.rpc("aria2.pause", [gid])
        except RpcError as e:
            if "Active Download not found" in str(e) or "cannot be paused now" in str(e):
                return None
            raise

    def unpause(self, gid):
        return self.rpc("aria2.unpause", [gid])

    def remove_from_queue(self, gid):
        """Remove from active/waiting/paused OR stopped list; leave partial file & .aria2 intact."""
        try:
            st = self.tell_status(gid, ["status"])
        except RpcError as exc:
            if "not found" in str(exc).lower():
                return
            raise
        if st["status"] in ("active", "waiting", "paused"):
            self.rpc("aria2.remove", [gid])
            deadline = time.monotonic() + 4
            while True:
                try:
                    if self.tell_status(gid, ["status"])["status"] in ("removed", "complete", "error"):
                        break
                except RpcError as exc:
                    if "not found" in str(exc).lower():
                        return
                    raise
                if time.monotonic() >= deadline:
                    raise RpcError("停止任务超时，请稍后重试")
                time.sleep(0.06)
        self.rpc("aria2.removeDownloadResult", [gid])

    def remove_task(self, gid, delete_files=False):
        try:
            st = self.tell_status(gid, ["status", "files", "dir", "completedLength"])
        except RpcError as exc:
            if "not found" in str(exc).lower():
                return
            raise
        self.remove_from_queue(gid)
        if delete_files:
            for f in st.get("files", []):
                if not f.get("path"):
                    continue
                path = Path(f["path"])
                control = Path(str(path) + ".aria2")
                if not path.resolve().is_relative_to(Path(st["dir"]).resolve()):
                    raise ValueError("文件位于下载目录之外，已保留")
                if st["status"] == "complete" or int(f.get("completedLength", 0)) > 0 or control.exists():
                    path.unlink(missing_ok=True)
                    control.unlink(missing_ok=True)

    def tell_status(self, gid, keys=None):
        params = [gid] + ([keys] if keys else [])
        return self.rpc("aria2.tellStatus", params)

    def get_files(self, gid):
        return self.rpc("aria2.getFiles", [gid])

    def get_option(self, gid):
        try:
            return self.rpc("aria2.getOption", [gid])
        except RpcError:
            return {}

    def snapshot(self):
        keys = [
            "gid",
            "status",
            "totalLength",
            "completedLength",
            "downloadSpeed",
            "uploadSpeed",
            "errorCode",
            "errorMessage",
            "dir",
            "files",
        ]
        page = 500
        active, waiting, stopped, stat = self.multicall(
            [
                ("aria2.tellActive", [keys]),
                ("aria2.tellWaiting", [0, page, keys]),
                ("aria2.tellStopped", [0, page, keys]),
                ("aria2.getGlobalStat", []),
            ]
        )
        for group, method, count in (
            (waiting, "aria2.tellWaiting", "numWaiting"),
            (stopped, "aria2.tellStopped", "numStopped"),
        ):
            for offset in range(page, int(stat[count]), page):
                group.extend(self.rpc(method, [offset, page, keys]))
        live = {st["gid"]: st for group in (stopped, waiting, active) for st in group}
        return live, stat

    def _pause_for_replace(self, gid):
        self.pause(gid)
        deadline = time.monotonic() + 4
        while True:
            st = self.tell_status(gid)
            if st["status"] == "paused":
                return st
            if st["status"] not in ("active", "waiting") or time.monotonic() >= deadline:
                raise RpcError("任务状态发生变化，请刷新后再试")
            time.sleep(0.08)

    def replace_urls(
        self,
        gid,
        new_urls,
        keep_old=False,
        resume=True,
        referer=None,
        user_agent=None,
        cookie=None,
        extra_headers=None,
        fallback_meta=None,
        proxy=None,
    ):
        """Use changeUri for running transfers. Never call it on a paused job."""
        new_urls = clean_urls(new_urls)
        meta = fallback_meta or {}
        try:
            st = self.tell_status(gid)
        except RpcError:
            if not meta:
                raise
            st = dict(status="notlive", dir=meta.get("dir"), files=[{"path": meta.get("path")}])
        status = st["status"]
        files = st.get("files") or []
        if status == "complete" or len(files) > 1 or st.get("bittorrent") or meta.get("single_file") is False:
            raise ValueError("只有未完成的单文件直链任务可以换链")
        if not resume and (keep_old or len(new_urls) != 1):
            raise ValueError("另存为新文件时请只填一个新链接，不能追加镜像。")
        if any(u.lower().startswith("magnet:") for u in new_urls + (meta.get("urls") or [])):
            raise ValueError("磁力任务不支持换链")
        old_urls = list(dict.fromkeys(u["uri"] for f in files for u in f.get("uris", []))) or meta.get(
            "urls", []
        )
        all_urls = list(dict.fromkeys(new_urls + (old_urls if keep_old else [])))
        different_origin = bool(old_urls and any(origin(u) != origin(old_urls[0]) for u in all_urls))
        if cookie and len({origin(u) for u in all_urls}) > 1:
            raise ValueError("使用 Cookie 时请只选择同一站点的镜像")
        prev_opt = self.get_option(gid)
        has_headers = bool(prev_opt.get("header") or meta.get("cookie"))
        header_override = any((referer, user_agent, cookie, extra_headers, proxy)) or (
            different_origin and has_headers
        )
        path = (files[0].get("path") if files else "") or meta.get("path")
        opts = connection_options(self.settings, prev_opt.get("split") or meta.get("split"))
        for key in ("max-connection-per-server", "min-split-size"):
            if prev_opt.get(key):
                opts[key] = prev_opt[key]
        opts.update(
            {
                "dir": st.get("dir") or self.settings["default_dir"],
                "continue": "true" if resume else "false",
                "allow-overwrite": "false",
                "auto-file-renaming": "false",
            }
        )
        if path:
            opts["out"] = os.path.basename(path)
        for k, value in (
            ("user-agent", user_agent or prev_opt.get("user-agent") or meta.get("user_agent")),
            ("referer", referer or prev_opt.get("referer") or meta.get("referer")),
            ("all-proxy", proxy or prev_opt.get("all-proxy") or meta.get("proxy")),
        ):
            if value:
                opts[k] = value
        headers = prev_opt.get("header", []) if not different_origin else []
        if isinstance(headers, str):
            headers = headers.splitlines()
        if cookie:
            headers = [h for h in headers if not h.lower().startswith("cookie:")]
            headers.append("Cookie: " + cookie.strip())
        if headers or extra_headers:
            opts["header"] = headers + list(extra_headers or [])
        if resume:
            # The RPC bitmap covers only complete pieces. Pause briefly to flush
            # partial blocks if there is no complete piece to sample yet.
            paused_here = status == "waiting" or (
                status == "active" and not st.get("bitfield", "").strip("0")
            )
            if paused_here:
                st = self._pause_for_replace(gid)
                status = st["status"]
                path = next((f["path"] for f in st.get("files", []) if f.get("path")), path)
            try:
                total, samples = resume_check.local_samples(path, st, meta)
                validation = dict(opts)
                if not validation.get("all-proxy") and self.settings.get("proxy"):
                    validation["all-proxy"] = self.settings["proxy"]
                resume_check.verify(new_urls, total, samples, validation)
            except Exception:
                if paused_here:
                    with suppress(RpcError):
                        self.unpause(gid)
                raise
            if status == "active":
                if self.tell_status(gid, ["status"])["status"] != "active":
                    raise RpcError("校验期间任务状态发生变化，请刷新后再试。")
                if files and not header_override:
                    if keep_old and all(u in old_urls for u in new_urls):
                        return gid, "changeUri"
                    try:
                        _, added = self.rpc(
                            "aria2.changeUri",
                            [gid, int(files[0]["index"]), [] if keep_old else old_urls, new_urls],
                        )
                        if added:
                            return gid, "changeUri"
                    except RpcError:
                        pass
        if status in ("active", "waiting"):
            self._pause_for_replace(gid)

        # Restart in a separate file. Preserve the old payload and its control file.
        if not resume:
            original = Path(path or guess_name(new_urls[0]) or "download")
            opts["out"] = f"{original.stem}.restart-{secrets.token_hex(3)}{original.suffix}"
        if status != "notlive":
            self.remove_from_queue(gid)
        new_gid = self.add_download(all_urls, opts)
        return new_gid, "readd"
