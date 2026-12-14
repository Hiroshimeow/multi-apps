from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from lib.runners.command_runner import CommandRunner
from lib.runtime.process_identity import process_matches
from lib.runtime.stop_signal import request_stop_signal, stop_signal_path
from lib.session.subprocess_session import SubprocessSessionManager


class StopMarkerTests(unittest.TestCase):
    def test_request_marker_is_run_scoped_and_idempotent(self):
        with tempfile.TemporaryDirectory() as temp:
            path = request_stop_signal(temp, "run-123")
            self.assertTrue(path.is_file())
            self.assertEqual(path, request_stop_signal(temp, "run-123"))
            self.assertNotEqual(path, stop_signal_path(temp, "run-124"))

    def test_invalid_run_id_cannot_escape_runtime(self):
        with tempfile.TemporaryDirectory() as temp:
            for value in ("", "../other", "a/b", "a\\b", ".."):
                with self.subTest(value=value):
                    with self.assertRaises(ValueError):
                        stop_signal_path(temp, value)

    @unittest.skipUnless(os.name == "nt", "Windows named-pipe fallback")
    def test_live_keeper_consumes_fallback_if_stop_ipc_times_out(self):
        with tempfile.TemporaryDirectory(prefix="mra-stop-marker-") as temp:
            root = Path(temp)
            session = SubprocessSessionManager({
                "_config_dir": str(root), "log_dir": str(root / "logs"),
            })
            command = subprocess.list2cmdline([
                sys.executable, "-c", "import time;time.sleep(30)"
            ])
            runner = CommandRunner({
                "id": "stop-marker-test", "name": "Stop Marker",
                "path": str(root), "command": command, "args": [],
                "multi_run": False, "close_timeout": 0.3,
            }, {})
            success, message = session.start(runner, wait_for_ready=True)
            self.assertTrue(success, message)
            records = session.registry.list_records()
            self.assertEqual(len(records), 1)
            rec = records[0]
            self.assertTrue(process_matches(rec.keeper_pid, rec.keeper_created_at))
            try:
                with patch.object(
                    session.client, "stop", side_effect=TimeoutError("pipe is busy")
                ):
                    stopped, result = session.stop_run(rec.run_id)
                self.assertTrue(stopped, result)
                after = session.registry.load(rec.run_id)
                self.assertEqual(after.state, "stopped")
                self.assertFalse(process_matches(after.keeper_pid, after.keeper_created_at))
                self.assertFalse(process_matches(after.root_pid, after.root_created_at))
                self.assertFalse(stop_signal_path(session.runtime_dir, rec.run_id).exists())
            finally:
                latest = session.registry.load(rec.run_id)
                if latest and (
                    process_matches(latest.keeper_pid, latest.keeper_created_at)
                    or process_matches(latest.root_pid, latest.root_created_at)
                ):
                    from lib.runtime.orphan_recovery import release_verified_orphan
                    latest.state = "orphaned"
                    release_verified_orphan(latest)


if __name__ == "__main__":
    unittest.main()
