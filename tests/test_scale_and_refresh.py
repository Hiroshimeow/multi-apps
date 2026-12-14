from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

import yaml
from PyQt6.QtCore import QRect
from PyQt6.QtWidgets import QApplication
from PyQt6.QtGui import QIcon

from multi import SystemTrayApp
from lib.ui.inline_log_panel import InlineLogPanel
from lib.ui.runtime_refresh import RuntimeRefreshCoordinator


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class ScaleAndRefreshTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def test_100_configured_rows_and_keyed_child_reconciliation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = root / "setting.yaml"
            config.write_text(yaml.safe_dump({
                "global": {"log_dir": str(root / "logs")},
                "apps": [{
                    "id": f"app-{i}",
                    "name": f"App {i}",
                    "command": "python -c pass",
                    "path": str(root),
                    "multi_run": i == 0,
                    "auto_start": False,
                } for i in range(100)],
            }, sort_keys=False), encoding="utf-8")
            tray = SystemTrayApp(
                QIcon(), config_path=str(config),
                launcher_argv=("multi.py", "--config", str(config)),
            )
            tray.auto_start_timer.stop()
            try:
                self.assertEqual(len(tray.row_widgets), 100)
                untouched = {
                    row.manager.app_id: row
                    for row in tray.row_widgets
                    if row.manager.app_id != "app-0"
                }
                payload = {
                    "app-0": {
                        "status": "RUNNING", "instances": 2,
                        "runs": [
                            {
                                "run_id": "run-a", "status": "RUNNING",
                                "args": ["--port 8001"], "pid": 1,
                            },
                            {
                                "run_id": "run-b", "status": "RUNNING",
                                "args": ["--port 8002"], "pid": 2,
                            },
                        ],
                    },
                }
                specs = tray._build_row_managers(payload)
                tray._mount_row_specs(specs)
                QApplication.processEvents()
                self.assertEqual(len(tray.row_widgets), 101)
                for row in tray.row_widgets:
                    if row.manager.app_id in untouched:
                        self.assertIs(row, untouched[row.manager.app_id])
                children = [
                    row for row in tray.row_widgets
                    if row.manager.app_id == "app-0"
                ]
                self.assertEqual({row.run_id for row in children}, {"run-a", "run-b"})
                self.assertEqual(
                    tuple(row.btn_logs.text() for row in children),
                    ("Logs", "Logs"),
                )
                before = {row.run_id: row for row in children}
                payload["app-0"]["runs"] = [
                    {"run_id": "run-b", "status": "RUNNING",
                     "args": ["--port 8002"], "pid": 2}
                ]
                payload["app-0"]["instances"] = 1
                specs = tray._build_row_managers(payload)
                tray._mount_row_specs(specs)
                QApplication.processEvents()
                self.assertEqual(len(tray.row_widgets), 100)
                for row in tray.row_widgets:
                    if row.manager.app_id in untouched:
                        self.assertIs(row, untouched[row.manager.app_id])
            finally:
                tray.shutdown_ui()
                tray.log_popup.deleteLater()
                tray.app_context_popup.deleteLater()
                tray.tray_panel.deleteLater()
                tray.hide()
                tray.deleteLater()
                QApplication.processEvents()

    def test_refresh_callback_exception_does_not_kill_qt(self):
        with tempfile.TemporaryDirectory() as temp:
            calls = [0]
            def refresh():
                calls[0] += 1
                if calls[0] == 1:
                    raise RuntimeError("synthetic malformed run")
            coordinator = RuntimeRefreshCoordinator(temp, refresh, fallback_ms=100000)
            try:
                coordinator.start()
                coordinator.refresh_now()
                self.assertIn("synthetic malformed run", coordinator.last_error)
                coordinator.refresh_now()
                self.assertIsNone(coordinator.last_error)
                self.assertEqual(calls[0], 2)
            finally:
                coordinator.stop()
                coordinator.deleteLater()

    def test_log_metadata_stays_horizontal(self):
        panel = InlineLogPanel()
        try:
            panel.set_runtime_metadata({
                "port": "8002", "args": "--port 8002 --config example.yaml",
                "pid": "321", "run_id": "run-b",
                "command": "uv run worker.py --port 8002",
            })
            self.assertFalse(panel.meta_row.isHidden())
            self.assertEqual(panel.meta_row.layout().count(), 3)
            self.assertEqual(panel.meta_port.text(), "Port: 8002")
            self.assertEqual(panel.meta_pid.text(), "PID: 321")
            self.assertIn("Args:", panel.meta_args.text())
            self.assertIn("run-b", panel.meta_pid.toolTip())
        finally:
            panel.close()
            panel.deleteLater()


if __name__ == "__main__":
    unittest.main()
