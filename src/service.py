"""Single-owner download state. Called only from the serial worker, never from Qt."""

import json
import os
import time
from contextlib import suppress
from pathlib import Path

from engine import AriaEngine, RpcError
from options import bounded, clean_urls, guess_name, task_options


def load_json(path):
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} 格式错误，原文件已保留")
    return data


def save_json(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


def readable_size(value):
    value = max(0, int(value or 0))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            if unit == "B":
                return f"{value} B"
            return f"{value:.2f} {unit}" if value < 100 else f"{value:.1f} {unit}"
        value /= 1024


class Downloads:
    def __init__(self, data_dir, settings):
        self.path = Path(data_dir)
        self.settings = settings
        self.meta_file = self.path / "meta.json"
        self.meta = load_json(self.meta_file)
        self.dirty = False
        for m in self.meta.values():
            if not isinstance(m, dict):
                raise ValueError("任务记录格式错误，原文件已保留")
            if "cookie" in m:
                m.pop("cookie")
                self.dirty = True
        self.engine = AriaEngine(str(self.path / "engine_data"), settings)
        self.last_write = 0
        self.summary = {"summary": {"active": 0, "tasks": 0, "download_speed": "0 B/s"}, "tasks": []}
        self.closing = False

    def flush(self, force=False):
        if self.dirty and (force or time.monotonic() - self.last_write > 4):
            save_json(self.meta_file, self.meta)
            self.dirty = False
            self.last_write = time.monotonic()

    def configure(self, settings):
        Path(settings["default_dir"]).mkdir(exist_ok=True, parents=True)
        previous = self.settings
        if self.engine.is_running():

            def apply(cfg):
                self.engine.rpc(
                    "aria2.changeGlobalOption",
                    [
                        {
                            "max-concurrent-downloads": str(cfg["max_active"]),
                            "max-overall-download-limit": f"{cfg['global_speed_limit_kb']}K",
                            "dir": cfg["default_dir"],
                            "all-proxy": cfg["proxy"],
                        }
                    ],
                )

            apply(settings)
            try:
                save_json(self.path / "config.json", settings)
            except OSError:
                with suppress(Exception):
                    apply(previous)
                raise
        else:
            save_json(self.path / "config.json", settings)
        self.settings = self.engine.settings = settings

    def add(self, spec, browser=False):
        if self.closing:
            raise RuntimeError("正在退出")
        urls = clean_urls(spec["urls"], web_only=browser)
        opts = task_options(self.settings, {**spec, "urls": urls})
        os.makedirs(opts["dir"], exist_ok=True)
        name = opts.get("out") or guess_name(urls[0])
        if browser and name:
            dest = Path(opts["dir"]) / name
            if dest.exists() or any(
                os.path.normcase(m.get("name") or "") == os.path.normcase(name)
                and os.path.normcase(m.get("dir") or "") == os.path.normcase(opts["dir"])
                and m.get("status_cache") != "complete"
                for m in self.meta.values()
            ):
                raise ValueError("保存目录中已有同名任务或文件")
        if browser and not self.engine.is_running():
            raise RuntimeError("内核还未就绪")
        self.engine.ensure_running()
        gid = self.engine.add_download(urls, opts)
        if not gid:
            raise RpcError("内核未返回任务编号")
        self.meta[gid] = dict(
            urls=urls,
            name=name or gid,
            dir=opts["dir"],
            path=os.path.join(opts["dir"], name) if name else "",
            added_ts=time.time(),
            status_cache="waiting",
            split=opts["split"],
            user_agent=opts["user-agent"],
            referer=opts.get("referer", ""),
            proxy=spec.get("proxy") or "",
            total_cache=bounded(spec.get("size"), 0, 0, 2**63 - 1),
            completed_cache=0,
        )
        self.dirty = True
        if browser:
            try:
                self.flush(True)
            except OSError:
                self.engine.remove_from_queue(gid)
                self.meta.pop(gid, None)
                self.dirty = True
                self.flush(True)
                raise
        return gid

    def replace(self, gid, params):
        m = self.meta[gid]
        if m["status_cache"] == "complete":
            raise ValueError("已完成的任务无法换链")
        new_gid, method = self.engine.replace_urls(gid, **params, fallback_meta=m)
        urls = list(params["new_urls"])
        if params.get("keep_old"):
            urls = list(dict.fromkeys(urls + m.get("urls", [])))
        updated = {
            **m,
            "urls": urls,
            "replace_count": m.get("replace_count", 0) + 1,
            "status_cache": "waiting",
        }
        for key in ("user_agent", "referer", "proxy"):
            if params.get(key):
                updated[key] = params[key]
        if not params.get("resume", True):
            updated.update(
                completed_cache=0,
                total_cache=0,
                path="",
                name=guess_name(urls[0]) or new_gid,
                verified_path=False,
            )
        history = m.get("replace_history", []) + [dict(ts=time.time(), urls=urls, method=method)]
        updated["replace_history"] = history[-20:]
        self.meta.pop(gid)
        self.meta[new_gid] = updated
        self.dirty = True
        return new_gid

    def resume(self, gid):
        m = self.meta[gid]
        if m["status_cache"] == "paused":
            self.engine.unpause(gid)
            return gid
        if m["status_cache"] not in ("error", "removed", "stopped", "notlive"):
            return gid
        if not m.get("urls"):
            raise ValueError("该任务需要先更换链接")
        new_gid = self.add({**m, "filename": os.path.basename(m.get("path") or "")})
        self.meta[new_gid].update(m)
        self.meta[new_gid]["status_cache"] = "waiting"
        self.meta.pop(gid)
        self.engine.remove_from_queue(gid)
        return new_gid

    def remove(self, gid, delete_files):
        m = self.meta[gid]
        self.engine.remove_task(gid, delete_files)
        if delete_files and m.get("path") and m.get("verified_path") and m.get("single_file"):
            # A finished historical entry may be absent from aria2 after restart.
            path = Path(m["path"])
            if path.parent.resolve() == Path(m["dir"]).resolve():
                path.unlink(missing_ok=True)
                Path(str(path) + ".aria2").unlink(missing_ok=True)
        self.meta.pop(gid)
        self.dirty = True

    def run_batch(self, action, jobs):
        self.engine.ensure_running()
        result, errors = [], []
        operations = {
            "add": self.add,
            "pause": self.engine.pause,
            "resume": self.resume,
            "replace": self.replace,
            "remove": self.remove,
        }
        for args in jobs:
            if self.closing:
                break
            try:
                result.append(operations[action](*args))
            except Exception as exc:
                name = self.meta.get(args[0], {}).get("name", "") if isinstance(args[0], str) else ""
                errors.append(f"{name} {exc}".strip())
        self.flush(True)
        if result and action in ("remove", "replace", "pause", "resume"):
            self.engine.checkpoint(True)
        return result, errors

    def snapshot(self):
        self.engine.ensure_running()
        live, stat = self.engine.snapshot()
        for gid, st in live.items():
            if st["status"] == "removed":
                continue
            files = st.get("files") or []
            path = (files[0].get("path") if files else "") or ""
            if gid not in self.meta:
                urls = list(dict.fromkeys(u["uri"] for f in files for u in f.get("uris", [])))
                self.meta[gid] = dict(urls=urls, name=os.path.basename(path) or gid, added_ts=time.time())
            m = self.meta[gid]
            patch = dict(
                status_cache=st["status"],
                completed_cache=int(st.get("completedLength", 0)),
                total_cache=int(st.get("totalLength", 0)) or m.get("total_cache", 0),
                dir=st.get("dir") or m.get("dir", ""),
            )
            if path:
                patch.update(
                    name=os.path.basename(path),
                    path=path,
                    single_file=len(files) == 1,
                    verified_path=st["status"] == "complete" or patch["completed_cache"] > 0,
                )
            if any(m.get(k) != v for k, v in patch.items()):
                m.update(patch)
                self.dirty = True
        rows = {}
        for gid, m in reversed(self.meta.items()):
            st = live.get(gid, {})
            if not st and m.get("status_cache") in ("active", "waiting", "paused"):
                m["status_cache"] = "notlive"
                self.dirty = True
            rows[gid] = dict(
                m, gid=gid, speed=int(st.get("downloadSpeed", 0)), error=st.get("errorMessage", "")
            )
        if self.dirty:
            self.engine.checkpoint()
        self.flush()
        tasks = []
        for row in rows.values():
            if len(tasks) == 80:
                break
            total = row.get("total_cache") or 0
            pct = min(100, (row.get("completed_cache") or 0) * 100 / total) if total else 0
            tasks.append(
                dict(
                    gid=row["gid"],
                    name=row.get("name"),
                    status=row.get("status_cache"),
                    progress=100 if row.get("status_cache") == "complete" else round(pct, 1),
                    speed=readable_size(row["speed"]) + "/s" if row["speed"] else "",
                )
            )
        self.summary = dict(
            summary=dict(
                active=int(stat["numActive"]),
                tasks=len(rows),
                download_speed=readable_size(stat["downloadSpeed"]) + "/s",
            ),
            tasks=tasks,
        )
        return rows, stat, self.engine.version

    def stop(self):
        try:
            self.flush(True)
        finally:
            self.engine.stop()
