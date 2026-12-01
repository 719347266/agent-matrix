import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_matrix import accounts, aistatus, engines, taskmodels, thread, usage, xiaobo
from agent_matrix.models import Config


class StageModelTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = Config()
        self.enterContext(patch.object(accounts, "base", return_value=self.root / "accounts"))
        (accounts.folder("claude", "other")).mkdir(parents=True)
        accounts._save({"claude": [{"id": "other", "label": "第二个账号"}]})
        self.opus = self.model("claude", "", "opus")
        self.sonnet = self.model("claude", "", "sonnet")
        self.other = self.model("claude", "other", "sonnet")
        self.gpt = self.model("codex", "", "gpt-5.4-mini")
        thread.set_settings(self.root, {"engine_sort": "claude", "engine": "claude"})

    def model(self, name, aid, model):
        key = f"task_models:{name}:{aid}"
        cache = thread.setting(self.root, key, {"models": []})
        cache["models"].append({"id": model, "value": model, "label": model})
        thread.set_setting(self.root, key, cache)
        return {"engine": name, "account": aid, "model": model}

    def pick(self, role, rid=""):
        return taskmodels.resolve(self.root, self.cfg, role, engines.ClaudeRun, rid)

    def test_recommended_roles_and_account_pinning(self):
        v = taskmodels.view(self.root, self.cfg)
        self.assertEqual((v["plan"], v["execute"], v["mode"]), (self.opus, self.sonnet, "confirm"))
        taskmodels.select(self.root, self.cfg, "execute", self.gpt)
        self.model("claude", "", "claude-opus-5-5")
        self.assertEqual(taskmodels.view(self.root, self.cfg)["execute"], self.gpt)
        self.assertEqual(self.pick("plan")[0], engines.ClaudeRun)
        self.assertEqual(self.pick("execute")[0], engines.CodexRun)
        taskmodels.select(self.root, self.cfg, "execute", self.other, "i1")
        runner, cfg = self.pick("execute", "i1")
        self.assertEqual((runner, cfg.task_account, cfg.worker_claude_model), (engines.ClaudeRun, "other", "sonnet"))
        self.assertEqual(accounts.chosen("claude"), "")
        self.assertEqual(self.pick("execute", "i2")[0], engines.CodexRun)
        aistatus.mark(self.root, "claude:other", {"kind":"quota", "text":"达到限额"})
        with self.assertRaises(ValueError):
            self.pick("execute", "i1")
        taskmodels.select(self.root, self.cfg, "execute", self.opus, "i1")
        self.assertEqual(self.pick("execute", "i1")[1].worker_claude_model, "opus")

    def test_chat_can_read_and_change_model_when_planning_account_is_unavailable(self):
        from agent_matrix import xiaobo_chat as chat
        self.enterContext(patch.object(chat, "available", return_value={
            "claude": {"models": [["opus", "Opus"]]}, "codex": {"models": [["gpt-5.4-mini", "Mini"]]}
        }))
        chat.set_model(self.root, "", "plan", config=self.cfg)
        chat.set_model(self.root, "", "plan", config=self.cfg, effort="high")
        self.assertEqual(chat.meta(self.root)["engine"], "plan")
        self.assertEqual(chat.model_label(self.root, self.cfg)["effort"], "high")
        aistatus.mark(self.root, "claude", {"kind": "quota", "text": "达到限额"})
        self.assertIn("暂不可用", chat.model_label(self.root, self.cfg)["label"])
        with self.assertRaisesRegex(ValueError, "规划模型"):
            chat._run_for(self.root, self.cfg, "")
        chat.set_model(self.root, "", "codex", "gpt-5.4-mini", config=self.cfg)
        self.assertEqual(chat.model_label(self.root, self.cfg)["label"], "Mini")

    def test_composer_controls_item_execution_and_item_replies_without_changing_other_items(self):
        from agent_matrix import xiaobo_chat as chat
        cid = chat.for_item(self.root, "rec-test", 7)
        chat.set_model(self.root, cid, "codex", self.gpt["model"], self.cfg, effort="high", account="")
        chosen = {**self.gpt, "effort": "high"}
        self.assertEqual(thread.setting(self.root, "task_model:item:rec-test"), chosen)
        runner, cfg = self.pick("execute", "rec-test")
        self.assertEqual((runner.KEY, cfg.worker_model, cfg.worker_effort), ("codex", self.gpt["model"], "high"))
        info = chat.model_label(self.root, self.cfg, cid)
        self.assertEqual((info["engine"], info["model"], info["effort"]), ("codex", self.gpt["model"], "high"))
        self.assertEqual(self.pick("execute", "another")[0].KEY, "claude")
        chat.set_model(self.root, cid, "execute", config=self.cfg)
        self.assertEqual(chat.model_label(self.root, self.cfg, cid)["engine"], "claude")

    def test_chat_fallback_never_sends_the_missing_model_to_a_different_engine(self):
        from agent_matrix import xiaobo_chat as chat
        cid = chat.new(self.root)["id"]
        chat.set_model(self.root, cid, "codex", self.gpt["model"], effort="xhigh")
        self.enterContext(patch.object(chat, "available", return_value={
            "claude": {"default": "opus", "models": [["opus", "Opus"]]}}))
        run, cfg, info = chat._chat_route(self.root, self.cfg, cid)
        self.assertEqual((run.KEY, cfg.worker_claude_model, info["effort"]), ("claude", "opus", "xhigh"))
        self.assertIn("不可用，改用 Claude · Opus", info["fallback"])
        self.assertEqual(chat.meta(self.root, cid)["engine"], "codex")

    def test_external_and_legacy_drivers_have_independent_identity(self):
        from agent_matrix import aidrivers, jobstore, sessions
        self.assertTrue(aidrivers.is_mine("driver:Claude", "Claude"))
        self.assertFalse(aidrivers.is_mine("driver:Claude", "Claude", builtin=True))
        self.assertEqual(jobstore.actor({"driver": "本机 GPT"}), "Codex")
        self.assertEqual(sessions.engine_of("本机 GPT"), "gpt")
        old = {"id": "abc", "kind": "item", "status": "open", "driver": "claude", "ref": {"driver_kind": "builtin"}}
        jobstore._save(self.root, old)
        info = engines.run_info(engines.CodexRun, self.cfg.model_copy(update={"worker_model": "gpt-6.1-sol"}))
        jobstore.record_run(self.root, old, info)
        stored = jobstore.get(self.root, "abc")
        self.assertEqual((stored["driver"], stored["driver_label"]), ("codex", "Codex · GPT-6.1 Sol"))

    def test_gate_direct_and_revision(self):
        r = self.root
        plan = {"tier":"直接做", "goal":"虚构验收"}
        xiaobo.save(r, "i", "v1", plan)
        old = xiaobo.view(r, "i")["revision"]
        self.assertFalse(xiaobo.ready(r, "i", "v1"))
        xiaobo.save(r, "i", "v2", dict(plan, goal="新版"))
        with self.assertRaises(ValueError):
            xiaobo.approve(r, "i", old)
        xiaobo.approve(r, "i", xiaobo.view(r, "i")["revision"])
        self.assertTrue(xiaobo.ready(r, "i", "v2"))
        xiaobo.skip(r, "z", "v1", "缺少资料")
        self.assertFalse(xiaobo.ready(r, "z", "v1"))
        xiaobo.retry(r, "z")
        self.assertTrue(xiaobo.needs(r, "z", "v1"))
        thread.set_setting(r, "task_execution_mode", "direct")
        self.assertTrue(xiaobo.ready(r, "new", "v1"))

    def test_usage_is_grouped_by_stage_and_cost_kind(self):
        from time import time
        (self.root/"state/workspace-owner.json").write_text(json.dumps({"owner":"test-owner"}))
        for stage, kind in [("事项规划","model_reference"),("事项执行","estimate")]:
            usage.write(self.root, stage, {"feature":stage,"task":1,"ended":time(),"complete":True,
                        "tokens":{"input":5,"output":2},"money":[{"kind":kind,"currency":"USD","amount":"0.003"}]})
        groups=usage.report(self.root, group="feature")["groups"]
        self.assertEqual({(g["label"],g["input"],g["costs"][0]["kind"]) for g in groups},
                         {("事项规划",5,"model_reference"),("事项执行",5,"estimate")})
