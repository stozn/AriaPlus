"""Central validation and aria2 options for all task entry points."""

import os
import re
import secrets
from pathlib import Path
from urllib.parse import unquote, urlsplit

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
VERSION = "1.2.0"


def defaults():
    return dict(
        default_dir=str(Path.home() / "Downloads"),
        split=16,
        max_conn_per_server=16,
        max_active=5,
        min_split_mb=4,
        global_speed_limit_kb=0,
        proxy="",
        user_agent=DEFAULT_UA,
        close_to_tray=True,
        aria2_path="",
        bridge_port=19527,
        bridge_token=secrets.token_hex(16),
    )


def bounded(value, default, minimum, maximum):
    try:
        return min(maximum, max(minimum, int(value)))
    except (ValueError, TypeError, OverflowError):
        return default


def normalize(settings):
    cfg = defaults()
    cfg.update(settings)
    for key, low, high, fallback in (
        ("split", 1, 64, 16),
        ("max_conn_per_server", 1, 16, 16),
        ("max_active", 1, 50, 5),
        ("global_speed_limit_kb", 0, 10**8, 0),
        ("min_split_mb", 1, 1024, 4),
        ("bridge_port", 1024, 65535, 19527),
    ):
        cfg[key] = bounded(cfg[key], fallback, low, high)
    cfg["default_dir"] = cfg["default_dir"] or str(Path.home() / "Downloads")
    cfg["bridge_token"] = (cfg["bridge_token"] or "").strip() or secrets.token_hex(16)
    return cfg


def connection_options(settings, split=None):
    pieces = bounded(split or settings.get("split"), 16, 1, 64)
    per_host = bounded(settings.get("max_conn_per_server"), 16, 1, 16)
    return {
        "split": str(pieces),
        "max-connection-per-server": str(min(per_host, pieces)),
        "min-split-size": f"{bounded(settings.get('min_split_mb'), 4, 1, 1024)}M",
    }


def clean_urls(items, web_only=False):
    if not isinstance(items, (tuple, list)) or not items:
        raise ValueError("请至少输入一个下载链接")
    result = []
    for raw in items:
        if not isinstance(raw, str):
            raise ValueError("链接格式有误")
        url = raw.strip()
        if not url or re.search(r"[\x00-\x1f]", url):
            raise ValueError("下载链接中存在无效字符")
        parsed = urlsplit(url)
        if not web_only and parsed.scheme == "magnet" and parsed.query:
            pass
        elif not parsed.hostname or parsed.scheme not in (
            ("http", "https") if web_only else ("http", "https", "ftp")
        ):
            raise ValueError("请输入有效的下载链接")
        elif parsed.port == 0:
            raise ValueError("链接端口无效")
        result.append(url)
    return list(dict.fromkeys(result))


def safe_name(name):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    if re.match(r"^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", name, re.I):
        name = "_" + name
    if len(name) > 216:
        suffix = Path(name).suffix[:20]
        name = name[: 216 - len(suffix)] + suffix
    return name


def guess_name(url):
    return safe_name(unquote(urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1]))


def origin(url):
    parts = urlsplit(url)
    return parts.scheme, parts.hostname, parts.port or {"https": 443, "http": 80, "ftp": 21}.get(parts.scheme)


def task_options(settings, spec):
    opts = connection_options(settings, spec.get("split"))
    opts.update(
        {
            "dir": os.path.abspath(spec.get("dir") or settings["default_dir"]),
            "continue": "true",
            "allow-overwrite": "false",
            "auto-file-renaming": "false",
            "user-agent": spec.get("user_agent") or settings.get("user_agent") or DEFAULT_UA,
        }
    )
    if spec.get("filename"):
        opts["out"] = safe_name(spec["filename"])
        if not opts["out"]:
            raise ValueError("请使用有效的文件名")
    if spec.get("referer"):
        opts["referer"] = spec["referer"]
    if spec.get("cookie"):
        if len({origin(url) for url in spec["urls"]}) > 1:
            raise ValueError("使用 Cookie 时请只选择同一站点的镜像")
        opts["header"] = ["Cookie: " + spec["cookie"]]
    if spec.get("proxy"):
        opts["all-proxy"] = spec["proxy"]
    return opts
