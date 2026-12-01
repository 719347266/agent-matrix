"""The owner's own documents come from wherever they keep them, not only Feishu: services connected in 数据接入, the
ones not connected yet say so, and files on this computer count only when they name the owner as author."""
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
import zipfile

from agent_matrix import owndocs

BODY = "Background: buyers ask for a quote within a day. Goal: send it in an hour. " * 8
QUERIES = {"需求文档": ["需求", "PRD"], "方案": ["方案", "proposal"], "报价单": ["报价", "quote"]}


def office(path, kind, author, text=BODY, created="2025-03-01T08:00:00Z"):
    core = (f'<cp:coreProperties><dc:creator>{author}</dc:creator><cp:lastModifiedBy>{author}</cp:lastModifiedBy>'
            f'<dcterms:created>{created}</dcterms:created></cp:coreProperties>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("docProps/core.xml", core)
        if kind == "docx":
            z.writestr("word/document.xml", f"<w:document><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:document>")
        elif kind == "pptx":
            z.writestr("ppt/slides/slide1.xml", f"<p:sld><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:sld>")
            z.writestr("ppt/slides/slide2.xml", "<p:sld><a:p><a:r><a:t>Next steps</a:t></a:r></a:p></p:sld>")
        else:
            z.writestr("xl/sharedStrings.xml", f"<sst><si><t>{text}</t></si></sst>")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.root = Path(self.tmp.name) / "data"
        (self.root / "state").mkdir(parents=True)
        (self.home / "Documents").mkdir(parents=True)
        (self.home / "Desktop").mkdir()
        self.config = SimpleNamespace(owner_name="Dana Lee", owner_aliases=["dana"], owner_open_id="")
        self.saved = dict(owndocs.PROVIDERS)

    def tearDown(self):
        owndocs.PROVIDERS.clear()
        owndocs.PROVIDERS.update(self.saved)
        self.tmp.cleanup()

    def docs(self, consent=("folders",), **kw):
        status = {}
        got = owndocs.documents(self.root, self.config, consent, queries=QUERIES, made=(set(), set()), home=self.home,
                                before_ai="2025-06-01", status=status, **kw)
        return got, status


class Places(Base):
    def test_a_service_with_no_reader_says_so_and_a_connected_one_plugs_in(self):
        _, status = self.docs(consent=())
        self.assertEqual(status["google"], "未接入（Google 文档）")
        self.assertEqual(status["microsoft"], "未接入（Microsoft 365）")
        self.assertEqual(status["local"], "未授权读本机文件")
        owndocs.PROVIDERS["google"] = lambda ask: [{"type": "doc", "title": "Acme quote v2", "url": "https://docs.google.com/d/1",
                                                     "path": "", "token": "g1", "at": "2025-02-01", "updated": "2025-02-02",
                                                     "kind": ask.kind("Acme quote v2"), "era": ask.era("2025-02-01"),
                                                     "text": BODY, "images": 0}]
        got, status = self.docs(consent=())
        self.assertEqual([(d["source"], d["kind"], d["era"]) for d in got], [("google", "报价单", "用 AI 之前")])
        self.assertEqual(status["google"], "1 份")

    def test_feishu_goes_through_the_existing_reader(self):
        calls = []

        def feishu(root, client, owner, **kw):
            calls.append((owner, sorted(kw)))
            return [{"type": "doc", "title": "x｜需求", "token": "T" * 20, "kind": "需求文档", "text": BODY}]

        got, status = self.docs(consent=("feishu",), feishu=feishu)
        self.assertEqual(calls, [], "no Feishu connection: not asked")
        self.assertEqual(status["feishu"], "未接入")
        self.config.owner_open_id = "ou_me"
        got, _ = self.docs(consent=("feishu",), feishu=feishu, client=object())
        self.assertEqual(calls, [("ou_me", ["before_ai", "first_ai_day", "made", "queries"])])
        self.assertEqual(got[0]["source"], "feishu")

    def test_pages_read_in_from_a_connected_service_count_and_the_ais_do_not(self):
        from agent_matrix import memories   # written the way 数据接入 writes what it synced
        memories.replace_source(self.root, "me", "notion_pages", [
            {"id": rid, "kind": "project", "name": name, "text": BODY, "url": f"https://notion.so/{rid}", "refs": []}
            for rid, name in (("n1", "Onboarding PRD"), ("n2", "撰写：AI 写的需求"), ("n3", "Team lunch"))])
        got, status = self.docs(consent=(), judge=lambda title, token, created: title.startswith("撰写"))
        self.assertEqual([(d["source"], d["title"], d["kind"]) for d in got], [("notion", "Onboarding PRD", "需求文档")])
        self.assertEqual(status["yuque"], "未接入（语雀）")


class LocalFiles(Base):
    def test_only_files_that_name_the_owner_as_author_count(self):
        docs = self.home / "Documents"
        office(docs / "Acme Proposal.docx", "docx", "Dana Lee")
        office(docs / "Pricing quote deck.pptx", "pptx", "dana")
        office(docs / "报价 明细.xlsx", "xlsx", "Dana Lee")
        office(docs / "Vendor proposal.docx", "docx", "Someone Else")   # sent to the owner, not theirs
        (docs / "reports").mkdir()
        office(docs / "reports/Proposal draft.docx", "docx", "Dana Lee")   # where AIs write their reports
        office(docs / "proposal token list.docx", "docx", "Dana Lee")   # sensitive by name
        (self.home / ".agent-matrix").mkdir()
        (docs / "Launch PRD.md").write_text(f"---\nauthor: Dana Lee\ndate: 2026-02-01\n---\n{BODY}", encoding="utf-8")
        (docs / "Old PRD notes.md").write_text(BODY, encoding="utf-8")   # no author: not clearly theirs
        (docs / "Holiday photos.docx").write_bytes(b"")   # names no kind
        with mock.patch.object(owndocs, "spotlight_authors", lambda p: []):
            got, status = self.docs()
        titles = {d["title"]: d for d in got}
        self.assertEqual(set(titles), {"Acme Proposal", "Pricing quote deck", "报价 明细", "Launch PRD"})
        self.assertEqual(titles["Acme Proposal"]["kind"], "方案")
        self.assertEqual(titles["Pricing quote deck"]["kind"], "报价单")
        self.assertIn("Next steps", titles["Pricing quote deck"]["text"], "every slide")
        self.assertEqual((titles["Acme Proposal"]["at"], titles["Acme Proposal"]["era"]), ("2025-03-01", "用 AI 之前"))
        self.assertEqual((titles["Launch PRD"]["at"], titles["Launch PRD"]["era"]), ("2026-02-01", "用 AI 之后"))
        self.assertTrue(all(d["type"] == "file" and d["source"] == "local" for d in got))
        self.assertEqual(status["local"], "4 份")

    def test_a_file_with_no_author_inside_counts_when_spotlight_names_the_owner(self):
        office(self.home / "Desktop/Partner PRD.docx", "docx", "")
        with mock.patch.object(owndocs, "spotlight_authors", lambda p: ["Dana Lee"]):
            got, _ = self.docs()
        self.assertEqual([d["title"] for d in got], ["Partner PRD"])

    def test_a_project_folder_the_owner_allowed_is_read_and_others_are_not(self):
        project = Path(self.tmp.name) / "work/acme"
        project.mkdir(parents=True)
        office(project / "Acme PRD.docx", "docx", "Dana Lee")
        with mock.patch.object(owndocs, "spotlight_authors", lambda p: []):
            self.assertEqual(self.docs(consent=())[0], [])
            got, _ = self.docs(consent=(f"project:{project}",))
        self.assertEqual([d["title"] for d in got], ["Acme PRD"])

    def test_a_pdf_is_read_when_a_reader_is_installed(self):
        try:
            from pypdf import PdfWriter
        except ImportError:
            self.skipTest("pypdf is not installed: PDFs give no text, so they are left out")
        writer = PdfWriter()
        writer.add_blank_page(width=200, height=200)
        writer.add_metadata({"/Author": "Dana Lee", "/CreationDate": "D:20250105120000"})
        path = self.home / "Documents/Partner proposal.pdf"
        with open(path, "wb") as fh:
            writer.write(fh)
        authors, created, text = owndocs.pdf(path)
        self.assertEqual((authors, created), (["Dana Lee"], "2025-01-05"))
        with mock.patch.object(owndocs, "spotlight_authors", lambda p: []):
            self.assertEqual(self.docs()[0], [], "a PDF with no text to learn from is left out")


class Collect(Base):
    def test_the_extraction_takes_its_documents_from_every_place(self):
        from agent_matrix import habits
        owndocs.PROVIDERS.clear()
        owndocs.PROVIDERS["notion"] = lambda ask: [{"type": "doc", "title": "Onboarding PRD", "url": "https://notion.so/n1",
                                                     "path": "", "token": "n1", "at": "2025-01-05", "updated": "", "kind": "需求文档",
                                                     "era": "用 AI 之前", "text": BODY, "images": 0}]
        with mock.patch.object(habits, "ai_chats", lambda *a, **k: []), mock.patch.object(habits, "ai_material", lambda *a, **k: []), \
                mock.patch.object(habits, "meetings", lambda *a, **k: []), mock.patch.object(habits, "feedback", lambda *a, **k: []):
            index = habits.collect(self.root, self.config, self.root / "run", consent=(), home=self.home)
        self.assertEqual([(v["type"], v["title"], v["source"]) for v in index.values()], [("doc", "Onboarding PRD", "notion")])
        self.assertIn("Background", (self.root / "run/素材/D1.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
