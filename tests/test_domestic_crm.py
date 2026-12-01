import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

from agent_matrix import memories, membership
from agent_matrix.models import MatrixError
from agent_matrix.sources import domestic_crm as crm


class DomesticCRM(unittest.TestCase):
    def test_wecom_scopes_notes_and_shares_kind_with_existing_connection(self):
        def http(url, **kwargs):
            path = urlsplit(url).path
            if path.endswith("/gettoken"):
                return {"errcode": 0, "access_token": "mock"}
            if path.endswith("/list"):
                return {"errcode": 0, "external_userid": ["external_1"]}
            q = parse_qs(urlsplit(url).query)
            return {
                "errcode": 0,
                "external_contact": {"external_userid": "external_1", "name": "测试客户"},
                "follow_user": [{"userid": "other", "description": "未选的成员"}]
                if q.get("cursor")
                else [{"userid": "a", "description": "交付前联系", "tags": [{"tag_name": "意向"}]}],
                "next_cursor": "" if q.get("cursor") else "p2",
            }

        c = crm.credentials("wecom_customers", {"corp_id": "C", "secret": "s", "members": "a"})
        rows = crm.read("wecom_customers", c, http)
        self.assertEqual([r["kind"] for r in rows], ["person", "activity"])
        self.assertIn("意向", rows[1]["text"])
        self.assertNotIn("未选的成员", str(rows))
        self.assertEqual(membership.source_kind("wecom_customers"), "wecom")
        with self.assertRaises(MatrixError):
            crm.read("wecom_customers", c, lambda url: {"errcode": 48002})

    def test_fxiaoke_four_scoped_queries_and_memory_links(self):
        def http(url, *, payload):
            if "/get/V2?" in url:
                return {"errorCode": 0, "corpId": "corp", "corpAccessToken": "mock"}
            self.assertIn("/data/query?", url)
            self.assertEqual(payload["currentOpenUserId"], "u")
            obj = payload["data"]["dataObjectApiName"]
            item = {
                "AccountObj": {"_id": "C", "name": "示例公司"},
                "ContactObj": {"_id": "P", "name": "示例人", "account_id": "C"},
                "NewOpportunityObj": {"_id": "D", "name": "现场演示", "account_id": "C"},
                "ActiveRecordObj": {"_id": "F", "name": "预约", "content": "下周", "contact_id": ["P"]},
            }[obj]
            return {"errorCode": 0, "data": {"total": 1, "dataList": [item]}}

        records = crm.read("fxiaoke", {"app_id": "A", "secret": "S", "permanent_code": "p", "user": "u"}, http)
        with tempfile.TemporaryDirectory() as folder:
            memories.replace_source(Path(folder), "test", "fxiaoke", records)
            person = memories.source_page(Path(folder), "test", "people")["rows"][0]
            self.assertEqual(set(person["related"]), {"示例公司", "现场演示", "预约"})

    def test_xiaoshouyi_activity_uses_object_type_and_id(self):
        def http(url, *, headers, form=None):
            self.assertEqual(headers, {"Authorization": "Bearer fake"})
            if form:
                self.assertTrue(url.endswith("/activityRecord/list"))
                self.assertIn("startTime", form["q"])
                rec = {"id": 3, "content": "去看样品", "belongId": 15, "objectId": 1}
            else:
                q = parse_qs(urlsplit(url).query)["q"][0]
                self.assertIn("limit 0,100", q)
                rec = {
                    "id": 1,
                    "accountName": "同名",
                    "contactName": "同名",
                    "opportunityName": "同名",
                    "accountId": 5,
                }
            return {"totalSize": 1, "records": [rec]}

        rows = crm.read(
            "xiaoshouyi", crm.credentials("xiaoshouyi", {"access_token": "fake", "person_type": "15"}), http
        )
        self.assertEqual(rows[-1]["refs"], ["person:1"])
        self.assertEqual(len(rows), 4)
