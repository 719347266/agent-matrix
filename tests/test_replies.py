"""Request evidence, review cards and transport receipts. All provider writes are intercepted."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from agent_matrix import itemwork, organization, replies, requesters
from agent_matrix.models import Config, MatrixError


class ReplyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = Config(feishu_as_source=True, owner_name="本人示例", owner_open_id="owner", slack_token="test",
                             jira_site="example.atlassian.net", jira_email="demo@example.org", jira_token="fake", wecom_enabled=True, dingtalk_enabled=True, telegram_enabled=True, telegram_token="fake")
        self.result = {"recipient": "requester", "text": "排期已确定。"}
        self.fact = {"source": "demo", "id": "requester", "name": "林舟", "self": False, "evidence": "定好后发给我", "route": {}}

    def record(self, rid, **changes):
        requesters.remember(self.root, rid, {**self.fact, **changes})

    def test_self_owned_feishu_task_158_unknown_and_assignment_without_reply_request(self):
        for index, changes in enumerate([
            {}, {"creator": {"id": "owner"}}, {"assigner": {"id": "owner"}},
            {"creator": {"id": "owner"}, "assigner": {"id": "requester"}},
            {"creator": {"id": "requester"}, "summary": "撰写需求：好评放在会员页"},
            {"creator": {"id": "requester"}, "description": "不用回复我"},
            {"creator": {"id": "requester"}, "assigner": {"id": "other"}},
        ]):
            task = {"guid": "fake-guid", "summary": "做好后发给我", **changes}
            rid = "r"+str(index)
            fact = requesters.task(task, "owner")
            requesters.remember(self.root, rid, fact)
            self.assertIsNone(replies.save(self.root, rid, self.result))
            self.assertIsNone(replies.save(self.root, rid, self.result, replies.NOTICE))
            self.assertIn("省略", replies.instructions(self.root, rid))
        self.assertIsNone(replies.save(self.root, "unknown", self.result))

    def test_chat_sender_is_not_automatically_the_requester(self):
        for mid in ("om_abc", "mail:m", "https://demo.slack.com/archives/D123/p1795085477898239",
                    "wechat:c", "wecom:c", "dingtalk:c", "telegram:c"):
            for direction, basis, expected in (("他人发出","对方交办",True), ("本人发出","对方交办",False),
                                               ("他人发出","本人承诺",False), ("未确定","对方交办",False)):
                with self.subTest(mid=mid,direction=direction,basis=basis):
                    msg = {"message_id":mid,"text":"请核对价格，做好后发给我","sender_name":"林舟","sender_id":"p1"}
                    a = SimpleNamespace(basis=basis,wechat_basis=None,owner_name=self.config.owner_name,
                                        commitment_phrase="请核对",quote=msg["text"])
                    fact = requesters.chat(self.config, a, msg, direction)
                    self.assertEqual(bool(fact["evidence"]),expected)
                    if expected: self.assertEqual(fact["id"],"p1")
        for phrase in ["不用回我", "请更新，不用通知我", "同事说“请发给我”", "请核对金额", "请发给我同事确认", "他给我的建议"]:
            self.assertFalse(requesters.expectation(phrase)[0])
        speaker = SimpleNamespace(owner_name=self.config.owner_name, executor="我", quote="请整理好发给我", commitment_phrase="请整理")
        self.assertTrue(requesters.meeting(self.config,speaker,"林舟")["evidence"])
        for who in (None,self.config.owner_name):
            self.assertFalse(requesters.meeting(self.config,speaker,who)["evidence"])

    def test_legacy_free_text_wrong_recipient_and_changed_owner_never_sent(self):
        self.record("r1",route={"kind":"lark","message_id":"om_1"})
        for unsafe in ("其他同事你好", {**self.result,"recipient":"reviewer"}, {**self.result,"channel":"wrong"},
                       {**self.result,"text":"杨奕菲，已完成"}, {**self.result,"text":"@杨奕菲 已完成"}):
            self.assertIsNone(replies.save(self.root,"r1",unsafe))
        self.assertTrue(replies.save(self.root,"r1",self.result))
        organization.edit(self.root,["r1"],participants={"initiator":"本人"})
        self.assertIsNone(replies.view(self.root,"r1"))
        with self.assertRaises(MatrixError): replies.send(self.root,self.config,"r1","不会发送")
        self.assertIsNone(replies.get(self.root,"../../bad"))
        replies._write(self.root,"legacy",{"status":"draft","text":"旧版自由文本"})
        self.assertIsNone(replies.view(self.root,"legacy"))

    def test_contract_for_each_direct_channel_and_no_second_send(self):
        routes = [
            ({"kind":"lark","message_id":"om_test"},"发到飞书私聊","agent_matrix.feishu.Feishu._exec",{"message_id":"om_new"},"om_test"),
            ({"kind":"feishu_task","task_id":"task-guid"},"回复到飞书任务","agent_matrix.feishu.Feishu._exec",{"id":"c1"},"task-guid"),
            ({"kind":"slack","channel":"C-test","thread_ts":"10.20"},"回复到 Slack 原消息","agent_matrix.sources.slack.post",{"ts":"11.1"},"10.20"),
            ({"kind":"dingtalk","message_id":"msg-id"},"回复到钉钉原消息","agent_matrix.sources.dingtalk.call",{"messageId":"new"},"msg-id"),
            ({"kind":"wecom","chat_id":"group-id"},"发到企业微信原会话","agent_matrix.sources.wecom.call",{"msgid":"new"},"group-id"),
            ({"kind":"jira","issue":"DEMO-1"},"回复到 Jira 工单","agent_matrix.sources.jira.call",{"id":"new"},"DEMO-1"),
            ({"kind":"telegram","chat_id":-13,"message_id":72,"business":"b123"},"通过电报机器人回复","agent_matrix.sources.telegram._call",{"message_id":73},"b123"),
        ]
        for route,label,method,receipt,match in routes:
            rid = route["kind"]
            with self.subTest(rid=rid), patch(method,return_value=receipt) as remote:
                self.record(rid,route=route)
                replies.save(self.root,rid,self.result,delivery_url="https://example.org/delivered")
                view = replies.view(self.root,rid)
                self.assertIn("https://example.org/delivered",view["text"])
                self.assertEqual(view["where"],label)
                remote.assert_not_called()
                replies.send(self.root,self.config,rid,"改好的正文")
                self.assertIn("改好的正文",str(remote.call_args))
                self.assertIn(match,str(remote.call_args))
                self.assertEqual(replies.get(self.root,rid)["status"],"sent")
                with self.assertRaises(MatrixError): replies.send(self.root,self.config,rid,"重复")
                self.assertIsNone(replies.save(self.root,rid,self.result))
                remote.assert_called_once()

    def test_copy_only_mail_composer_and_explicit_group_notice_in_original_group(self):
        for source in ("wechat","meeting","new_source"):
            self.record(source,route={"kind":source})
            replies.save(self.root,source,self.result)
            self.assertIsNone(replies.view(self.root,source)["where"])
            with self.assertRaises(MatrixError): replies.send(self.root,self.config,source,"test")
        self.record("mail",route={"kind":"mail","address":"sender@example.org","subject":"规格 & 时间","message_id":"<test@example.org>"})
        replies.save(self.root,"mail",self.result)
        mail = replies.view(self.root,"mail")
        self.assertIn("mailto:sender@example.org?",mail["compose"])
        self.assertIn("in-reply-to=%3Ctest%40example.org%3E",mail["compose"])
        self.assertEqual(mail["status"],"draft")
        self.assertIsNone(replies.capability({"kind":"mail","address":"a@b.cc?bcc=someone@other.cc"}))
        self.record("group",notify=True,route={"kind":"slack","channel":"C-original","thread_ts":"1.0"})
        self.assertIsNone(replies.save(self.root,"group",self.result))
        self.assertIsNone(replies.save(self.root,"group",{**self.result,"channel":"C-elsewhere"},replies.NOTICE))
        replies.save(self.root,"group",self.result,replies.NOTICE)
        self.assertTrue(replies.discard(self.root,"group",replies.NOTICE))
        self.assertEqual(replies.view(self.root,"group",replies.NOTICE)["status"],"dropped")
        self.assertIsNone(replies.save(self.root,"group",self.result,replies.NOTICE))
        with self.assertRaises(MatrixError): replies.send(self.root,self.config,"group","test",replies.NOTICE)

    def test_new_receipt_requires_owner_to_review_again(self):
        rid = "changed"
        self.record(rid,route={"kind":"lark","message_id":"om_old"})
        first = replies.save(self.root,rid,self.result)
        self.record(rid,route={"kind":"lark","message_id":"om_new"})
        self.assertIsNone(replies.view(self.root,rid))
        second = replies.save(self.root,rid,self.result)
        self.assertNotEqual(first["version"],second["version"])
        with patch("agent_matrix.feishu.Feishu._exec") as remote:
            with self.assertRaises(MatrixError):
                replies.send(self.root,self.config,rid,"过期正文",version=first["version"])
            self.assertFalse(replies.discard(self.root,rid,version=first["version"]))
            remote.assert_not_called()

    def test_lost_receipt_is_not_replayed(self):
        self.record("r1",route={"kind":"lark","message_id":"om_1"})
        replies.save(self.root,"r1",self.result)
        with patch("agent_matrix.feishu.Feishu._exec",side_effect=TimeoutError) as remote:
            with self.assertRaises(TimeoutError): replies.send(self.root,self.config,"r1","结果")
            with self.assertRaises(MatrixError): replies.send(self.root,self.config,"r1","结果")
            self.assertEqual(replies.view(self.root,"r1")["status"],"unconfirmed")
            remote.assert_called_once()

    def test_old_ai_output_cannot_block_or_redirect_the_deliverable(self):
        path = self.root/"结果.json"
        path.write_text(json.dumps({"outcome":"done","template":"其他","summary":"已交付","sources":["a"],
                                    "reply":"旧格式","notify":{"channel":"C1234567","text":"不采用"}}))
        result, _ = itemwork.check_result(self.root,None)
        self.assertNotIn("reply",result)
        self.assertNotIn("notify",result)
