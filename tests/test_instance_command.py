"""Exercise executable callbacks with multiple live servers and isolated data."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from agent_matrix import app, config, drive, instance_command, itemwork, jobstore, local_sessions, workenv


class InstanceCommandTests(unittest.TestCase):
    def start(self, stack, root, job_id):
        root.mkdir(exist_ok=True)
        server = app.make_server(root, 0)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        stack.callback(server.server_close)
        thread.start()
        stack.callback(thread.join)
        stack.callback(server.shutdown)
        jobstore._save(root, {"id": job_id, "kind": "item", "driver": "test", "status": "open",
                              "title": job_id, "lease_until": drive._lease(15)})
        return workenv._env(config.load(root / "config.yaml"))

    def assert_job(self, root, env, cwd, expected):
        command = env["XINXIANG_CMD"]
        self.assertEqual(command, str(instance_command.path_for(root)))
        self.assertEqual(Path(shutil.which("xinxiang", path=env["PATH"])), Path(command))
        output = subprocess.check_output([command, "status"], cwd=cwd, timeout=20,
                                         env={**env, "PYTHONPATH": str(cwd / "other-site")})
        self.assertEqual([job["id"] for job in json.loads(output)["open"]], [expected])
        prompt = itemwork.first_prompt(root, {"编号": 1, "标题": "示例"})
        self.assertIn(instance_command.command(root) + " mail search", prompt)

    def test_removing_a_third_instance_preserves_both_live_job_targets(self):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as live:
            base = Path(tmp).resolve()
            home = base / "home"
            live.enter_context(patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home)}))
            live.enter_context(patch.object(workenv, "worker_codex_home", return_value=None))
            legacy = home / ".agent-matrix" / "bin" / "xinxiang"
            legacy.parent.mkdir(parents=True)
            legacy.write_bytes(b"legacy command")
            dev, release = base / "开发版", base / "release $one's {test}"
            env_dev = self.start(live, dev, "dev-job")
            env_release = self.start(live, release, "release-job")
            self.assertNotEqual(local_sessions.schedule_name(dev), local_sessions.schedule_name(release))
            self.assert_job(dev, env_dev, release, "dev-job")
            self.assert_job(release, env_release, dev, "release-job")
            redirected = subprocess.run([env_dev["XINXIANG_CMD"], "status", "--config", str(release / "config.yaml")],
                                        cwd=release, env=env_dev, capture_output=True, timeout=20)
            self.assertNotEqual(redirected.returncode, 0)
            self.assertNotIn(b"release-job", redirected.stdout)
            with tempfile.TemporaryDirectory(dir=base) as smoke, ExitStack() as third:
                env_smoke = self.start(third, Path(smoke), "smoke-job")
                self.assert_job(Path(smoke), env_smoke, dev, "smoke-job")
            self.assertFalse(Path(smoke).exists())
            self.assert_job(dev, env_dev, release, "dev-job")
            self.assert_job(release, env_release, dev, "release-job")
            self.assertEqual(legacy.read_bytes(), b"legacy command")
