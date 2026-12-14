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


class ProfileAutoStartTests(unittest.TestCase):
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
                "      - id: port-8001\n        args: --port 8001\n        auto_start: true\n"
                "      - id: port-8002\n        args: --port 8002\n        auto_start: false\n",
                encoding="utf-8",
            )
            profiles = ConfigManager(path).get_apps()[0]["profiles"]
            self.assertEqual(profiles[0]["args"], ["--port 8001"])
            self.assertTrue(profiles[0]["auto_start"])
            self.assertFalse(profiles[1]["auto_start"])

    def test_parent_true_with_one_disabled_and_one_inherited_child(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "setting.yaml"
            path.write_text(
                "apps:\n"
                "  - id: lantern\n    name: Lantern\n"
                "    command: uv run main.py\n    multi_run: true\n"
                "    auto_start: true\n    profiles:\n"
                "      - id: port-9999\n        args: [--port 9999]\n        auto_start: false\n"
                "      - id: port-9998\n        args: [--port 9998]\n",
                encoding="utf-8",
            )
            controller = AppController(path)
            app = controller.config_manager.get_app("Lantern")
            self.assertTrue(app["auto_start"])
            self.assertFalse(app["profiles"][0]["auto_start"])
            self.assertNotIn("auto_start", app["profiles"][1])
            self.assertTrue(controller.should_auto_start("Lantern"))

            manager = SimpleNamespace(
                name="Lantern",
                app_config=app,
                startup_auto_start_suppressed=False,
            )
            controller.get_app_runs = MagicMock(return_value=[])
            lifecycle = MagicMock()
            lifecycle.request_start_profile.return_value = True
            tray = SimpleNamespace(
                controller=controller, managers=[manager],
                lifecycle_controller=lifecycle,
                startup_auto_start_suppressed_ids=set(),
            )
            SystemTrayApp.auto_start_apps(tray)
            lifecycle.request_start_profile.assert_called_once_with(
                manager, app["profiles"][1]
            )
            # No additional base-app start even when parent auto_start=true.
            self.assertEqual(lifecycle.request_start_profile.call_count, 1)

    def test_explicit_child_override_and_unset_child_inherit(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "setting.yaml"
            path.write_text(
                "apps:\n"
                "  - id: lantern\n    name: Lantern\n"
                "    command: python main.py\n    auto_start: true\n"
                "    profiles:\n"
                "      - id: disabled\n        args: [--port 1]\n        auto_start: false\n"
                "      - id: enabled\n        args: [--port 2]\n        auto_start: true\n"
                "      - id: inherited\n        args: [--port 3]\n",
                encoding="utf-8",
            )
            app = ConfigManager(path).get_apps()[0]
            self.assertFalse(app["profiles"][0]["auto_start"])
            self.assertTrue(app["profiles"][1]["auto_start"])
            self.assertNotIn("auto_start", app["profiles"][2])

    def test_profile_selector_appears_only_for_multiple_saved_profiles(self):
        for count in (0, 1, 2, 4, 6):
            profiles = [
                {"id": f"port-{i}", "args": [f"--port {i}"],
                 "auto_start": i % 2 == 0}
                for i in range(count)
            ]
            with self.subTest(count=count):
                dialog = ArgsEditDialog({
                    "name": "Lantern", "command": "uv run main.py",
                    "args": [], "auto_start": True, "profiles": profiles,
                })
                try:
                    dialog.show()
                    QApplication.processEvents()
                    self.assertEqual(
                        dialog.profile_select.isVisible(), count >= 2
                    )
                    self.assertEqual(
                        dialog.profile_new_button.isVisible(), count == 1
                    )
                    self.assertEqual(dialog.profile_select.count(), min(count, 4) + 1)
                    if count:
                        self.assertEqual(
                            dialog.profile_id(), profiles[-1]["id"]
                        )
                    if count == 1:
                        dialog.profile_new_button.click()
                        self.assertIsNone(dialog.profile_id())
                        dialog.profile_new_button.click()
                        self.assertEqual(dialog.profile_id(), profiles[0]["id"])
                    elif count > 1:
                        dialog.profile_select.setCurrentIndex(0)
                        self.assertIsNone(dialog.profile_id())
                        dialog.args_input.setText("--port 9999")
                        self.assertIn("--port 9999", dialog.command_preview.text())
                finally:
                    dialog.close()
                    dialog.deleteLater()

    def test_inherited_child_auto_start_remains_unset_until_checkbox_edited(self):
        dialog = ArgsEditDialog({
            "name": "Lantern", "command": "uv run main.py",
            "auto_start": True, "args": [],
            "profiles": [{"id": "inherited", "args": ["--port 9999"]}],
        })
        try:
            self.assertEqual(dialog.profile_id(), "inherited")
            self.assertTrue(dialog.auto_start())
            self.assertIsNone(dialog.auto_start_setting())
            dialog.auto_start_checkbox.click()
            self.assertFalse(dialog.auto_start_setting())
            dialog.profile_new_button.click()
            self.assertIsNone(dialog.profile_id())
            self.assertTrue(dialog.auto_start_setting())
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_configuration_with_more_than_four_profiles_loads_only_latest(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "setting.yaml"
            path.write_text(yaml.safe_dump({
                "apps": [{
                    "id": "demo", "name": "Demo", "command": "python demo.py",
                    "multi_run": True,
                    "profiles": [
                        {"id": f"p{i}", "args": [f"--port {i}"]}
                        for i in range(6)
                    ],
                }]
            }), encoding="utf-8")
            profiles = ConfigManager(path).get_apps()[0]["profiles"]
            self.assertEqual(
                [item["id"] for item in profiles],
                ["p2", "p3", "p4", "p5"]
            )

    def test_dialog_has_inline_auto_start_and_saved_profile_select(self):
        app = {
            "name": "Lantern",
            "command": "uv run server.py",
            "args": [],
            "profiles": [
                {"id": "port-8001", "args": ["--port 8001"], "auto_start": True},
                {"id": "port-8002", "args": ["--port 8002"], "auto_start": False},
            ],
        }
        dialog = ArgsEditDialog(app)
        try:
            self.assertEqual(dialog.profile_id(), "port-8002")
            self.assertEqual(dialog.args_input.text(), "--port 8002")
            self.assertFalse(dialog.auto_start())
            dialog.profile_select.setCurrentIndex(1)
            self.assertEqual(dialog.args_input.text(), "--port 8001")
            self.assertTrue(dialog.auto_start())
            dialog.profile_select.setCurrentIndex(0)
            self.assertIsNone(dialog.profile_id())
            self.assertEqual(dialog.args_input.text(), "")
            self.assertFalse(dialog.auto_start())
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
            dialog.auto_start_setting.return_value = True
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
            self.assertTrue(manager.app_config["profiles"][0]["auto_start"])
            started.assert_called_once_with(
                "Lantern", wait_for_ready=False, args_override=["--port 9002"]
            )

    def test_startup_dispatches_only_missing_auto_profiles(self):
        app_config = {
            "multi_run": True,
            "profiles": [
                {"id": "port-8001", "args": ["--port 8001"], "auto_start": True},
                {"id": "port-8002", "args": ["--port 8002"], "auto_start": True},
                {"id": "port-8003", "args": ["--port 8003"], "auto_start": False},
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
