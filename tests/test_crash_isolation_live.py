from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import psutil

from lib.runners.command_runner import CommandRunner
from lib.runtime.process_identity import process_matches
from lib.session.subprocess_session import SubprocessSessionManager


def _command(source):
    return subprocess.list2cmdline([sys.executable, "-c", source])


def _runner(root, command, *, args=None):
    return CommandRunner({
        "id": "fixture-demo", "name": "Fixture Demo",
        "path": str(root), "command": command,
        "args": list(args or []), "multi_run": True, "close_timeout": 0.6,
    }, {})


def _run_id(message):
    match = re.search(r"(?:Accepted|Started) run ([0-9a-f]{32})", message)
    if not match:
        raise AssertionError(f"No run ID in: {message}")
    return match.group(1)


class LiveCrashIsolationTests(unittest.TestCase):
    def _new_session(self, root):
        return SubprocessSessionManager({
            "_config_dir": str(root), "log_dir": str(root / "logs"),
        })

    def _stop_owned_fixture_runs(self, session, run_ids):
        for run_id in run_ids:
            record = session.registry.load(run_id)
            if record is None:
                continue
            if record.state != "orphaned":
                session.stop_run(run_id)
            else:
                session.recover_orphaned_run(run_id)

    def test_child_crash_is_visible_but_sibling_remains_alive(self):
        if os.name != "nt":
            self.skipTest("Windows process isolation fixture")
        with tempfile.TemporaryDirectory(prefix="mra-crash-") as temp:
            root = Path(temp)
            session = self._new_session(root)
            run_ids = []
            try:
                started, message = session.start(
                    _runner(root, _command("import sys,time;time.sleep(2);sys.exit(23)")),
                    wait_for_ready=True,
                )
                self.assertTrue(started, message)
                failing_id = _run_id(message)
                run_ids.append(failing_id)
                started, message = session.start(
                    _runner(root, _command("import time;time.sleep(60)")),
                    wait_for_ready=True,
                )
                self.assertTrue(started, message)
                survivor_id = _run_id(message)
                run_ids.append(survivor_id)
                deadline = time.monotonic() + 10.0
                crashed = None
                while time.monotonic() < deadline:
                    crashed = session.registry.load(failing_id)
                    if crashed.state == "failed":
                        break
                    session.get_info("fixture-demo")
                    time.sleep(0.1)
                self.assertIsNotNone(crashed)
                self.assertEqual(crashed.state, "failed")
                self.assertEqual(crashed.exit_code, 23)
                self.assertEqual(session.get_info("fixture-demo")["status"], "RUNNING")
                survivor = session.registry.load(survivor_id)
                self.assertTrue(process_matches(survivor.keeper_pid, survivor.keeper_created_at))
                self.assertTrue(process_matches(survivor.root_pid, survivor.root_created_at))
            finally:
                self._stop_owned_fixture_runs(session, run_ids)

    def test_explicit_recover_of_one_orphan_preserves_sibling(self):
        if os.name != "nt":
            self.skipTest("Windows process isolation fixture")
        with tempfile.TemporaryDirectory(prefix="mra-recover-") as temp:
            root = Path(temp)
            session = self._new_session(root)
            run_ids = []
            try:
                for index in range(2):
                    started, message = session.start(
                        _runner(root, _command("import time;time.sleep(60)"),
                                args=[f"--profile={index}"]),
                        wait_for_ready=True,
                    )
                    self.assertTrue(started, message)
                    run_ids.append(_run_id(message))
                first = session.registry.load(run_ids[0])
                second = session.registry.load(run_ids[1])
                self.assertTrue(process_matches(first.keeper_pid, first.keeper_created_at))
                self.assertTrue(process_matches(second.keeper_pid, second.keeper_created_at))
                session.registry.update(first.run_id, state="orphaned")
                success, message = session.recover_orphaned_run(first.run_id)
                self.assertTrue(success, message)
                self.assertEqual(session.registry.load(first.run_id).state, "stopped")
                latest = session.registry.load(second.run_id)
                self.assertTrue(process_matches(latest.keeper_pid, latest.keeper_created_at))
                self.assertTrue(process_matches(latest.root_pid, latest.root_created_at))
            finally:
                self._stop_owned_fixture_runs(session, run_ids)


if __name__ == "__main__":
    unittest.main()
