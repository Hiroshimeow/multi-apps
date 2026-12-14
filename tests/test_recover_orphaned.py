from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PyQt6.QtCore import QPoint
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMessageBox

from lib.runtime.orphan_recovery import release_verified_orphan
from lib.session.subprocess_session import SubprocessSessionManager
from lib.ui.app_context_popup import AppContextPopup
from lib.ui.lifecycle_commands import BackgroundCommandExecutor, LifecycleCommandController

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def wait_until(predicate, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    QApplication.processEvents()
    return bool(predicate())


class RecoveryUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_recover_action_only_present_for_orphan(self):
        popup = AppContextPopup()
        recover = MagicMock()
        try:
            args = dict(
                anchor=QPoint(100, 100),
                run_callback=MagicMock(), run_enabled=False,
                terminal_callback=MagicMock(), terminal_enabled=True,
            )
            popup.show_actions(**args)
            self.assertTrue(popup.recover_button.isHidden())
            popup.show_actions(
                **args, recover_callback=recover, recover_enabled=True
            )
            self.assertTrue(popup.recover_button.isVisible())
            popup.recover_button.click()
            recover.assert_called_once()
        finally:
            popup.hide()
            popup.deleteLater()

    def test_lifecycle_worker_interprets_tuple_failure_correctly(self):
        executor = BackgroundCommandExecutor(max_pending=2)
        results = []
        executor.finished.connect(lambda key, ok, value: results.append((key, ok, value)))
        try:
            self.assertTrue(executor.submit("a", lambda: (False, "rejected")))
            self.assertTrue(wait_until(lambda: bool(results)))
            self.assertFalse(results[0][1])
        finally:
            executor.shutdown()

    def test_100_pending_stops_are_accepted_on_one_bounded_worker(self):
        executor = BackgroundCommandExecutor(max_pending=256)
        controller = LifecycleCommandController(executor=executor)
        release = threading.Event()
        managers = []
        for i in range(100):
            mgr = SimpleNamespace(
                app_id=f"app-{i}", name=f"App {i}",
                stop_entire_app=lambda: release.wait(timeout=2),
            )
            managers.append(mgr)
        try:
            self.assertEqual(controller.request_stop_all(managers), 100)
            self.assertEqual(len(controller.pending_ids()), 100)
        finally:
            release.set()
            self.assertTrue(wait_until(lambda: not controller.pending_ids(), 5.0))
            controller.shutdown()
            executor.shutdown()


class RecoveryGuardTests(unittest.TestCase):
    def _record(self):
        return SimpleNamespace(
            run_id="run-1", app_id="demo", state="orphaned",
            keeper_pid=125, keeper_created_at=45.0,
            root_pid=325, root_created_at=46.0,
        )

    def test_invalid_keeper_command_never_gets_terminated(self):
        if os.name != "nt":
            self.skipTest("Windows-only recovery")
        fake = MagicMock()
        fake.cmdline.return_value = ["python.exe", "unrelated.py"]
        with patch(
            "lib.runtime.orphan_recovery._verified_process",
            side_effect=[fake, None],
        ):
            ok, message = release_verified_orphan(self._record())
        self.assertFalse(ok)
        self.assertIn("unverified", message.lower())
        fake.terminate.assert_not_called()

    def test_stale_orphan_is_cleared_only_when_both_identities_dead(self):
        session = SubprocessSessionManager.__new__(SubprocessSessionManager)
        record = self._record()
        session.registry = MagicMock()
        session.registry.load.return_value = record
        with patch.object(session, "_record_processes_alive", return_value=(False, False)):
            ok, message = session.recover_orphaned_run("run-1")
        self.assertTrue(ok, message)
        session.registry.update.assert_called_once_with("run-1", state="stopped")

    def test_failed_recovery_preserves_orphan_state(self):
        session = SubprocessSessionManager.__new__(SubprocessSessionManager)
        session.registry = MagicMock()
        session.registry.load.return_value = self._record()
        with (
            patch.object(session, "_record_processes_alive", return_value=(True, True)),
            patch("lib.session.subprocess_session.release_verified_orphan", return_value=(False, "Unsafe identity")),
        ):
            ok, message = session.recover_orphaned_run("run-1")
        self.assertFalse(ok)
        self.assertIn("Unsafe identity", message)
        session.registry.update.assert_not_called()


if __name__ == "__main__":
    unittest.main()
