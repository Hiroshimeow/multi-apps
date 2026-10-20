from __future__ import annotations

import multiprocessing
import io
import os
import shlex
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from lib.core import AppController
from lib.runners.command_runner import CommandRunner
from lib.runtime.models import RunRecord
from lib.runtime.process_identity import get_process_created_at, process_matches
from lib.runtime.registry import RuntimeRegistry
from lib.session.subprocess_session import (
    STARTING_IPC_GRACE_SECONDS,
    SubprocessSessionManager,
)
from lib.ui.log_reader import BoundedLogReader
from multi import AppManager, SystemTrayApp


class _ProcessLaunchClient:
    def launch_keeper(self, _run_id):
        return os.getpid(), get_process_created_at(os.getpid())

    def reap_finished(self):
        return None


def _hold_app_lock_worker(root: str, gate, events) -> None:
    registry = RuntimeRegistry(Path(root) / ".runtime")
    gate.wait(10)
    with registry.app_lock("demo"):
        events.put(("enter", os.getpid(), time.monotonic()))
        time.sleep(0.25)
        events.put(("exit", os.getpid(), time.monotonic()))


def _start_process_worker(
    root: str,
    multi_run: bool,
    ready,
    gate,
    release,
    results,
) -> None:
    path = Path(root)
    session = SubprocessSessionManager(
        {"_config_dir": str(path), "log_dir": str(path / "logs")}
    )
    session.client = _ProcessLaunchClient()
    runner = SimpleNamespace(
        name="Demo",
        app_config={
            "id": "demo",
            "name": "Demo",
            "command": "python -c pass",
            "args": [],
            "multi_run": multi_run,
            "close_timeout": 1.0,
        },
        get_workdir=lambda: str(path),
    )
    ready.put(os.getpid())
    gate.wait(10)
    results.put(session.start(runner, wait_for_ready=False))
    release.wait(10)


class _LaunchClient:
    def __init__(self, release: threading.Event | None = None):
        self.release = release
        self.calls: list[str] = []
        self.first_launch = threading.Event()
        self._lock = threading.Lock()

    def launch_keeper(self, run_id):
        with self._lock:
            self.calls.append(run_id)
            call_number = len(self.calls)
        self.first_launch.set()
        if self.release is not None:
            self.release.wait(5)
        return 1000 + call_number, 100.0 + call_number

    def reap_finished(self):
        return None

    def wait_for_reap(self, _run_id, timeout=2.0):
        return True


class IndexedLifecycleTests(unittest.TestCase):
    def _session(self, root: Path) -> SubprocessSessionManager:
        return SubprocessSessionManager(
            {"_config_dir": str(root), "log_dir": str(root / "logs")}
        )

    @staticmethod
    def _runner(root: Path, *, multi_run: bool = False):
        return SimpleNamespace(
            name="Demo",
            app_config={
                "id": "demo",
                "name": "Demo",
                "command": "python -c pass",
                "args": [],
                "multi_run": multi_run,
                "close_timeout": 1.0,
            },
            get_workdir=lambda: str(root),
        )

    def test_two_concurrent_non_multi_starts_create_one_reservation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            session_a = self._session(root)
            session_b = self._session(root)
            release = threading.Event()
            client = _LaunchClient(release)
            session_a.client = client
            session_b.client = client
            runner = self._runner(root)
            barrier = threading.Barrier(3)
            results = []

            def start(session):
                barrier.wait()
                results.append(session.start(runner, wait_for_ready=False))

            threads = [
                threading.Thread(target=start, args=(session_a,)),
                threading.Thread(target=start, args=(session_b,)),
            ]
            for thread in threads:
                thread.start()
            barrier.wait()
            self.assertTrue(client.first_launch.wait(2))
            release.set()
            for thread in threads:
                thread.join(15)
                self.assertFalse(thread.is_alive(), "Concurrent start did not finish")

            records = session_a.registry.list_records()
            self.assertEqual(len(records), 1)
            self.assertEqual(len(client.calls), 1)
            self.assertEqual(sum(1 for ok, _message in results if ok), 1)
            self.assertEqual(sum(1 for ok, _message in results if not ok), 1)

    def test_late_session_construction_preserves_fresh_start_reservation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            first = self._session(root)
            release = threading.Event()
            client = _LaunchClient(release)
            first.client = client
            runner = self._runner(root)
            first_result = []
            thread = threading.Thread(
                target=lambda: first_result.append(
                    first.start(runner, wait_for_ready=False)
                )
            )
            thread.start()
            self.assertTrue(client.first_launch.wait(2))

            try:
                late = self._session(root)
                records = late.registry.list_records()
                self.assertEqual(len(records), 1)
                self.assertEqual(records[0].state, "starting")
                self.assertEqual(records[0].keeper_pid, 0)

                late.client = _LaunchClient()
                second_result = late.start(runner, wait_for_ready=False)
                self.assertFalse(second_result[0], second_result)
                self.assertEqual(len(late.registry.list_records()), 1)
            finally:
                release.set()
                thread.join(5)

            self.assertFalse(thread.is_alive())
            self.assertEqual(len(first_result), 1)
            self.assertTrue(first_result[0][0], first_result)

    def test_abandoned_zero_identity_starting_record_stops_after_grace(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            registry = RuntimeRegistry(root / ".runtime")
            registry.save(
                RunRecord.create(
                    app_id="demo",
                    path=str(root),
                    command="python -c pass",
                    run_id="abandoned-run",
                )
            )

            with patch.object(
                SubprocessSessionManager,
                "_record_age_seconds",
                return_value=STARTING_IPC_GRACE_SECONDS + 1.0,
            ):
                session = self._session(root)

            record = session.registry.load("abandoned-run")
            self.assertIsNotNone(record)
            self.assertEqual(record.state, "stopped")

    def test_app_lock_serializes_cross_process_holders(self):
        context = multiprocessing.get_context("spawn")
        with tempfile.TemporaryDirectory() as temp_dir:
            gate = context.Event()
            events = context.Queue()
            processes = [
                context.Process(
                    target=_hold_app_lock_worker,
                    args=(temp_dir, gate, events),
                )
                for _ in range(2)
            ]
            for process in processes:
                process.start()
            gate.set()
            for process in processes:
                process.join(10)
                if process.is_alive():
                    process.terminate()
                self.assertEqual(process.exitcode, 0)

            timeline = [events.get(timeout=2) for _ in range(4)]
            intervals = {}
            for event, pid, timestamp in timeline:
                intervals.setdefault(pid, {})[event] = timestamp
            ordered = sorted(intervals.values(), key=lambda value: value["enter"])
            self.assertGreaterEqual(
                ordered[1]["enter"],
                ordered[0]["exit"],
                timeline,
            )

    def test_cross_process_start_sources_share_the_same_reservation_boundary(self):
        context = multiprocessing.get_context("spawn")
        for multi_run, expected_records, expected_successes in (
            (False, 1, 1),
            (True, 2, 2),
        ):
            with self.subTest(multi_run=multi_run), tempfile.TemporaryDirectory() as temp_dir:
                ready = context.Queue()
                gate = context.Event()
                release = context.Event()
                results = context.Queue()
                processes = [
                    context.Process(
                        target=_start_process_worker,
                        args=(temp_dir, multi_run, ready, gate, release, results),
                    )
                    for _ in range(2)
                ]
                for process in processes:
                    process.start()
                ready_pids = [ready.get(timeout=10) for _ in processes]
                self.assertEqual(len(set(ready_pids)), 2)
                gate.set()
                outcomes = [results.get(timeout=10) for _ in processes]
                release.set()
                for process in processes:
                    process.join(15)
                    if process.is_alive():
                        process.terminate()
                    self.assertEqual(process.exitcode, 0)
                registry = self._session(Path(temp_dir)).registry
                records = registry.list_records()
                diagnostics = {
                    "outcomes": outcomes,
                    "records": [record.to_dict() for record in records],
                    "locks": [path.name for path in registry.locks_dir.glob("*.lock")],
                }
                self.assertEqual(
                    len(records),
                    expected_records,
                    diagnostics,
                )
                self.assertEqual(
                    sum(1 for ok, _message in outcomes if ok),
                    expected_successes,
                    diagnostics,
                )

    def test_two_concurrent_multi_run_starts_create_two_runs(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            session_a = self._session(root)
            session_b = self._session(root)
            client = _LaunchClient()
            session_a.client = client
            session_b.client = client
            runner = self._runner(root, multi_run=True)
            barrier = threading.Barrier(3)
            results = []

            def start(session):
                barrier.wait()
                results.append(session.start(runner, wait_for_ready=False))

            threads = [
                threading.Thread(target=start, args=(session_a,)),
                threading.Thread(target=start, args=(session_b,)),
            ]
            for thread in threads:
                thread.start()
            barrier.wait()
            for thread in threads:
                thread.join(5)

            records = session_a.registry.list_records()
            self.assertEqual(len(records), 2)
            self.assertEqual(len(client.calls), 2)
            self.assertTrue(all(ok for ok, _message in results))

    def test_snapshot_reconcile_and_stop_use_index_candidates_without_history_scan(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            session = self._session(root)
            session.registry.save(
                RunRecord.create(
                    app_id="demo",
                    path=str(root),
                    command="python -c pass",
                    run_id="run-1",
                )
            )
            session.registry.update(
                "run-1",
                state="orphaned",
                root_pid=222,
                root_created_at=22.0,
            )

            with patch.object(
                session.registry,
                "list_records",
                side_effect=AssertionError("normal lifecycle enumerated history"),
            ), patch(
                "lib.session.subprocess_session.process_matches",
                side_effect=lambda pid, _created: int(pid) == 222,
            ):
                snapshot = session.get_status_snapshot(["demo"])
                info = session.get_info("demo")
                reconciled = session.reconcile("demo")
                stopped, message = session.stop("demo")

            self.assertEqual(snapshot["demo"]["status"], "ORPHANED")
            self.assertEqual(info["status"], "ORPHANED")
            self.assertEqual(reconciled[0].state, "orphaned")
            self.assertFalse(stopped)
            self.assertIn("orphaned", message)

    def test_failed_launch_remains_latest_without_history_scan(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            session = self._session(root)
            session.client = SimpleNamespace(
                launch_keeper=lambda _run_id: (_ for _ in ()).throw(RuntimeError("boom")),
                reap_finished=lambda: None,
            )

            with patch.object(
                session.registry,
                "list_records",
                wraps=session.registry.list_records,
            ) as history_scan:
                ok, message = session.start(self._runner(root), wait_for_ready=False)
                history_scan.reset_mock()
                info = session.get_info("demo")
                history_scan.assert_not_called()

            self.assertFalse(ok)
            self.assertIn("boom", message)
            self.assertEqual(info["status"], "STOPPED")
            self.assertEqual(info["state"], "failed")


class MultiRunSelectiveStopAndRowExpansionTests(unittest.TestCase):
    def _session(self, root: Path) -> SubprocessSessionManager:
        return SubprocessSessionManager(
            {"log_dir": str(root / "logs"), "_config_dir": str(root)}
        )

    def _sleep_command(self, seconds: int = 30) -> str:
        parts = [sys.executable, "-c", f"import time; time.sleep({seconds})"]
        return subprocess.list2cmdline(parts) if os.name == "nt" else shlex.join(parts)

    def test_multi_run_snapshot_exposes_individual_runs_and_selective_stop_kills_only_target(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            session = self._session(root)
            app = {
                "id": "worker",
                "name": "Worker",
                "path": str(root),
                "command": self._sleep_command(30),
                "args": [],
                "multi_run": True,
                "close_timeout": 0.5,
            }
            try:
                ok1, msg1 = session.start(CommandRunner(app, {}), wait_for_ready=True)
                ok2, msg2 = session.start(CommandRunner(app, {}), wait_for_ready=True)
                self.assertTrue(ok1, msg1)
                self.assertTrue(ok2, msg2)

                info = session.get_info("worker")
                self.assertEqual(info["status"], "RUNNING")
                self.assertEqual(info["instances"], 2)
                runs = info.get("runs") or []
                self.assertEqual(len(runs), 2)
                self.assertEqual([r["instance_index"] for r in runs], [1, 2])
                run_1, run_2 = runs[0], runs[1]
                self.assertNotEqual(run_1["run_id"], run_2["run_id"])
                self.assertNotEqual(run_1["pid"], run_2["pid"])

                stopped_ok, stopped_msg = session.stop("worker", run_id=run_1["run_id"])
                self.assertTrue(stopped_ok, stopped_msg)

                after_info = session.get_info("worker")
                self.assertEqual(after_info["status"], "RUNNING")
                self.assertEqual(after_info["instances"], 1)
                remaining_runs = after_info.get("runs") or []
                self.assertEqual(len(remaining_runs), 1)
                self.assertEqual(remaining_runs[0]["run_id"], run_2["run_id"])
                self.assertTrue(
                    process_matches(run_2["pid"], run_2["root_created_at"])
                )
                self.assertFalse(
                    process_matches(run_1["pid"], run_1["root_created_at"])
                )
            finally:
                session.stop("worker")

    def test_dashboard_expands_multi_run_active_instances_into_separate_rows(self):
        controller = MagicMock()
        app_cfg = {
            "id": "worker",
            "name": "Worker",
            "path": ".",
            "command": "python worker.py",
            "multi_run": True,
        }
        controller.config_manager.get_app.return_value = app_cfg
        controller.config_manager.get_log_dir.return_value = "/tmp/logs"
        base_mgr = AppManager(controller, "Worker")
        tray = SimpleNamespace(managers=[base_mgr])

        snapshot = {
            "worker": {
                "status": "RUNNING",
                "instances": 2,
                "runs": [
                    {
                        "run_id": "run-001",
                        "status": "RUNNING",
                        "pid": 1001,
                        "instances": 1,
                        "stdout_path": "/tmp/logs/worker/run-001.out.log",
                        "stderr_path": "/tmp/logs/worker/run-001.err.log",
                    },
                    {
                        "run_id": "run-002",
                        "status": "RUNNING",
                        "pid": 1002,
                        "instances": 1,
                        "stdout_path": "/tmp/logs/worker/run-002.out.log",
                        "stderr_path": "/tmp/logs/worker/run-002.err.log",
                    },
                ],
            }
        }
        specs = SystemTrayApp._build_row_managers(tray, snapshot)
        self.assertEqual(len(specs), 2)
        mgr_1, status_1 = specs[0]
        mgr_2, status_2 = specs[1]

        self.assertEqual(mgr_1.display_name, "Worker #1")
        self.assertEqual(mgr_2.display_name, "Worker #2")
        self.assertEqual(mgr_1.run_id, "run-001")
        self.assertEqual(mgr_2.run_id, "run-002")
        self.assertEqual(mgr_1.target_id, "worker:run-001")
        self.assertEqual(mgr_2.target_id, "worker:run-002")
        self.assertEqual(status_1["pid"], 1001)
        self.assertEqual(status_2["pid"], 1002)
        self.assertTrue(mgr_1.get_log_path("out").endswith("run-001.out.log"))
        self.assertTrue(mgr_2.get_log_path("out").endswith("run-002.out.log"))

        mgr_1.stop_all()
        controller.stop_app.assert_called_once_with("Worker", run_id="run-001")

    def test_instance_stop_error_never_retries_as_whole_app_stop(self):
        controller = MagicMock()
        controller.config_manager.get_app.return_value = {
            "id": "worker",
            "name": "Worker",
            "multi_run": True,
        }
        controller.stop_app.side_effect = TypeError("internal stop error")
        manager = AppManager(controller, "Worker", run_id="run-001", instance_index=1)

        with self.assertRaisesRegex(TypeError, "internal stop error"):
            manager.stop_all()

        controller.stop_app.assert_called_once_with("Worker", run_id="run-001")

    def test_unknown_named_app_does_not_stop_run_from_another_app(self):
        controller = AppController.__new__(AppController)
        controller.config_manager = MagicMock()
        controller.config_manager.get_app.return_value = None
        controller.config_manager.get_app_by_id.return_value = None
        controller.session_manager = MagicMock()

        with patch.object(controller, "stop_run", return_value=True) as global_stop:
            self.assertFalse(controller.stop_app("Typo", run_id="other-app-run"))

        global_stop.assert_not_called()
        controller.session_manager.stop.assert_not_called()

    def test_unsupported_backend_never_widens_targeted_stop(self):
        controller = AppController.__new__(AppController)
        controller.config_manager = MagicMock()
        controller.config_manager.get_app.return_value = {
            "id": "worker",
            "name": "Worker",
        }
        controller.session_manager = MagicMock()
        controller.session_manager.stop.return_value = (True, "Stopped")

        self.assertFalse(controller.stop_app("Worker", run_id="run-001"))
        controller.session_manager.stop.assert_not_called()

    def test_terminal_run_from_another_app_is_not_reported_as_stopped(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            session = self._session(root)
            record = RunRecord.create(
                app_id="other",
                path=str(root),
                command="python worker.py",
                run_id="other-stopped-run",
            )
            session.registry.save(record)
            session.registry.update(record.run_id, state="stopped")

            success, _message = session.stop("worker", run_id=record.run_id)

        self.assertFalse(success)

    def test_terminal_run_accepts_slugified_app_name(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            session = self._session(root)
            record = RunRecord.create(
                app_id="human-name",
                path=str(root),
                command="python worker.py",
                run_id="human-stopped-run",
            )
            session.registry.save(record)
            session.registry.update(record.run_id, state="stopped")

            success, message = session.stop("Human Name", run_id=record.run_id)

        self.assertTrue(success, message)

    def test_cli_status_shows_full_run_id_for_one_or_many_instances(self):
        from cli import main as cli_main

        controller = MagicMock()
        controller.list_apps.return_value = [
            {"id": "worker", "name": "Worker", "multi_run": True}
        ]
        run_ids = ("a" * 32, "b" * 32)
        for count in (1, 2):
            runs = [
                {"run_id": run_id, "status": "RUNNING", "pid": idx + 100}
                for idx, run_id in enumerate(run_ids[:count])
            ]
            controller.get_status_snapshot.return_value = {
                "worker": {"status": "RUNNING", "instances": count, "runs": runs}
            }
            output = io.StringIO()
            with (
                patch("cli.AppController", return_value=controller),
                patch.object(sys, "argv", ["cli.py", "status"]),
                redirect_stdout(output),
            ):
                cli_main()

            for run_id in run_ids[:count]:
                with self.subTest(count=count, run_id=run_id):
                    self.assertIn(run_id, output.getvalue())

    def test_lifecycle_refresh_keeps_colon_in_app_id(self):
        tray = SimpleNamespace(
            managers=[SimpleNamespace(app_id="team:worker")],
            _refresh_visible=MagicMock(),
        )

        SystemTrayApp._lifecycle_finished(tray, "team:worker:run-001", True, None)

        tray._refresh_visible.assert_called_once_with(("team:worker",))

    def test_controller_stop_app_with_run_id_stops_only_selected_instance(self):
        controller = AppController.__new__(AppController)
        app = {
            "id": "multi-demo",
            "name": "Multi Demo",
            "path": ".",
            "command": "python -c pass",
            "multi_run": True,
        }
        controller.config = {"global": {}}
        controller.config_manager = MagicMock()
        controller.config_manager.get_app.return_value = app
        controller.config_manager.get_app_by_id.return_value = app
        session = MagicMock(spec=SubprocessSessionManager)
        session.stop.return_value = (True, "Stopped.")
        controller.session_manager = session

        self.assertTrue(controller.stop_app("Multi Demo", run_id="run-abc"))
        session.stop.assert_called_once_with("multi-demo", run_id="run-abc")

    def test_bounded_log_reader_multi_slot_lru_cache_retains_multiple_files(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            out_path = root / "run1.out.log"
            err_path = root / "run1.err.log"
            out_path.write_text("stdout line\n", encoding="utf-8")
            err_path.write_text("stderr line\n", encoding="utf-8")

            reader = BoundedLogReader()
            snap_out_1 = reader.read(out_path)
            snap_err_1 = reader.read(err_path)
            snap_out_2 = reader.read(out_path)
            snap_err_2 = reader.read(err_path)

            self.assertIs(snap_out_1, snap_out_2)
            self.assertIs(snap_err_1, snap_err_2)
            self.assertEqual(snap_out_2.lines, ("stdout line",))
            self.assertEqual(snap_err_2.lines, ("stderr line",))

    def test_registry_prune_history_removes_excess_terminal_records_and_keeps_active_and_latest(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            registry = RuntimeRegistry(Path(temp_dir) / ".runtime")
            base = datetime.now(timezone.utc) - timedelta(hours=1)
            for idx in range(6):
                rec = RunRecord(
                    app_id="demo",
                    run_id=f"stopped-{idx}",
                    path="",
                    command="echo ok",
                    state="stopped",
                    created_at=(base + timedelta(minutes=idx)).isoformat(),
                    updated_at=(base + timedelta(minutes=idx)).isoformat(),
                )
                registry.save(rec)
            active_rec = RunRecord(
                app_id="demo",
                run_id="active-run",
                path="",
                command="echo ok",
                state="running",
                created_at=(base + timedelta(minutes=10)).isoformat(),
                updated_at=(base + timedelta(minutes=10)).isoformat(),
            )
            registry.save(active_rec)

            removed = registry.prune_history(keep_per_app=3)
            self.assertEqual(removed, 4)
            remaining_ids = {r.run_id for r in registry.list_records()}
            self.assertIn("active-run", remaining_ids)
            self.assertIn("stopped-5", remaining_ids)
            self.assertIn("stopped-4", remaining_ids)
            self.assertNotIn("stopped-0", remaining_ids)


if __name__ == "__main__":
    unittest.main()
