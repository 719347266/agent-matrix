import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from agent_matrix.models import MatrixError
from agent_matrix.sources.context_readers import read

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


class ProviderContracts(unittest.TestCase):
    def test_source_names_shown_to_the_owner(self):
        from agent_matrix.sources.context_readers import LABELS
        self.assertEqual(LABELS["microsoft_workspace"], "Microsoft 365", "Microsoft's product goes by its current name")
        self.assertEqual(LABELS["google_workspace"], "Google Workspace")

    def test_google_and_graph_read_calendar_contacts_and_follow_pages(self):
        def get(url, *, headers):
            self.assertEqual(headers["Authorization"], "Bearer test")
            p = urlsplit(url)
            if "calendar" in p.path.lower():
                if p.hostname == "graph.microsoft.com":
                    return {
                        "value": [
                            {
                                "id": "m",
                                "subject": "Review",
                                "start": {"dateTime": "2026-12-01T10:00:00"},
                                "end": {"dateTime": "2026-12-01T11:00:00"},
                            }
                        ]
                    }
                return {
                    "items": [
                        {
                            "id": "g",
                            "summary": "Review",
                            "start": {"date": "2026-12-01"},
                            "end": {"date": "2026-12-02"},
                        }
                    ]
                }
            if p.hostname == "graph.microsoft.com":
                return (
                    {"value": [{"id": "2", "displayName": "Alex"}]}
                    if "next" in p.query
                    else {"value": [], "@odata.nextLink": url + "&next=1"}
                )
            return (
                {"connections": [{"resourceName": "people/2", "names": [{"displayName": "Alex"}]}]}
                if "pageToken" in p.query
                else {"nextPageToken": "more"}
            )

        for source in ("google_workspace", "microsoft_workspace"):
            with self.subTest(source=source):
                result = read(source, {"access_token": "test"}, get_json=get, now=NOW)
                self.assertEqual([r["name"] for r in result], ["Review", "Alex"])

    def test_refuses_off_origin_pagination_before_forwarding_token(self):
        seen = []

        def get(url, **kw):
            seen.append(url)
            return {"value": [], "@odata.nextLink": "https://example.org/next"}

        with self.assertRaises(MatrixError):
            read("microsoft_workspace", {"access_token": "test"}, get_json=get)
        self.assertEqual(len(seen), 1)

    def test_crm_contracts_and_china_host(self):
        for kind in ("salesforce", "hubspot", "zoho"):
            seen = []

            def get(url, *, headers):
                u = urlsplit(url)
                seen.append(url)
                if kind == "salesforce":
                    sql = parse_qs(u.query)["q"][0]
                    self.assertTrue(sql.startswith("SELECT "))
                    obj = sql.split(" FROM ")[1].split()[0]
                    return {"records": [{"Id": obj, "Name": "Acme", "AccountId": "A", "WhoId": "C"}], "done": True}
                if kind == "zoho":
                    self.assertEqual(u.hostname, "www.zohoapis.com.cn")
                    self.assertEqual(headers["Authorization"], "Zoho-oauthtoken test")
                    return {
                        "data": [
                            {"id": "1", "Full_Name": "Alex", "Who_Id": {"id": "C"}, "Modified_Time": "2026-11-30"}
                        ],
                        "info": {"more_records": False},
                    }
                return {
                    "results": [
                        {
                            "id": "1",
                            "properties": {
                                "firstname": "Alex",
                                "name": "Acme",
                                "hs_timestamp": "2026-11-30T00:00:00Z",
                            },
                            "associations": {"contacts": {"results": [{"id": "C"}]}},
                        }
                    ]
                }

            with self.subTest(kind=kind):
                rows = read(
                    kind,
                    {"instance": "https://sample.my.salesforce.com", "dc": "cn", "access_token": "test"},
                    get_json=get,
                    now=NOW,
                )
                self.assertEqual(set(r["kind"] for r in rows), {"person", "company", "deal", "activity"})
                self.assertIn("person:C", next(r for r in rows if r["kind"] == "activity")["refs"])

    def test_explicit_notion_page_and_nested_blocks_only(self):
        pid = "545d0ddc-eb24-4047-b3fd-c731965cfe5a"

        def get(url, *, headers):
            self.assertIn(pid, url)
            if "/pages/" in url:
                return {"properties": {"Name": {"type": "title", "title": [{"plain_text": "Alex"}]}}}
            return {
                "results": [
                    {"type": "paragraph", "paragraph": {"rich_text": [{"plain_text": "Background"}]}},
                    {"type": "child_page", "has_children": True, "id": "not-selected"},
                ]
            }

        rows = read(
            "notion_pages", {"pages": [{"id": pid, "kind": "person"}], "access_token": "test"}, get_json=get
        )
        self.assertEqual((rows[0]["name"], rows[0]["text"]), ("Alex", "Background"))

    def test_vault_skips_hidden_folders_and_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "vault"
            root.mkdir()
            private = root / ".obsidian"
            private.mkdir()
            (private / "plugin.md").write_text("SECRET")
            (root / "Alex.md").write_text("---\ntype: person\n---\nEngineer")
            (root / "Roadmap.md").write_text("Phase one")
            external = Path(tmp) / "external"
            external.mkdir()
            (external / "Secrets.md").write_text("SECRET")
            try:
                (root / "linked").symlink_to(external, target_is_directory=True)
            except OSError:
                pass
            rows = read("obsidian", {"folder": str(root)})
            self.assertEqual({(r["kind"], r["name"]) for r in rows}, {("person", "Alex"), ("project", "Roadmap")})
