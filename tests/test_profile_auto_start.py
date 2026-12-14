from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import yaml
from PyQt6.QtWidgets import QApplication, QDialog

from lib.config import ConfigManager
from lib.core import AppController
from multi import AppManager, ArgsEditDialog, SystemTrayApp

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class ProfileAutoRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def test_saved_profiles_are_loaded_by_config_manager(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "setting.yaml"
            path.write_text(
                "apps:\n"
                "  - id: lantern\n    name: Lantern\n"
                "    command: uv run server.py\n    args_edit: true\n"
                "    multi_run: true\n    profiles:\n"
                "      - id: port-8001\n        args: --port 8001\n        auto_run: true\n"
                "      - id: port-8002\n        args: --port 8002\n        auto_run: false\n",
                encoding="utf-8",
            )
            profiles = ConfigManager(path).get_apps()[0]["profiles"]
            self.assertEqual(profiles[0]["args"], ["--port 8001"])
            self.assertTrue(profiles[0]["auto_run"])
            self.assertFalse(profiles[1]["auto_run"])

    def test_dialog_has_inline_auto_run_and_saved_profile_select(self):
        app = {
            "name": "Lantern",
            "command": "uv run server.py",
            "args": [],
            "profiles": [
                {"id": "port-8001", "args": ["--port 8001"], "auto_run": True},
                {"id": "port-8002", "args": ["--port 8002"], "auto_run": False},
            ],
        }
        dialog = ArgsEditDialog(app)
        try:
            self.assertEqual(dialog.profile_id(), "port-8002")
            self.assertEqual(dialog.args_input.text(), "--port 8002")
            self.assertFalse(dialog.auto_run())
            dialog.profile_select.setCurrentIndex(1)
            self.assertEqual(dialog.args_input.text(), "--port 8001")
            self.assertTrue(dialog.auto_run())
            dialog.profile_select.setCurrentIndex(0)
            self.assertIsNone(dialog.profile_id())
            self.assertEqual(dialog.args_input.text(), "")
            self.assertFalse(dialog.auto_run())
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_manual_start_saves_profile_before_launch(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "setting.yaml"
            path.write_text(
                "apps:\n  - id: lantern\n    name: Lantern\n"
                "    command: python worker.py\n    args: []\n"
                "    multi_run: true\n    args_edit: true\n",
                encoding="utf-8",
            )
            controller = AppController(path)
            manager = AppManager(controller, "Lantern")
            dialog = MagicMock()
            dialog.exec.return_value = QDialog.DialogCode.Accepted
            dialog.args_override.return_value = ["--port 9002"]
            dialog.auto_run.return_value = True
            dialog.profile_id.return_value = None
            with (
                patch("multi.ArgsEditDialog", return_value=dialog),
                patch.object(controller, "start_app", return_value=True) as started,
            ):
                ok, _message = manager.launch(manual=True)
            self.assertTrue(ok)
            self.assertEqual(
                yaml.safe_load(path.read_text(encoding="utf-8"))["apps"][0]["profiles"][0]["args"],
                ["--port 9002"],
            )
            self.assertTrue(manager.app_config["profiles"][0]["auto_run"])
            started.assert_called_once_with(
                "Lantern", wait_for_ready=False, args_override=["--port 9002"]
            )

    def test_startup_dispatches_only_missing_auto_profiles(self):
        app_config = {
            "multi_run": True,
            "profiles": [
                {"id": "port-8001", "args": ["--port 8001"], "auto_run": True},
                {"id": "port-8002", "args": ["--port 8002"], "auto_run": True},
                {"id": "port-8003", "args": ["--port 8003"], "auto_run": False},
            ],
        }
        manager = SimpleNamespace(
            name="Lantern",
            app_config=app_config,
            startup_auto_start_suppressed=False,
        )
        controller = MagicMock()
        controller.get_app_runs.return_value = [
            {"status": "RUNNING", "args": ["--port 8001"]}
        ]
        lifecycle = MagicMock()
        lifecycle.request_start_profile.return_value = True
        tray = SimpleNamespace(
            controller=controller,
            managers=[manager],
            lifecycle_controller=lifecycle,
            startup_auto_start_suppressed_ids=set(),
        )
        SystemTrayApp.auto_start_apps(tray)
        lifecycle.request_start_profile.assert_called_once_with(
            manager, app_config["profiles"][1]
        )


if __name__ == "__main__":
    unittest.main()
