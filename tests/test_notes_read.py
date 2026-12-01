import unittest
from agent_matrix.sources import notes_read as notes
from agent_matrix.models import MatrixError


class Notes(unittest.TestCase):
    def test_notebook_scope_enforced_for_queries_and_markdown(self):
        book, doc = "20260521090000-aaaaaaa", "20260521090500-bbbbbbb"

        def http(url, *, headers, payload):
            self.assertTrue(url.startswith("http://127.0.0.1:6806/api/"))
            self.assertEqual(headers, {"Authorization": "Token fake"})
            if url.endswith("/lsNotebooks"):
                data = {"notebooks": [{"id": book, "name": "同事"}]}
            elif url.endswith("/sql"):
                self.assertIn("box='" + book + "'", payload["stmt"])
                data = [{"id": doc, "content": "甲"}] if "OFFSET 0" in payload["stmt"] else []
            else:
                self.assertEqual(payload["id"], doc)
                data = {"content": "设计负责人"}
            return {"code": 0, "data": data}

        c = notes.credentials("siyuan", {"token": "fake", "pages": [{"id": book, "kind": "person"}]})
        self.assertEqual(notes.read("siyuan", c, http)[0]["text"], "设计负责人")
        with self.assertRaises(MatrixError):
            notes.read("siyuan", dict(c, selected={doc: "project"}), http)

    def test_yuque_repository_and_single_doc_are_scoped_and_deduplicated(self):
        c = notes.credentials(
            "yuque",
            {
                "token": "fake",
                "pages": [
                    {"id": "https://www.yuque.com/team/book", "kind": "project"},
                    {"id": "team/book/alex", "kind": "person"},
                ],
            },
        )
        urls = []

        def http(url, *, headers):
            self.assertEqual(headers["X-Auth-Token"], "fake")
            self.assertTrue(url.startswith(notes.YUQUE + "team/book/docs"))
            urls.append(url)
            if "offset=" in url:
                data = [] if "offset=1" in url else [{"slug": "alex"}]
            else:
                data = {"id": 1, "title": "Alex", "body": "背景"}
            return {"data": data}

        got = notes.read("yuque", c, http)
        self.assertEqual([(v["kind"], v["text"]) for v in got], [("person", "背景")])
        with self.assertRaises(MatrixError):
            notes.credentials(
                "yuque", {"token": "x", "pages": [{"id": "https://other.example/a/b", "kind": "person"}]}
            )
