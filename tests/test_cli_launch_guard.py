from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import cli
from lib.runners.command_runner import CommandRunner
from lib.runtime.command_preflight import missing_windows_executable
from lib.session.subprocess_session import SubprocessSessionManager


class WindowsCommandPreflightTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows command preflight")
    def test_missing_executable_is_detected_without_spawn(self):
        self.assertIn(
            "command-that-does-not-exist-multi-run-apps",
            missing_windows_executable("command-that-does-not-exist-multi-run-apps"),
        )

    @unittest.skipUnless(os.name == "nt", "Windows command preflight")
    def test_existing_quoted_executable_is_allowed(self):
        self.assertIsNone(missing_windows_executable(f'"{sys.executable}" -c "pass"'))

    @unittest.skipUnless(os.name == "nt", "Windows command preflight")
    def test_shell_expressions_and_builtins_are_not_rejected(self):
        for command in ("echo hello", "set x=1", "broken || echo fallback",
                        "%COMSPEC% /c echo hi", "broken & echo hi"):
            with self.subTest(command=command):
                self.assertIsNone(missing_windows_executable(command))

    @unittest.skipUnless(os.name == "nt", "Windows command preflight")
    def test_relative_executable_uses_app_workdir(self):
        with tempfile.TemporaryDirectory() as temp:
            binary = Path(temp) / "test-entry.cmd"
            binary.write_text("@echo off\necho ready\n", encoding="utf-8")
            self.assertIsNone(missing_windows_executable(".\\test-entry.cmd", temp))
            self.assertIn("not found", missing_windows_executable(".\\not-here.cmd", temp))

    @unittest.skipUnless(os.name == "nt", "Windows command preflight")
    def test_synchronous_failure_creates_terminal_record_and_no_keeper(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manager = SubprocessSessionManager(
                {"_config_dir": str(root), "log_dir": str(root / "logs")}
            )
            runner = CommandRunner({
                "id": "broken-cli", "name": "Broken CLI",
                "path": str(root),
                "command": "command-that-does-not-exist-multi-run-apps",
                "args": [], "multi_run": False, "close_timeout": 0.2,
            }, {})
            success, message = manager.start(runner, wait_for_ready=True)
            self.assertFalse(success)
            self.assertIn("not found", message)
            records = manager.registry.list_records()
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].state, "failed")
            self.assertEqual(records[0].keeper_pid, 0)
            self.assertEqual(records[0].root_pid, 0)


class CliRestartSafetyTests(unittest.TestCase):
    def _run_cli(self, argv, controller):
        with (
            patch.object(sys, "argv", ["cli.py", *argv]),
            patch("cli.AppController", return_value=controller),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            return cli.main()

    def test_stop_failure_does_not_start_replacement(self):
        controller = MagicMock()
        controller.get_app_status.return_value = {"status": "RUNNING"}
        controller.stop_app.return_value = False
        with self.assertRaises(SystemExit) as caught:
            self._run_cli(["restart", "Demo"], controller)
        self.assertEqual(caught.exception.code, 1)
        controller.start_app.assert_not_called()

    def test_exact_run_id_uses_saved_per_run_restart(self):
        controller = MagicMock()
        controller.restart_run.return_value = True
        self._run_cli(["restart", "Demo", "--run-id", "run-123"], controller)
        controller.restart_run.assert_called_once_with("Demo", "run-123")
        controller.stop_app.assert_not_called()
        controller.start_app.assert_not_called()

    def test_stopped_app_restart_launches_without_stop(self):
        controller = MagicMock()
        controller.get_app_status.return_value = {"status": "STOPPED"}
        controller.start_app.return_value = True
        self._run_cli(["restart", "Demo"], controller)
        controller.start_app.assert_called_once_with("Demo", wait_for_ready=True)
        controller.stop_app.assert_not_called()


if __name__ == "__main__":
    unittest.main()
