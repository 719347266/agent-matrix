from contextlib import closing
from datetime import datetime
import base64
import hashlib
import hmac
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, mock
from urllib.parse import urlsplit, parse_qs
from zipfile import ZipFile

from agent_matrix import context_sources, memories, meeting_watch
from agent_matrix.models import MatrixError
from agent_matrix.state import State
from agent_matrix.sources import tencent_exports as exports, tencent_records as enterprise
from agent_matrix.timeutil import TZ


class TencentMeeting(TestCase):
    def test_folder_new_export_full_original_shared_queue_and_late_transcript(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "选择的文件夹"
            folder.mkdir()
            head = "会议主题：周会\n会议号：123 456 789\n会议时间：2026-12-01 09:30\n参会人员：阿明、阿成\n"
            (folder / "周会-会议纪要.txt").write_text(head + "纪要正文", encoding="utf-8")
            with mock.patch("agent_matrix.cloudaccount.meeting_allow", return_value=True):
                context_sources._publish(root, "test", exports.KIND, exports.scan(folder))
                text = head + ("有依据的原话。\n" * 1000) + "最后一句"
                (folder / "周会-逐字稿.txt").write_text(text, encoding="utf-8")
                for _ in range(2):
                    context_sources._publish(root, "test", exports.KIND, exports.scan(folder))
            with closing(State(root / "state/state.db")) as state:
                queue = meeting_watch.MeetingQueue(state)
                entries = queue.list()
                self.assertEqual(len(entries), 1)
                meta = entries[0]["metadata"]
                self.assertEqual(meta["original_kind"], "逐字稿")
                self.assertEqual(meta["attendees"], ["阿明", "阿成"])
                self.assertEqual(meta["topic"], "周会")
                out = meeting_watch.prepare(
                    SimpleNamespace(transcripts_to_llm_allowed=True, llm_backend="cindy_current"),
                    SimpleNamespace(root=root),
                    queue,
                    entries[0]["meeting_id"],
                )
                self.assertEqual(Path(out["transcript_path"]).read_text(encoding="utf8").strip(), text)
            records = memories.source_page(root, "test", "matters")["rows"]
            self.assertEqual(len(records), 1)
            self.assertNotIn("original", records[0])
            self.assertLessEqual(len(records[0]["text"]), 4000)
            self.assertEqual(memories.source_page(root, "other", "matters")["rows"], [])

    def test_export_formats_srt_docx_markdown_symlink_and_recurring_meeting(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "allowed"
            folder.mkdir()
            for date in ("2026-11-30", "2026-12-01"):
                path = folder / date
                path.mkdir()
                (path / "周会-逐字稿.srt").write_text(
                    "1\n00:00:01,500 --> 00:00:02,000\n一句原话\n", encoding="utf8"
                )
            doc = folder / "季度复盘.docx"
            with ZipFile(doc, "w") as z:
                z.writestr(
                    "word/document.xml",
                    '<w:document xmlns:w="'
                    + exports.WORD[1:-1]
                    + '"><w:p><w:r><w:t>参会人：甲、乙</w:t></w:r></w:p></w:document>',
                )
            (folder / "碰面.md").write_text("## 逐字稿\n逐字原文", encoding="utf8")
            external = Path(tmp) / "private.txt"
            external.write_text("不要读取", encoding="utf8")
            try:
                (folder / "outside.txt").symlink_to(external)
            except OSError:
                pass
            found = exports.scan(folder)
            self.assertEqual(len(found), 4)
            self.assertNotIn("不要读取", str(found))
            self.assertEqual(sum(r["quality"] == "逐字稿" for r in found), 3)

    def test_pdf_with_and_without_text_layer(self):
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "逐字稿.pdf"
            writer = PdfWriter()
            page = writer.add_blank_page(width=320, height=100)
            writer.write(path)
            with self.assertRaisesRegex(MatrixError, "文字层"):
                exports.text_of(path)
            font = DictionaryObject(
                {
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject("/Helvetica"),
                }
            )
            page[NameObject("/Resources")] = DictionaryObject(
                {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
            )
            stream = DecodedStreamObject()
            stream.set_data(b"BT /F1 12 Tf 10 50 Td (Original meeting transcript) Tj ET")
            page[NameObject("/Contents")] = writer._add_object(stream)
            writer.write(path)
            self.assertIn("Original meeting transcript", exports.text_of(path))

    def test_enterprise_signed_gets_only_attended_occurrence_and_fallback(self):
        now = datetime(2026, 12, 1, 12, tzinfo=TZ)
        t = int(now.timestamp()) - 3600
        c = {"app_id": "a", "secret_id": "ak", "secret_key": "test-key", "user": "u", "sdk_id": "s"}
        calls = []

        def http(url, *, headers):
            u = urlsplit(url)
            self.assertEqual(u.hostname, "api.meeting.qq.com")
            q = parse_qs(u.query)
            calls.append(u.path)
            base = (
                "GET\nX-TC-Key=ak&X-TC-Nonce="
                + headers["X-TC-Nonce"]
                + "&X-TC-Timestamp="
                + headers["X-TC-Timestamp"]
                + "\n"
                + u.path
                + "?"
                + u.query
                + "\n"
            )
            digest = hmac.new(b"test-key", base.encode(), hashlib.sha256).hexdigest().encode()
            self.assertEqual(headers["X-TC-Signature"], base64.b64encode(digest).decode())
            if "/history/" in u.path:
                return {
                    "total_page": 1,
                    "meeting_info_list": [
                        {
                            "meeting_id": "m",
                            "subject": "月会",
                            "start_time": t,
                            "end_time": t + 300,
                            "sub_meeting_id": "sub",
                        }
                    ],
                }
            if u.path == "/v1/records":
                rec = {
                    "meeting_id": "m",
                    "state": 3,
                    "media_start_time": (t + 10) * 1000,
                    "record_files": [{"record_file_id": "f1"}, {"record_file_id": "f2"}],
                }
                return {
                    "total_page": 1,
                    "record_meetings": [
                        rec,
                        {**rec, "meeting_id": "not-attended"},
                        {**rec, "media_start_time": (t - 200) * 1000},
                    ],
                }
            if u.path.endswith("/transcripts/details"):
                self.assertEqual(q["meeting_id"], ["m"])
                self.assertEqual(headers["STS-Token"], "test-ticket")
                par = {"speaker_info": {"username": "甲"}, "sentences": [{"words": [{"text": "确切原话。"}]}]}
                return {"minutes": {"paragraphs": [par] if q["record_file_id"] == ["f1"] else []}, "more": False}
            if "/smart/minutes/" in u.path:
                return {"meeting_minute": {"minute": "纪要原文"}}
            self.assertEqual(u.path, "/v1/meetings/m/participants")
            self.assertEqual(q["sub_meeting_id"], ["sub"])
            return {"participants": [{"user_name": base64.b64encode("乙".encode()).decode()}]}

        with TemporaryDirectory() as tmp:
            ticket = Path(tmp) / "ticket"
            ticket.write_text("test-ticket", encoding="utf8")
            out = enterprise.read({**c, "ticket_file": str(ticket)}, http, now)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["original"], "甲：确切原话。\n\n纪要原文")
        self.assertEqual(out[0]["metadata"]["attendees"], ["乙"])
        self.assertEqual(calls.count("/v1/records/transcripts/details"), 2)
        with self.assertRaises(MatrixError):
            enterprise.words({"more": True})
        with self.assertRaises(MatrixError):
            enterprise.words({"minutes": {"is_transcripts_complete": False}})
        with self.assertRaises(MatrixError):
            enterprise.words({"minutes": {"no_permission_ranges": [{"start_time": 1100, "end_time": 1400}]}})
