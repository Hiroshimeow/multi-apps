from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from lib.core import AppController


class FakeSubprocessSessionManager:
    def __init__(self, record, *, stop_result=(True, "Stopped."), start_result=(True, "Started.")):
        self.registry = MagicMock()
        self.registry.load.return_value = record
        self.stop_result = stop_result
        self.start_result = start_result
        self.stopped = []
        self.started = []

    def stop_run(self, run_id):
        self.stopped.append(run_id)
        return self.stop_result

    def start(self, runner, *, wait_for_ready=False):
        self.started.append((runner, wait_for_ready))
        return self.start_result


class RestartRunTests(unittest.TestCase):
    def _controller(self, record):
        controller = AppController.__new__(AppController)
        controller.config_manager = MagicMock()
        controller.config_manager.get_app.return_value = {
            "id": "demo",
            "name": "Demo",
            "path": "C:/new/default/path",
            "command": "python default.py",
            "args": ["--default"],
            "multi_run": True,
        }
        controller.config = {"global": {"python": "python"}}
        controller.session_manager = FakeSubprocessSessionManager(record)
        return controller

    def test_restart_reuses_exact_persisted_run_configuration(self):
        record = SimpleNamespace(
            run_id="run-123",
            app_id="demo",
            path="D:/instances/tenant-a",
            command="uv run server.py",
            args=["--port", "8123", "--tenant", "a"],
            environment="launcher",
            close_timeout=17.0,
        )
        controller = self._controller(record)

        with patch("lib.core.SubprocessSessionManager", FakeSubprocessSessionManager):
            self.assertTrue(controller.restart_run("Demo", "run-123"))

        self.assertEqual(controller.session_manager.stopped, ["run-123"])
        self.assertEqual(len(controller.session_manager.started), 1)
        runner, wait_for_ready = controller.session_manager.started[0]
        self.assertFalse(wait_for_ready)
        self.assertEqual(runner.get_workdir(), "D:/instances/tenant-a")
        self.assertEqual(runner.app_config["command"], "uv run server.py")
        self.assertEqual(runner.app_config["args"], ["--port", "8123", "--tenant", "a"])
        self.assertEqual(runner.app_config["environment"], "launcher")
        self.assertEqual(runner.app_config["close_timeout"], 17.0)

    def test_restart_rejects_run_owned_by_another_app(self):
        record = SimpleNamespace(run_id="foreign", app_id="another-app")
        controller = self._controller(record)

        with patch("lib.core.SubprocessSessionManager", FakeSubprocessSessionManager):
            self.assertFalse(controller.restart_run("Demo", "foreign"))

        self.assertEqual(controller.session_manager.stopped, [])
        self.assertEqual(controller.session_manager.started, [])

    def test_restart_does_not_start_when_stop_fails(self):
        record = SimpleNamespace(run_id="run-123", app_id="demo")
        controller = self._controller(record)
        controller.session_manager.stop_result = (False, "Could not stop safely")

        with patch("lib.core.SubprocessSessionManager", FakeSubprocessSessionManager):
            self.assertFalse(controller.restart_run("Demo", "run-123"))

        self.assertEqual(controller.session_manager.stopped, ["run-123"])
        self.assertEqual(controller.session_manager.started, [])


if __name__ == "__main__":
    unittest.main()
