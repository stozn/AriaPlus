import io
import struct
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import Mock, patch

import resume_check as check
from engine import AriaEngine
from options import defaults
from service import Downloads

URL = "https://mirror.example/file"
OLD = "https://old.example/file"
DATA = b"abcd"


def reply(data=DATA, size=99, start=0, status=206):
    response = io.BytesIO(data)
    response.status = status
    response.headers = {"Content-Length": str(len(data))}
    if status == 206:
        response.headers["Content-Range"] = f"bytes {start}-{start + len(data) - 1}/{size}"
    return response


class ResumeCheckTests(unittest.TestCase):
    def test_total_checked_before_reading_payload(self):
        for response in [reply(size=100), reply(size=98), reply(status=200)]:
            with patch("resume_check.urllib.request.build_opener") as build:
                build.return_value.open.return_value = response
                with patch.object(response, "read", wraps=response.read) as read:
                    with self.assertRaisesRegex(ValueError, "文件大小不一致"):
                        check.verify([URL], 99, [(0, DATA)], {})
                    read.assert_not_called()
        with patch("resume_check.urllib.request.build_opener") as build:
            build.return_value.open.side_effect = urllib.error.HTTPError(
                URL, 416, "out of range", {"Content-Range": "bytes */3"}, io.BytesIO()
            )
            with self.assertRaisesRegex(ValueError, "文件大小不一致"):
                check.verify([URL], 99, [(90, DATA)], {})

    def test_fail_closed_on_ignored_range_or_wrong_offset(self):
        for response in [reply(status=200), reply(start=1), reply(size="*")]:
            with patch("resume_check.urllib.request.build_opener") as build:
                build.return_value.open.return_value = response
                with self.assertRaises(ValueError):
                    check.verify([URL], 4 if response.status == 200 else 99, [(0, DATA)], {})

    def test_every_mirror_must_match_including_later_samples(self):
        with patch("resume_check.urllib.request.build_opener") as build:
            request = build.return_value.open
            request.side_effect = [reply(), reply(start=70), reply(), reply(data=b"oops", start=70)]
            with self.assertRaisesRegex(ValueError, "内容"):
                check.verify([URL, OLD], 99, [(0, DATA), (70, DATA)], {})
            self.assertEqual(request.call_count, 4)
            self.assertEqual(request.call_args.args[0].get_header("Range"), "bytes=70-73")

    def test_inflight_blocks_skip_preallocated_holes_and_truncated_control(self):
        with tempfile.TemporaryDirectory() as folder:
            payload = Path(folder) / "partial"
            payload.write_bytes(b"\0" * check.BLOCK + b"x" * check.BLOCK + b"\0" * check.BLOCK)
            total = payload.stat().st_size
            control = payload.with_suffix(".aria2")
            header = struct.pack(">HIIIQQI", 1, 0, 0, total, total, 0, 1) + b"\0"
            record = struct.pack(">IIII", 1, 0, total, 1) + b"\x40"
            control.write_bytes(header + record)
            state = dict(status="notlive")
            size, samples = check.local_samples(payload, state, {})
            self.assertEqual(size, total)
            self.assertEqual(samples, [(check.BLOCK, b"x" * check.BLOCK)])
            control.write_bytes(header + record[:-1])
            with self.assertRaises(ValueError):
                check.local_samples(payload, state, {})

    def test_rejected_batch_entry_keeps_links_task_and_partial_file(self):
        with tempfile.TemporaryDirectory() as folder:
            service = Downloads(folder, defaults())
            payload = Path(folder) / "a.bin"
            payload.write_bytes(DATA * 2)
            engine = service.engine
            engine.ensure_running = Mock()
            engine.get_option = Mock(return_value={})
            engine.tell_status = Mock(
                return_value=dict(
                    status="active",
                    bitfield="80",
                    pieceLength="4",
                    totalLength="8",
                    completedLength="4",
                    files=[{"path": str(payload), "index": "1"}],
                )
            )
            engine.rpc = Mock()
            service.meta["g"] = dict(status_cache="active", name="a.bin", urls=[OLD])
            with patch("resume_check.urllib.request.build_opener") as build:
                build.return_value.open.return_value = reply(size=9)
                result, errors = service.run_batch("replace", [("g", dict(new_urls=[URL]))])
            self.assertFalse(result)
            self.assertIn("大小不一致", errors[0])
            engine.rpc.assert_not_called()
            self.assertEqual(service.meta["g"]["urls"], [OLD])
            self.assertEqual(payload.read_bytes(), DATA * 2)

    def test_no_proof_blocks_resume_but_explicit_restart_is_separate(self):
        with tempfile.TemporaryDirectory() as folder:
            engine = AriaEngine(folder, defaults())
            path = Path(folder) / "old.bin"
            path.write_bytes(DATA)
            engine.tell_status = Mock(return_value=dict(status="paused", files=[{"path": str(path)}]))
            engine.get_option = Mock(return_value={})
            engine.remove_from_queue = Mock()
            engine.add_download = Mock(return_value="new")
            with self.assertRaises(ValueError):
                engine.replace_urls("old", [URL])
            with self.assertRaises(ValueError):
                engine.replace_urls("old", [URL], keep_old=True, resume=False)
            engine.remove_from_queue.assert_not_called()
            engine.add_download.assert_not_called()
            engine.replace_urls("old", [URL], resume=False)
            opts = engine.add_download.call_args.args[1]
            self.assertEqual(opts["continue"], "false")
            self.assertIn(".restart-", opts["out"])
            self.assertEqual(path.read_bytes(), DATA)
