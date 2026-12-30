"""Central validation and aria2 options for all task entry points."""

import os
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
VERSION = "1.5.1"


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
        auto_connections=True,
        browser_enabled=True,
        check_app_updates=True,
    )


def bounded(value, default, minimum, maximum):
    try:
        return min(maximum, max(minimum, int(value)))
    except (ValueError, TypeError, OverflowError):
        return default


def normalize(settings):
    cfg = defaults()
    # Preserve explicitly tuned connection values when migrating older profiles.
    if "auto_connections" not in settings:
        cfg["auto_connections"] = all(
            settings.get(k, cfg[k]) == cfg[k] for k in ("split", "max_conn_per_server", "min_split_mb")
        )
    cfg.update(settings)
    for key in ("aria2_path", "bridge_port", "bridge_token"):
        cfg.pop(key, None)
    for key, low, high, fallback in (
        ("split", 1, 64, 16),
        ("max_conn_per_server", 1, 16, 16),
        ("max_active", 1, 50, 5),
        ("global_speed_limit_kb", 0, 10**8, 0),
        ("min_split_mb", 1, 1024, 4),
    ):
        cfg[key] = bounded(cfg[key], fallback, low, high)
    cfg["default_dir"] = cfg["default_dir"] or str(Path.home() / "Downloads")
    cfg["auto_connections"] = cfg["auto_connections"] is True
    cfg["browser_enabled"] = cfg["browser_enabled"] is True
    cfg["check_app_updates"] = cfg["check_app_updates"] is True
    return cfg


def auto_profile(size=0):
    """Connection ceilings and minimum range (MiB), without an extra HEAD request."""
    size = bounded(size, 0, 0, 2**63 - 1)
    if not size:
        return 8, 8, 4
    if size < 8 << 20:
        return 1, 1, 4
    if size < 32 << 20:
        return 4, 4, 2
    if size < 256 << 20:
        return 8, 8, 4
    return 16, 16, (8 if size < 1024 << 20 else 16)


def connection_options(settings, split=None, size=0):
    if settings.get("auto_connections") and not split:
        pieces, per_host, minimum = auto_profile(size)
    else:
        minimum = bounded(settings.get("min_split_mb"), 4, 1, 1024)
        pieces = bounded(split or settings.get("split"), 16, 1, 64)
        per_host = bounded(settings.get("max_conn_per_server"), 16, 1, 16)
    return {
        "split": str(pieces),
        "max-connection-per-server": str(min(per_host, pieces)),
        "min-split-size": f"{minimum}M",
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
    profile = (
        settings
        if "auto_connections" not in spec
        else dict(settings, auto_connections=spec["auto_connections"])
    )
    opts = connection_options(profile, spec.get("split"), spec.get("size"))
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
