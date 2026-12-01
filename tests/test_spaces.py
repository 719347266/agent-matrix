"""Local data follows the account: one space per account, the one-owner folder moved over once, switching cleanly."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from agent_matrix import app, cloudaccount as ca, itemstore, spaces, winclient
from agent_matrix.config import load as load_config, save as save_config

SERVER = "https://sg.example.test"
OWNER, DEV = "owner-user-0001", "dev-user-0002"


def files(root):
    """Every file under a folder with its bytes (to prove nothing of an account's data moved or changed)."""
    root = Path(root)
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


class Spaces(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        winclient.ensure_config(self.base)
        config = load_config(self.base / "config.yaml")
        config.app_port, config.cloud_global_url, config.owner_name = 47999, "http://127.0.0.1:48021", "本人"
        save_config(self.base / "config.yaml", config)

    def sign_in(self, root, user_id, **extra):
        ca._write(root, "account.json", {"server": SERVER, "region": "global", "provider": "email", "user_id": user_id,
                                         "access_token": "a", "refresh_token": "r", "access_until": time.time() + 999, **extra})

    def legacy(self, owner=OWNER, signed=None):
        """The folder as the one-owner version left it."""
        itemstore.create(self.base, {"标题": "本人的事"})
        (self.base / "notes").mkdir()
        (self.base / "notes" / "a.md").write_text("本人的笔记", encoding="utf-8")
        if owner:
            (self.base / "state/workspace-owner.json").write_text(json.dumps({"version": 1, "owner": spaces.key(SERVER, owner)}))
        if signed:
            self.sign_in(self.base, signed)
            ca._write(self.base, "devices.json", {signed: {"device_id": "d1", "device_token": "t1"}})
            ca._write(self.base, "cache.json", {"identities": [{"provider": "email", "email": "dev@hyperlist.top"}]})
            ca._write(self.base, "wechat.json", {"chats": {"x": {"name": "群"}}})
            (ca.folder(self.base) / "keys").mkdir(exist_ok=True)
            (ca.folder(self.base) / "keys" / f"{signed}.key").write_text("k" * 64)

    def data_files(self):
        return {k: v for k, v in files(self.base).items()
                if not k.endswith(("-shm", "-wal")) and not k.startswith(("accounts/", "backups/", "state/cloud/", "state/accounts-lock"))}

    # ---- migration ----------------------------------------------------------------------------------------

    def test_owner_signed_in_keeps_the_folder_as_their_space_and_nothing_moves(self):
        self.legacy(signed=OWNER)
        before = self.data_files()
        data = spaces.migrate(self.base)
        k = spaces.key(SERVER, OWNER)
        self.assertEqual(data["current"], k)
        self.assertEqual(data["accounts"][k]["dir"], ".")
        self.assertEqual(spaces.current(self.base).resolve(), self.base.resolve())
        self.assertEqual(self.data_files(), before, "the owner's data stays exactly where it was")
        self.assertEqual(ca.account(self.base)["user_id"], OWNER)
        backup = self.base / data["backup"]
        self.assertTrue((backup / "state/workspace-owner.json").is_file() and (backup / "state/cloud/account.json").is_file())
        self.assertFalse((self.base / "accounts" / spaces.JOURNAL).exists())
        again = spaces.migrate(self.base)
        self.assertEqual(again, data, "a second run changes nothing")
        self.assertEqual(len(list((self.base / "backups").iterdir())), 1, "and makes no second backup")
        readme = (self.base / "accounts/README.md").read_text(encoding="utf-8")
        self.assertIn("数据目录本身", readme)
        self.assertIn("index.json", readme)

    def test_signed_in_with_another_account_gets_its_own_space_and_the_owner_data_stays(self):
        self.legacy(signed=DEV)
        before = self.data_files()
        data = spaces.migrate(self.base)
        dev = data["accounts"][spaces.key(SERVER, DEV)]
        self.assertTrue(dev["dir"].startswith("accounts/dev@hyperlist.top-"), dev)
        self.assertEqual(data["current"], spaces.key(SERVER, DEV))
        mine = spaces.current(self.base)
        self.assertEqual(mine.resolve(), (self.base / dev["dir"]).resolve())
        self.assertIsNone(ca.account(self.base), "the owner's space keeps no other account's sign-in")
        self.assertTrue((ca.folder(self.base) / "wechat.json").exists())
        self.assertEqual(ca.account(mine)["user_id"], DEV)
        self.assertFalse((ca.folder(mine) / "wechat.json").exists())
        self.assertTrue((ca.folder(mine) / "keys" / f"{DEV}.key").is_file())
        self.assertEqual(json.loads((ca.folder(mine) / "devices.json").read_text())[DEV]["device_id"], "d1")
        self.assertEqual(itemstore.rows(mine), [], "a new space starts empty")
        self.assertEqual([r["标题"] for r in itemstore.rows(self.base)], ["本人的事"])
        self.assertEqual(self.data_files(), before)
        config = load_config(mine / "config.yaml")
        self.assertEqual((config.app_port, config.cloud_global_url, config.item_store), (47999, "http://127.0.0.1:48021", "device"))
        self.assertNotEqual(config.owner_name, "本人", "the account's own settings are not copied")

    def test_data_without_owner_goes_to_the_first_account_signed_in_without_asking(self):
        self.legacy(owner=None, signed=OWNER)
        data = spaces.migrate(self.base)
        self.assertEqual(data["accounts"][spaces.key(SERVER, OWNER)]["dir"], ".")
        self.assertEqual(spaces.current(self.base).resolve(), self.base.resolve())

    def test_nobody_signed_in_and_no_owner_waits_for_the_first_sign_in(self):
        self.legacy(owner=None)
        self.assertEqual(spaces.migrate(self.base)["accounts"], {})
        target, switched = spaces.for_login(self.base, SERVER, OWNER, "me@example.com")
        self.assertEqual((target.resolve(), switched), (self.base.resolve(), False), "the first account takes the folder")

    def test_an_interrupted_migration_finishes_the_next_time(self):
        self.legacy(signed=DEV)
        real = spaces.save
        with patch.object(spaces, "save", side_effect=OSError("power cut")):
            with self.assertRaises(OSError):
                spaces.migrate(self.base)
        self.assertTrue((self.base / "accounts" / spaces.JOURNAL).is_file(), "the plan was written first")
        self.assertIsNone(spaces.load(self.base))
        moved = next((self.base / "accounts").glob("dev@hyperlist.top-*"))
        self.assertTrue((moved / "state/cloud/account.json").is_file())
        spaces.save = real
        data = spaces.migrate(self.base)
        self.assertEqual(data["current"], spaces.key(SERVER, DEV))
        self.assertEqual(ca.account(spaces.current(self.base))["user_id"], DEV)
        self.assertFalse((self.base / "accounts" / spaces.JOURNAL).exists())

    def test_backup_interruption_resumes_before_moving_credentials(self):
        self.legacy(signed=DEV)
        with patch.object(spaces, "_backup", side_effect=OSError("disk unavailable")):
            with self.assertRaises(OSError):
                spaces.migrate(self.base)
        plan = json.loads((self.base / "accounts" / spaces.JOURNAL).read_text())
        self.assertEqual(ca.account(self.base)["user_id"], DEV)
        data = spaces.migrate(self.base)
        self.assertEqual(data["backup"], plan["backup"])
        self.assertTrue((self.base / data["backup"] / "state/items.db").is_file())

    def test_device_secrets_are_split_by_account(self):
        self.legacy(signed=DEV)
        ca._write(self.base, "devices.json", {DEV: {"device_token": "dev"}, OWNER: {"device_token": "owner"}})
        spaces.migrate(self.base)
        self.assertEqual(set(ca._read(spaces.current(self.base), "devices.json")), {DEV})
        self.assertEqual(set(ca._read(self.base, "devices.json")), {OWNER})

    def test_damaged_existing_index_never_reassigns_the_owner(self):
        self.legacy(signed=OWNER)
        spaces.migrate(self.base)
        idx = spaces.index_path(self.base)
        idx.write_text("{")
        with self.assertRaises(ValueError):
            spaces.migrate(self.base)
        self.assertEqual(idx.read_text(), "{")

    # ---- switching ---------------------------------------------------------------------------------------

    def test_dev_and_owner_switch_back_and_forth_each_seeing_only_their_own(self):
        self.legacy(signed=OWNER)
        spaces.migrate(self.base)
        owner_files = self.data_files()
        ca._signed_out(self.base)
        dev, switched = spaces.for_login(self.base, SERVER, DEV, "dev@hyperlist.top")
        self.assertTrue(switched)
        self.assertEqual(spaces.resolve(self.base).resolve(), dev.resolve())
        itemstore.create(dev, {"标题": "开发者的事"})
        self.assertEqual([r["标题"] for r in itemstore.rows(dev)], ["开发者的事"])
        back, switched = spaces.for_login(dev, SERVER, OWNER)
        self.assertEqual((back.resolve(), switched), (self.base.resolve(), True))
        self.assertEqual([r["标题"] for r in itemstore.rows(self.base)], ["本人的事"])
        self.assertEqual(self.data_files(), owner_files, "the owner's data is untouched by the other account's use")
        again, switched = spaces.for_login(self.base, SERVER, DEV)
        self.assertEqual((again.resolve(), switched), (dev.resolve(), True), "the same account always gets the same space")
        self.assertEqual([r["标题"] for r in itemstore.rows(again)], ["开发者的事"])
        index = spaces.load(self.base)
        self.assertEqual(len(index["accounts"]), 2)
        readme = (self.base / "accounts/README.md").read_text(encoding="utf-8")
        self.assertIn("dev@hyperlist.top", readme)
        self.assertIn("当前登录", readme)

    def test_signing_in_writes_into_the_accounts_own_space_and_tells_the_page(self):
        self.legacy(signed=OWNER)
        spaces.migrate(self.base)
        ca._signed_out(self.base)
        landed = []
        reply = {"user_id": DEV, "access_token": "a2", "refresh_token": "r2", "expires_in": 3600}
        with patch.object(ca, "_http", return_value=reply), patch.object(ca, "_land", side_effect=lambda root, p, d, n=None: landed.append(root)), \
                patch.object(spaces, "stop_worker") as stop, patch.dict(os.environ, {"SUPERLIST_DEV_LOGIN": "1"}):   # the developer sign-in: a source checkout with its switch on
            status, body = app.cloud_action(self.base, {"op": "password_login", "username": "dev@hyperlist.top", "password": "x"})
        self.assertEqual(status, 200)
        self.assertTrue(body["switch"])
        self.assertFalse(body["restarting"], "outside the background program nothing restarts")
        self.assertEqual(landed[0].resolve(), spaces.current(self.base).resolve())
        self.assertNotEqual(landed[0].resolve(), self.base.resolve())
        stop.assert_called_once_with(self.base)
        self.assertIsNone(ca.account(self.base))

    def test_failed_device_registration_does_not_activate_another_space(self):
        self.legacy(signed=OWNER)
        initial = spaces.migrate(self.base)
        with patch.object(ca, "_land", side_effect=ca.Unreachable()), self.assertRaises(ca.Unreachable):
            ca._finish_login(self.base, {"server": SERVER}, {"user_id": DEV})
        self.assertEqual(spaces.load(self.base), initial)

    def test_logout_stops_that_accounts_ai_employee(self):
        self.sign_in(self.base, OWNER)
        with patch.object(ca, "logout"), patch.object(spaces, "stop_worker") as stop:
            app.cloud_action(self.base, {"op": "logout"})
        stop.assert_called_once_with(self.base)

    def test_browser_receives_logout_while_worker_cleanup_is_blocked(self):
        from threading import Event, Thread
        from urllib.request import Request, urlopen

        entered, release, finished = Event(), Event(), Event()
        def stop(root):
            entered.set()
            release.wait(5)
            finished.set()

        with app.make_server(self.base, 0) as server, patch.object(spaces, "stop_worker", stop):
            serving = Thread(target=server.serve_forever)
            serving.start()
            try:
                req = Request(f"http://127.0.0.1:{server.server_port}/api/cloud", b'{"op":"logout"}',
                              {"Content-Type": "application/json", "X-Xinxiang-Token": server.token})
                with urlopen(req, timeout=3) as response:
                    self.assertTrue(json.load(response)["ok"])
                self.assertTrue(entered.wait(2))
                self.assertFalse(finished.is_set())
            finally:
                release.set()
                server.shutdown()
                serving.join()
            self.assertTrue(finished.wait(2))

    def test_switch_stops_an_engine_that_has_its_own_process_group(self):
        import threading
        from agent_matrix import engines
        run = engines.CodexRun(load_config(self.base / "config.yaml"), self.base)
        with patch.object(run, "argv", return_value=[sys.executable, "-c", "import time; time.sleep(60)"]):
            thread = threading.Thread(target=run.run, args=("example",))
            thread.start()
            try:
                deadline = time.monotonic() + 5
                while getattr(run, "proc", None) is None and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertIsNotNone(run.proc)
                engines.stop_active_runs()
                thread.join(8)
                self.assertFalse(thread.is_alive())
                self.assertIsNotNone(run.proc.poll())
            finally:
                if getattr(run, "proc", None) and run.proc.poll() is None:
                    run.proc.kill()
                thread.join(5)

    def test_stop_worker_ends_the_process_and_what_it_started(self):
        if os.name == "nt":
            self.skipTest("process groups are POSIX; Windows uses taskkill /T")
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        from agent_matrix import workenv, procs
        workenv.status_path(self.base).parent.mkdir(parents=True, exist_ok=True)
        workenv.status_path(self.base).write_text(json.dumps({"running": True, "pid": proc.pid, "process_stamp": procs.started(proc.pid)}), encoding="utf-8")
        self.assertTrue(spaces.stop_worker(self.base))
        self.assertIsNotNone(proc.wait(10))

    # ---- one program per computer, found from the data folder ----------------------------------------------

    def test_programs_started_in_the_data_folder_use_the_current_space(self):
        self.legacy(signed=OWNER)
        spaces.migrate(self.base)
        dev, _ = spaces.for_login(self.base, SERVER, DEV, "dev@hyperlist.top")
        self.assertEqual(spaces.resolve_config(self.base / "config.yaml"), (dev / "config.yaml").resolve())
        self.assertEqual(spaces.resolve_config(dev / "config.yaml"), (dev / "config.yaml").resolve(), "a space's own config stays")
        self.assertEqual(spaces.base_of(dev), self.base.resolve())
        self.assertEqual(spaces.token_path(dev), spaces.token_path(self.base), "one page token per computer")
        self.assertEqual(app.token(dev), app.token(self.base))

    def test_callbacks_do_not_cross_spaces_but_new_commands_follow_the_account(self):
        import argparse
        self.legacy(signed=OWNER)
        spaces.migrate(self.base)
        target, _ = spaces.for_login(self.base, SERVER, DEV)
        parser = argparse.ArgumentParser(exit_on_error=False)
        path = self.base / "config.yaml"
        self.assertEqual(spaces.command_config(parser, path), target / path.name)
        with patch.dict(os.environ, XINXIANG_BOUND_ROOT=str(self.base)), self.assertRaises(SystemExit):
            spaces.command_config(parser, path)

    def test_only_one_background_program_for_the_whole_data_folder(self):
        from agent_matrix.listen import Listener
        self.legacy(signed=OWNER)
        spaces.migrate(self.base)
        dev, _ = spaces.for_login(self.base, SERVER, DEV, "dev@hyperlist.top")
        first = Listener(self.base / "config.yaml")
        self.assertTrue(first.only_copy())
        self.addCleanup(first._only.close)
        self.assertFalse(Listener(dev / "config.yaml").only_copy(), "another account's space cannot start a second one")

    def test_restart_survives_listener_main_returning_during_response_delay(self):
        code = """
import os, threading
from agent_matrix import spaces
stopped = threading.Event()
spaces.restartable = True
spaces.before_restart = stopped.set
spaces._restart_process = lambda: os._exit(spaces.RESTART_CODE)
# The handler, like an HTTP request handler, is a daemon. The listener returns on stop.
threading.Thread(target=lambda: spaces.restart_soon(.1), daemon=True).start()
assert stopped.wait(3)
"""
        child = subprocess.run([sys.executable, "-c", code], timeout=10)
        self.assertEqual(child.returncode, spaces.RESTART_CODE)

    def test_windows_client_starts_the_background_again_at_once_for_the_new_space(self):
        keeper = winclient.Keeper(self.base, "http://127.0.0.1:47999/")

        class Done:
            returncode = spaces.RESTART_CODE

            def poll(self):
                return self.returncode
        keeper.proc = Done()
        started = []

        def restart(root):
            started.append(root)
            keeper.stopping = True
            return Done()
        with patch.object(winclient, "start_listener", side_effect=restart), patch.object(winclient.time, "sleep"):
            keeper.watch()
        self.assertEqual(started, [self.base])


if __name__ == "__main__":
    unittest.main()
