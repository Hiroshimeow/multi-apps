from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import yaml
from PyQt6.QtWidgets import QApplication
from PyQt6.QtGui import QIcon

from multi import SystemTrayApp


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def wait_until(predicate, timeout=8.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.03)
    return bool(predicate())


class LiveProfileAutoStartTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_parent_true_profile_false_suppresses_only_that_child(self):
        if os.name != "nt":
            self.skipTest("Windows launcher integration fixture")
        with tempfile.TemporaryDirectory(prefix="mra-profile-override-") as temp:
            root = Path(temp)
            config = root / "setting.yaml"
            command = subprocess.list2cmdline([
                sys.executable, "-c", "import time;time.sleep(60)"
            ])
            config.write_text(yaml.safe_dump({
                "global": {"log_dir": str(root / "logs")},
                "apps": [{
                    "id": "demo", "name": "Demo",
                    "path": str(root), "command": command, "args": [],
                    "multi_run": True, "args_edit": True,
                    "auto_start": True,
                    "profiles": [
                        {"id": "p8001", "args": ["--port 8001"], "auto_start": False},
                        {"id": "p8002", "args": ["--port 8002"]},
                    ],
                }],
            }, sort_keys=False), encoding="utf-8")
            tray = SystemTrayApp(
                QIcon(), config_path=str(config),
                launcher_argv=("multi.py", "--config", str(config)),
            )
            tray.auto_start_timer.stop()
            try:
                tray.auto_start_apps()
                self.assertTrue(wait_until(
                    lambda: len(tray.controller.get_app_runs("Demo")) == 1
                    and tray.controller.get_app_runs("Demo")[0]["status"]
                    in ("RUNNING", "STARTING")
                ))
                runs = tray.controller.get_app_runs("Demo")
                self.assertEqual(
                    {tuple(item["args"]) for item in runs}, {("--port 8002",)}
                )
                self.assertTrue(wait_until(
                    lambda: not tray.lifecycle_controller.pending_ids()
                ))
                tray.auto_start_apps()
                self.assertEqual(len(tray.controller.get_app_runs("Demo")), 1)
            finally:
                tray.controller.stop_all()
                tray.shutdown_ui()
                tray.log_popup.deleteLater()
                tray.app_context_popup.deleteLater()
                tray.tray_panel.deleteLater()
                tray.hide()
                tray.deleteLater()
                QApplication.processEvents()

    def test_startup_launches_two_distinct_saved_profiles(self):
        if os.name != "nt":
            self.skipTest("Windows launcher integration fixture")
        with tempfile.TemporaryDirectory(prefix="mra-profiles-") as temp:
            root = Path(temp)
            config = root / "setting.yaml"
            command = subprocess.list2cmdline([
                sys.executable, "-c", "import time;time.sleep(60)"
            ])
            config.write_text(yaml.safe_dump({
                "global": {"log_dir": str(root / "logs")},
                "apps": [{
                    "id": "demo", "name": "Demo",
                    "path": str(root),
                    "command": command,
                    "args": [],
                    "multi_run": True,
                    "args_edit": True,
                    "auto_start": False,
                    "profiles": [
                        {"id": "p8001", "args": ["--port 8001"], "auto_start": True},
                        {"id": "p8002", "args": ["--port 8002"], "auto_start": True},
                    ],
                }],
            }, sort_keys=False), encoding="utf-8")
            tray = SystemTrayApp(
                QIcon(), config_path=str(config),
                launcher_argv=("multi.py", "--config", str(config)),
            )
            tray.auto_start_timer.stop()
            try:
                tray.auto_start_apps()
                self.assertTrue(wait_until(
                    lambda: len(tray.controller.get_app_runs("Demo")) == 2
                    and all(
                        info["status"] in ("RUNNING", "STARTING")
                        for info in tray.controller.get_app_runs("Demo")
                    )
                ))
                runs = tray.controller.get_app_runs("Demo")
                self.assertEqual(
                    {tuple(item["args"]) for item in runs},
                    {("--port 8001",), ("--port 8002",)},
                )
                self.assertEqual(len({item["run_id"] for item in runs}), 2)
                self.assertTrue(wait_until(lambda: not tray.lifecycle_controller.pending_ids()))
                tray.auto_start_apps()
                self.assertEqual(len(tray.controller.get_app_runs("Demo")), 2)
            finally:
                tray.controller.stop_all()
                tray.shutdown_ui()
                tray.log_popup.deleteLater()
                tray.app_context_popup.deleteLater()
                tray.tray_panel.deleteLater()
                tray.hide()
                tray.deleteLater()
                QApplication.processEvents()


if __name__ == "__main__":
    unittest.main()
