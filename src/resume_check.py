"""Check replacement HTTP representations against completed aria2 ranges before changing a job."""

import http.client
import re
import struct
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from options import origin

BLOCK = 16 * 1024
WINDOW = 64 * 1024
SAMPLES = 5
NO_PROOF = "无法确认已下载的内容，已保留原任务。可取消勾选续传，另存为新文件。"
NO_RANGE = "新链接未返回有效的分段数据，已取消续传。可另存为新文件。"


def regions(bitmap, unit, length, base=0):
    """Yield only completed byte spans, excluding preallocated holes and padding bits."""
    if unit <= 0 or length <= 0 or len(bitmap) != (length + unit * 8 - 1) // (unit * 8):
        raise ValueError(NO_PROOF)
    start = None
    for i, byte in enumerate(bitmap):
        if (byte == 255 and start is not None) or (byte == 0 and start is None):
            continue
        for bit in range(8):
            offset = (i * 8 + bit) * unit
            if offset >= length:
                break
            if byte & (128 >> bit):
                if start is None:
                    start = offset
            elif start is not None:
                yield base + start, base + offset
                start = None
    if start is not None:
        yield base + start, base + length


def control_regions(control):
    # aria2 v1 HTTP control file, network byte order. In-flight pieces have 16 KiB blocks.
    # https://aria2.github.io/manual/en/html/technical-notes.html
    with control.open("rb") as stream:

        def read(size):
            if size > 4 * 1024 * 1024:
                raise ValueError(NO_PROOF)
            data = stream.read(size)
            if len(data) != size:
                raise ValueError(NO_PROOF)
            return data

        ver, flags, info, piece, total, _, size = struct.unpack(">HIIIQQI", read(34))
        if ver != 1 or flags or info or not piece or not total:
            raise ValueError(NO_PROOF)
        spans = bounded_spans(regions(read(size), piece, total))
        (count,) = struct.unpack(">I", read(4))
        if count > 1024:
            raise ValueError(NO_PROOF)
        for _ in range(count):
            index, length, size = struct.unpack(">III", read(12))
            start = index * piece
            if length != min(piece, total - start):
                raise ValueError(NO_PROOF)
            spans.extend(bounded_spans(regions(read(size), BLOCK, length, start)))
            if len(spans) > 4096:
                raise ValueError(NO_PROOF)
        if stream.read(1):
            raise ValueError(NO_PROOF)
    return total, sorted(spans)


def bounded_spans(iterator):
    result = []
    for span in iterator:
        if len(result) >= 4096:
            raise ValueError(NO_PROOF)
        result.append(span)
    return result


def windows(spans):
    """Spread probes across downloaded bytes, including the first and last known bytes."""
    length = sum(end - start for start, end in spans)
    if not length:
        raise ValueError(NO_PROOF)
    if len(spans) <= SAMPLES and all(end - start <= WINDOW for start, end in spans):
        return spans
    result = []
    for i in range(SAMPLES):
        offset = (length - 1) * i // (SAMPLES - 1)
        for start, end in spans:
            if offset < end - start:
                pos = max(start, min(start + offset - WINDOW // 2, end - WINDOW))
                span = (pos, min(end, pos + WINDOW))
                if span not in result:
                    result.append(span)
                break
            offset -= end - start
    return result


def local_samples(path, status, meta):
    total = int(status.get("totalLength") or 0) or int(meta.get("total_cache") or 0)
    try:
        path = Path(path)
        if status["status"] == "active":
            bitmap = bytes.fromhex(status.get("bitfield", ""))
            spans = bounded_spans(regions(bitmap, int(status.get("pieceLength", 0)), total))
        else:
            saved_total, spans = control_regions(Path(str(path) + ".aria2"))
            if total and saved_total != total:
                raise ValueError(NO_PROOF)
            total = saved_total
        samples = []
        with path.open("rb") as stream:
            for start, end in windows(spans):
                stream.seek(start)
                data = stream.read(end - start)
                if len(data) != end - start:
                    raise ValueError(NO_PROOF)
                samples.append((start, data))
        return total, samples
    except (TypeError, OSError, OverflowError, ValueError) as exc:
        raise ValueError(NO_PROOF) from exc


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme not in ("http", "https"):
            raise ValueError(NO_RANGE)
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected and origin(req.full_url) != origin(newurl):
            for name in ("Cookie", "Authorization", "Referer"):
                redirected.remove_header(name)
        return redirected


def check_size(total, remote):
    if remote != total:
        raise ValueError(f"文件大小不一致，已阻止续传。\n原文件 {total:,} 字节\n新链接 {remote:,} 字节")


def verify(urls, total, samples, opts):
    if not total or not samples:
        raise ValueError(NO_PROOF)
    proxy = opts.get("all-proxy")
    proxies = {"http": proxy, "https": proxy} if proxy else {}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler(proxies), SafeRedirect())
    headers = {"User-Agent": opts.get("user-agent") or "AriaPlus", "Accept-Encoding": "identity"}
    if opts.get("referer"):
        headers["Referer"] = opts["referer"]
    for header in opts.get("header", []):
        name, _, value = header.partition(":")
        if name.lower() in ("cookie", "authorization"):
            headers[name] = value.strip()
    deadline = time.monotonic() + 30
    for url in urls:
        if urlsplit(url).scheme not in ("http", "https"):
            raise ValueError("校验续传仅支持 HTTP 和 HTTPS 链接。可取消勾选续传，另存为新文件。")
        etag = None
        for start, expected in samples:
            end = start + len(expected) - 1
            req = urllib.request.Request(url, headers=headers)
            req.add_header("Range", f"bytes={start}-{end}")
            if etag:
                req.add_header("If-Range", etag)
            try:
                timeout = min(8, deadline - time.monotonic())
                if timeout <= 0:
                    raise TimeoutError()
                with opener.open(req, timeout=timeout) as response:
                    info = response.headers
                    match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", info.get("Content-Range", ""), re.I)
                    if info.get("Content-Encoding", "identity").lower() != "identity":
                        raise ValueError(NO_RANGE)
                    # Content-Length on a 206 response is the slice size, never the file size.
                    if response.status == 200 and info.get("Content-Length", "").isdigit():
                        check_size(total, int(info["Content-Length"]))
                    if response.status != 206 or not match:
                        raise ValueError(NO_RANGE)
                    check_size(total, int(match[3]))
                    if (int(match[1]), int(match[2])) != (start, end):
                        raise ValueError(NO_RANGE)
                    if "Content-Length" in info and info["Content-Length"] != str(len(expected)):
                        raise ValueError(NO_RANGE)
                    current = info.get("ETag", "")
                    if etag and current and current != etag:
                        raise ValueError("校验期间远端文件发生变化，已阻止续传。")
                    if current.startswith('"'):
                        etag = current
                    if response.read(len(expected)) != expected:
                        raise ValueError("新链接的文件内容与已下载部分不一致，已阻止续传。")
            except urllib.error.HTTPError as exc:
                with exc:
                    if exc.code == 416:
                        match = re.fullmatch(r"bytes \*/(\d+)", exc.headers.get("Content-Range", ""), re.I)
                        if match:
                            check_size(total, int(match[1]))
                    raise ValueError(f"新链接校验失败（HTTP {exc.code}），已保留原任务。") from exc
            except (OSError, http.client.HTTPException, UnicodeError) as exc:
                raise ValueError("无法连接新地址进行校验，已保留原任务。请检查网络或登录信息。") from exc
