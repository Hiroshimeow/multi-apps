import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .base import BaseSessionManager
from ..config import slugify_app_id
from ..runtime.models import RUN_STATES, RunRecord
from ..runtime.command_preflight import missing_windows_executable
from ..runtime.process_client import ProcessClient
from ..runtime.process_identity import process_matches
from ..runtime.orphan_recovery import release_verified_orphan, keeper_identity_is_verified
from ..runtime.stop_signal import request_stop_signal
from ..runtime.registry import RuntimeRegistry

ACTIVE_STATES = frozenset({"starting", "running", "stopping"})
STARTING_IPC_GRACE_SECONDS = 10.0
STARTING_CLOCK_SKEW_TOLERANCE_SECONDS = 2.0
STARTING_STOP_RETRY_TIMEOUT = 3.0
STOP_IPC_RETRY_INTERVAL = 0.05


class SubprocessSessionManager(BaseSessionManager):
    def __init__(self, global_config):
        super().__init__(global_config)
        config_dir = Path(self.config.get("_config_dir") or os.getcwd()).resolve()
        self.runtime_dir = config_dir / ".runtime"
        self.registry = RuntimeRegistry(self.runtime_dir)
        self.project_root = Path(__file__).resolve().parents[2]
        self.client = ProcessClient(self.runtime_dir, self.project_root)
        self.reconcile()

    def _reap_client(self):
        reap = getattr(self.client, "reap_finished", None)
        if callable(reap):
            reap()

    def start(self, runner, *, wait_for_ready=False):
        app_id = str(runner.app_config.get("id") or slugify_app_id(runner.name))
        workdir = runner.get_workdir()
        if workdir and not os.path.isdir(workdir):
            return False, f"Path is not a directory: {workdir}"

        if runner.app_config.get("multi_run", False):
            record = self._create_start_record(runner, app_id, workdir)
            self.registry.save(record)
        else:
            with self.registry.app_lock(app_id):
                app_records = self._refresh_dead_active_records(app_id)
                active = [record for record in app_records if record.state in ACTIVE_STATES]
                orphaned = [record for record in app_records if record.state == "orphaned"]
                if active or orphaned:
                    if orphaned and not active:
                        return False, (
                            f"App '{runner.name}' has an orphaned run whose identity is uncertain."
                        )
                    return False, f"App '{runner.name}' is already running."
                record = self._create_start_record(runner, app_id, workdir)
                self.registry.save(record)

        run_id = record.run_id
        if wait_for_ready:
            # The keeper/Windows bootstrap can be alive before cmd.exe has even
            # attempted the requested executable. Reject obvious missing
            # executables before starting any processes, preserving a failed
            # registry record for CLI diagnostics and postmortem inspection.
            missing = missing_windows_executable(runner.build_command(), workdir)
            if missing:
                self.registry.update(run_id, state="failed", exit_code=127)
                return False, missing
        try:
            keeper_pid, keeper_created_at = self.client.launch_keeper(run_id)
            record.keeper_pid = keeper_pid
            record.keeper_created_at = keeper_created_at
            current = self.registry.update(
                run_id,
                keeper_pid=keeper_pid,
                keeper_created_at=keeper_created_at,
            )
            if current is None:
                raise RuntimeError(f"Run record disappeared: {run_id}")
        except Exception as exc:
            return self._recover_or_cleanup_start(record, exc)

        if current.state in {"failed", "stopped"}:
            return False, f"Keeper entered terminal state: {current.state}"
        if wait_for_ready:
            return self._wait_for_start_ready(current)
        return True, f"Accepted run {run_id}; starting with keeper PID {keeper_pid}"

    def _create_start_record(self, runner, app_id, workdir):
        run_id = uuid4().hex
        log_dir = self._log_dir() / app_id
        return RunRecord.create(
            app_id=app_id,
            run_id=run_id,
            path=workdir or "",
            command=runner.app_config["command"],
            args=list(runner.app_config.get("args") or []),
            environment=runner.app_config.get("environment", "app"),
            stdout_path=str(log_dir / f"{run_id}.out.log"),
            stderr_path=str(log_dir / f"{run_id}.err.log"),
            close_timeout=float(runner.app_config.get("close_timeout", 5.0)),
        )

    def _wait_for_start_ready(self, record):
        try:
            response = self.client.wait_until_ready(record.run_id)
        except Exception as exc:
            return self._recover_or_cleanup_start(record, exc)

        root_pid = int(response.get("root_pid") or 0)
        return True, f"Started run {record.run_id} with PID {root_pid}"

    def _recover_or_cleanup_start(self, record, error):
        self._reap_client()
        current = self.registry.load(record.run_id) or record
        if record.keeper_pid > 0 and record.keeper_created_at > 0:
            current.keeper_pid = record.keeper_pid
            current.keeper_created_at = record.keeper_created_at
        keeper_alive, root_alive = self._record_processes_alive(current)

        if keeper_alive:
            response = None
            try:
                response = self.client.status(current.run_id, timeout=0.5)
            except (ConnectionError, TimeoutError):
                pass

            if (
                response is not None
                and response.get("ok")
                and self._status_identity_matches(current, response)
            ):
                state = str(response.get("state") or "")
                root_pid = int(response.get("root_pid") or 0)
                root_created_at = float(response.get("root_created_at") or 0.0)
                tree_alive = bool(response.get("tree_alive", False))
                if root_pid > 0 and root_created_at > 0:
                    current.root_pid = root_pid
                    current.root_created_at = root_created_at
                    self.registry.update(
                        current.run_id,
                        keeper_pid=current.keeper_pid,
                        keeper_created_at=current.keeper_created_at,
                        root_pid=root_pid,
                        root_created_at=root_created_at,
                    )
                if (
                    state == "running"
                    and tree_alive
                    and process_matches(root_pid, root_created_at)
                ):
                    self.registry.update(
                        current.run_id,
                        state="running",
                        keeper_pid=current.keeper_pid,
                        keeper_created_at=current.keeper_created_at,
                        root_pid=root_pid,
                        root_created_at=root_created_at,
                        exit_code=response.get("exit_code"),
                    )
                    return True, f"Started run {current.run_id} with PID {root_pid}"
                if state in {"stopped", "failed"} and not tree_alive:
                    if self._wait_for_verified_exit(current, timeout=2.0):
                        return False, f"Keeper failed to start: {error}"

            stop_response = None
            try:
                stop_response = self.client.stop(current.run_id, timeout=1.0)
            except (ConnectionError, TimeoutError):
                pass
            if stop_response and stop_response.get("ok"):
                timeout = current.close_timeout + 5.0
                if self._wait_for_verified_exit(current, timeout=timeout):
                    self.registry.update(
                        current.run_id,
                        state="failed",
                        keeper_pid=current.keeper_pid,
                        keeper_created_at=current.keeper_created_at,
                    )
                    return False, f"Keeper failed to start: {error}"

            self._reap_client()
            latest = self.registry.load(current.run_id) or current
            keeper_alive, root_alive = self._record_processes_alive(latest)
            if not keeper_alive and not root_alive:
                self.registry.update(
                    latest.run_id,
                    state="failed",
                    keeper_pid=current.keeper_pid,
                    keeper_created_at=current.keeper_created_at,
                )
                return False, f"Keeper failed to start: {error}"
            self.registry.update(
                latest.run_id,
                state="orphaned",
                keeper_pid=current.keeper_pid,
                keeper_created_at=current.keeper_created_at,
            )
            return False, (
                f"Keeper readiness failed and cleanup could not be verified: {error}"
            )

        target_state = "orphaned" if root_alive else "failed"
        self.registry.update(
            current.run_id,
            state=target_state,
            keeper_pid=current.keeper_pid,
            keeper_created_at=current.keeper_created_at,
        )
        if target_state == "orphaned":
            return False, (
                f"Keeper failed and a managed process may still be alive: {error}"
            )
        return False, f"Keeper failed to start: {error}"

    def _wait_for_verified_exit(self, record, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self._reap_client()
            current = self.registry.load(record.run_id) or record
            keeper_alive, root_alive = self._record_processes_alive(current)
            if not keeper_alive and not root_alive:
                return True
            time.sleep(0.02)
        self._reap_client()
        current = self.registry.load(record.run_id) or record
        return not any(self._record_processes_alive(current))

    @staticmethod
    def _record_processes_alive(record):
        return (
            process_matches(record.keeper_pid, record.keeper_created_at),
            process_matches(record.root_pid, record.root_created_at),
        )

    def recover_orphaned_run(self, run_id: str):
        """Explicit, identity-verified repair for one orphaned process tree."""
        target_id = str(run_id or "").strip()
        record = self.registry.load(target_id)
        if record is None:
            return False, f"Run {target_id!r} not found"
        if record.state != "orphaned":
            return False, f"Run {target_id!r} is no longer Orphaned"
        # Recheck identities immediately before acting, not just via cached UI.
        keeper_alive, root_alive = self._record_processes_alive(record)
        if not keeper_alive and not root_alive:
            self.registry.update(record.run_id, state="stopped")
            return True, "Recovered stale orphan; no managed process remains"
        success, message = release_verified_orphan(record)
        if success:
            current = self.registry.load(record.run_id) or record
            if not any(self._record_processes_alive(current)):
                self.registry.update(record.run_id, state="stopped")
                return True, message
            return False, "Process identity still alive after recovery"
        return False, message

    def stop_run(self, run_id: str):
        """Stop one specific run instance without affecting sibling multi_run instances."""
        target_id = str(run_id or "").strip()
        if not target_id:
            return False, "Run ID is required."
        record = self.registry.load(target_id)
        if record is None:
            return False, f"Run '{target_id}' not found."
        record = self._reconcile_record(record)
        if record.state in {"stopped", "failed"}:
            self._reap_client()
            return True, f"Run {record.run_id} already stopped."
        return self._stop_records([record])

    def stop(self, app_name, *, run_id: str | None = None):
        if run_id is not None:
            target_id = str(run_id).strip()
            if not target_id:
                return False, "Run ID is required."
            self.reconcile(app_name)
            records = [
                rec
                for rec in self._records_for(
                    app_name,
                    states=set(ACTIVE_STATES).union({"orphaned"}),
                )
                if rec.run_id == target_id
            ]
            if not records:
                existing = self.registry.load(target_id)
                if (
                    existing is not None
                    and existing.app_id in {str(app_name), slugify_app_id(str(app_name))}
                    and existing.state in {"stopped", "failed"}
                ):
                    self._reap_client()
                    return True, "Stopped."
                return False, f"Run '{target_id}' not found in active sessions."
            return self._stop_records(records)

        self.reconcile(app_name)
        records = self._records_for(
            app_name, states=set(ACTIVE_STATES).union({"orphaned"})
        )
        if not records:
            return False, "App not found in session manager."
        return self._stop_records(records)

    def _stop_records(self, records):
        failures = []
        requested = []
        for record in records:
            if record.state == "orphaned":
                failures.append(
                    f"Run {record.run_id} is orphaned; refusing to stop an unverified process"
                )
                continue
            requested_record, error = self._request_stop_with_retry(record)
            if requested_record is None:
                if error == "_already_stopped":
                    continue
                failures.append(f"Run {record.run_id}: {error}")
                continue
            requested.append(requested_record)

        if requested:
            # Shutdown is normally immediate, but on a busy Windows host a
            # keeper can be closing its Job Object and committing its final
            # registry state after the child tree has already exited.
            # Leave a bounded extra grace window instead of claiming Stop
            # failed solely because the keeper is still finalizing.
            max_timeout = max(rec.close_timeout for rec in requested) + 9.0
            deadline = time.monotonic() + max_timeout
            pending = {rec.run_id: rec for rec in requested}
            while pending and time.monotonic() < deadline:
                self._reap_client()
                for run_id, record in list(pending.items()):
                    current = self.registry.load(run_id) or record
                    keeper_alive = process_matches(
                        current.keeper_pid, current.keeper_created_at
                    )
                    root_alive = process_matches(
                        current.root_pid, current.root_created_at
                    )
                    if not keeper_alive and not root_alive:
                        if current.state != "stopped":
                            self.registry.update(run_id, state="stopped")
                        self.client.wait_for_reap(run_id, timeout=1.0)
                        pending.pop(run_id, None)
                if pending:
                    time.sleep(0.02)

            self._reap_client()
            for run_id, record in pending.items():
                current = self.registry.load(run_id) or record
                alive = []
                if process_matches(current.keeper_pid, current.keeper_created_at):
                    alive.append("keeper")
                if process_matches(current.root_pid, current.root_created_at):
                    alive.append("root")
                if not alive:
                    if current.state != "stopped":
                        self.registry.update(run_id, state="stopped")
                    self.client.wait_for_reap(run_id, timeout=1.0)
                    continue
                failures.append(
                    f"Run {record.run_id} did not stop before timeout"
                    + (f" ({', '.join(alive)} still alive)" if alive else "")
                )
                self.client.wait_for_reap(run_id, timeout=1.0)

        if failures:
            return False, "; ".join(failures)
        return True, "Stopped."

    def _request_stop_with_retry(self, record):
        deadline = time.monotonic() + (
            STARTING_STOP_RETRY_TIMEOUT if record.state == "starting" else 1.0
        )
        last_error = None

        while True:
            self._reap_client()
            current = self.registry.load(record.run_id) or record
            keeper_alive, root_alive = self._record_processes_alive(current)
            if not keeper_alive:
                target_state = "orphaned" if root_alive else "stopped"
                self._update_if_changed(current, state=target_state)
                if root_alive:
                    return None, "keeper identity was lost while the root remained alive"
                return None, "keeper exited before Stop could be delivered"

            try:
                response = self.client.stop(current.run_id, timeout=0.5)
            except (ConnectionError, TimeoutError) as exc:
                last_error = exc
                self._reap_client()
                refreshed = self.registry.load(record.run_id) or current
                k_alive, r_alive = self._record_processes_alive(refreshed)
                if not k_alive and not r_alive and refreshed.state == "stopped":
                    return None, "_already_stopped"
                if time.monotonic() < deadline:
                    time.sleep(STOP_IPC_RETRY_INTERVAL)
                    continue
                # Windows named pipes can temporarily be unavailable during
                # many concurrent startup/registry writes. This exact keeper
                # identity was verified above. Let its own monitor consume a
                # per-run stop marker rather than marking it Orphaned or
                # killing by process image name.
                if os.name == "nt" and keeper_identity_is_verified(current):
                    try:
                        request_stop_signal(self.runtime_dir, current.run_id)
                    except OSError as marker_error:
                        last_error = marker_error
                    else:
                        return current, None
                self._transition_after_uncontrollable_stop(current)
                return None, (
                    "verified keeper did not expose Stop IPC before the retry timeout: "
                    f"{last_error}"
                )

            if response.get("ok"):
                latest = self.registry.load(current.run_id) or current
                return latest, None
            return None, response.get("message", "stop rejected")

    def _transition_after_uncontrollable_stop(self, record):
        latest = record
        for _ in range(3):
            self._reap_client()
            latest = self.registry.load(record.run_id) or latest
            keeper_alive, root_alive = self._record_processes_alive(latest)
            target_state = "orphaned" if keeper_alive or root_alive else "stopped"
            if latest.state in {"stopped", "failed"}:
                return latest
            updated = self.registry.update(
                latest.run_id,
                expected_updated_at=latest.updated_at,
                state=target_state,
            )
            if updated is None or updated.state == target_state:
                return updated
        return latest

    def is_running(self, app_name):
        return bool(self._active_records(app_name))

    def get_status_snapshot(self, app_ids):
        requested = tuple(dict.fromkeys(str(value) for value in app_ids))
        snapshot = {
            app_id: {"status": "STOPPED", "instances": 0}
            for app_id in requested
        }
        if not requested:
            return snapshot

        try:
            self.client.reap_finished()
        except Exception:
            logging.exception("Failed to reap a keeper while refreshing statuses")
        grouped = {app_id: [] for app_id in requested}
        candidate_to_requested = {}
        for app_id in requested:
            for candidate in {app_id, slugify_app_id(app_id)}:
                candidate_to_requested.setdefault(candidate, []).append(app_id)
        records = self.registry.indexed_records(
            candidate_to_requested,
            include_latest=True,
        )
        for record in records:
            for app_id in candidate_to_requested.get(record.app_id, ()):
                grouped[app_id].append(record)

        for app_id, app_records in grouped.items():
            try:
                snapshot[app_id] = self._status_from_records(
                    self._refresh_dead_records(app_records)
                )
            except Exception as exc:
                # A faulty run must not block status updates for sibling apps.
                run_ids = [record.run_id for record in app_records]
                logging.exception(
                    "Status refresh error app=%s run_ids=%s", app_id, run_ids
                )
                snapshot[app_id] = {
                    "status": "ERROR",
                    "instances": len(app_records),
                    "runs": [],
                    "error": f"{type(exc).__name__}: {exc}",
                }
        return snapshot

    def get_info(self, app_name):
        app_name = str(app_name)
        return self.get_status_snapshot((app_name,))[app_name]

    def get_active_runs(self, app_name=None):
        """Return per-instance status payloads for active/orphaned runs."""
        self._reap_client()
        if app_name is not None:
            info = self.get_info(app_name)
            return list(info.get("runs") or [])
        records = self._refresh_dead_records(
            self.registry.indexed_records(include_latest=False)
        )
        active_or_orphaned = [
            rec
            for rec in records
            if rec.state in ACTIVE_STATES or rec.state == "orphaned"
        ]
        active_or_orphaned.sort(key=lambda item: (item.created_at, item.run_id))
        by_app: dict[str, list[RunRecord]] = {}
        for rec in active_or_orphaned:
            by_app.setdefault(rec.app_id, []).append(rec)
        result = []
        for app_records in by_app.values():
            for idx, rec in enumerate(app_records, start=1):
                result.append(
                    self._run_info_payload(
                        rec,
                        self._state_to_status(rec.state),
                        1,
                        instance_index=idx,
                    )
                )
        return result

    @staticmethod
    def _state_to_status(state: str) -> str:
        return {
            "starting": "STARTING",
            "running": "RUNNING",
            "stopping": "STOPPING",
            "orphaned": "ORPHANED",
            "stopped": "STOPPED",
            "failed": "FAILED",
        }.get(state, state.upper())

    def _status_from_records(self, app_records):
        active_or_orphaned = [
            record
            for record in app_records
            if record.state in ACTIVE_STATES or record.state == "orphaned"
        ]
        active_or_orphaned.sort(key=lambda item: (item.created_at, item.run_id))
        run_payloads = [
            self._run_info_payload(
                record,
                self._state_to_status(record.state),
                1,
                instance_index=idx,
            )
            for idx, record in enumerate(active_or_orphaned, start=1)
        ]

        records = [record for record in app_records if record.state in ACTIVE_STATES]
        if records:
            newest = max(records, key=lambda item: (item.created_at, item.run_id))
            status = self._state_to_status(newest.state)
            payload = self._run_info_payload(newest, status, len(records))
            payload["runs"] = run_payloads
            return payload

        orphaned = [record for record in app_records if record.state == "orphaned"]
        if orphaned:
            newest = max(orphaned, key=lambda item: (item.created_at, item.run_id))
            payload = self._run_info_payload(newest, "ORPHANED", len(orphaned))
            payload["runs"] = run_payloads
            return payload

        if app_records:
            newest = max(app_records, key=lambda item: (item.created_at, item.run_id))
            final_status = (
                "FAILED" if newest.state == "failed" else "STOPPED"
            )
            payload = self._run_info_payload(newest, final_status, 0)
            payload["runs"] = []
            return payload
        return {"status": "STOPPED", "instances": 0}

    def _run_info_payload(self, record, status, instances, *, instance_index=None):
        created_at = self._parse_timestamp(record.created_at)
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        updated_at = self._parse_timestamp(record.updated_at)
        if updated_at.tzinfo is None:
            updated_at = updated_at.replace(tzinfo=timezone.utc)
        uptime = datetime.now(timezone.utc) - created_at
        total_seconds = max(0, int(uptime.total_seconds()))
        days, remainder = divmod(total_seconds, 86400)
        hours, remainder = divmod(remainder, 3600)
        minutes, seconds = divmod(remainder, 60)
        payload = {
            "status": status,
            "state": record.state,
            "pid": record.root_pid,
            "root_created_at": record.root_created_at,
            "keeper_pid": record.keeper_pid,
            "keeper_created_at": record.keeper_created_at,
            "run_id": record.run_id,
            "app_id": record.app_id,
            "command": record.command,
            "args": list(record.args),
            "instances": instances,
            "uptime": f"{days}d {hours}h {minutes}m {seconds}s",
            "start_time": created_at.astimezone().strftime("%Y-%m-%d %H:%M:%S"),
            "created_at": record.created_at,
            "updated_at": record.updated_at,
            "last_used_time": updated_at.astimezone().strftime("%Y-%m-%d %H:%M:%S"),
            "stdout_path": record.stdout_path,
            "stderr_path": record.stderr_path,
            "exit_code": record.exit_code,
        }
        if instance_index is not None:
            payload["instance_index"] = int(instance_index)
        return payload

    def list_runs(self, app_name=None):
        self.reconcile(app_name)
        records = self.registry.list_records()
        if app_name is not None:
            candidates = {str(app_name), slugify_app_id(str(app_name))}
            records = [record for record in records if record.app_id in candidates]
        return [record.to_dict() for record in records]

    def prune_history(self, *, keep_per_app: int = 50, delete_logs: bool = False) -> int:
        return self.registry.prune_history(
            keep_per_app=keep_per_app,
            delete_logs=delete_logs,
        )

    def reconcile(self, app_name=None):
        self._reap_client()
        records = (
            self.registry.indexed_records(include_latest=False)
            if app_name is None
            else self._records_for(
                app_name,
                states=set(ACTIVE_STATES).union({"orphaned"}),
            )
        )
        if app_name is not None or len(records) < 2:
            return [self._reconcile_record(record) for record in records]

        worker_count = min(8, len(records))
        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            return list(executor.map(self._reconcile_record, records))

    def _reconcile_record(self, record):
        if record.state in {"stopped", "failed"}:
            return record
        if record.state == "starting" and self._starting_within_ipc_grace(record):
            return record

        keeper_alive = process_matches(record.keeper_pid, record.keeper_created_at)
        root_alive = process_matches(record.root_pid, record.root_created_at)
        if not keeper_alive:
            target_state = "orphaned" if root_alive else "stopped"
            return self._update_if_changed(record, state=target_state)

        try:
            response = self.client.status(record.run_id, timeout=0.5)
        except (ConnectionError, TimeoutError):
            if record.state == "starting" and self._starting_within_ipc_grace(record):
                return record
            return self._update_if_changed(record, state="orphaned")

        if not response.get("ok") or not self._status_identity_matches(record, response):
            return self._update_if_changed(record, state="orphaned")

        state = str(response.get("state") or "")
        if state not in RUN_STATES:
            return self._update_if_changed(record, state="orphaned")

        root_pid = int(response.get("root_pid") or 0)
        root_created_at = float(response.get("root_created_at") or 0.0)
        reported_root_alive = process_matches(root_pid, root_created_at)
        tree_alive = bool(response.get("tree_alive", reported_root_alive))
        if state == "running" and (not reported_root_alive or not tree_alive):
            return self._update_if_changed(record, state="orphaned")
        if state in {"stopped", "failed"} and tree_alive:
            return self._update_if_changed(record, state="orphaned")

        changes = {
            "state": state,
            "root_pid": root_pid,
            "root_created_at": root_created_at,
            "exit_code": response.get("exit_code"),
        }
        return self._update_if_changed(record, **changes)

    @staticmethod
    def _status_identity_matches(record, response):
        if response.get("run_id") != record.run_id:
            return False
        if response.get("app_id") != record.app_id:
            return False
        if int(response.get("keeper_pid") or 0) != record.keeper_pid:
            return False
        reported_created_at = float(response.get("keeper_created_at") or 0.0)
        return abs(reported_created_at - record.keeper_created_at) <= 0.25

    def _update_if_changed(self, record, **changes):
        effective = {
            key: value for key, value in changes.items() if getattr(record, key) != value
        }
        if not effective:
            return record
        updated = self.registry.update(
            record.run_id,
            expected_updated_at=record.updated_at,
            **effective,
        )
        return updated if updated is not None else record

    def _refresh_dead_active_records(self, app_name):
        self._reap_client()
        return self._refresh_dead_records(self._records_for(app_name))

    def _refresh_dead_records(self, records):
        refreshed = []
        for record in records:
            if record.state == "orphaned":
                keeper_alive, root_alive = self._record_processes_alive(record)
                if keeper_alive or root_alive:
                    refreshed.append(record)
                else:
                    refreshed.append(self._update_if_changed(record, state="stopped"))
                continue
            if record.state not in ACTIVE_STATES:
                refreshed.append(record)
                continue
            keeper_alive, root_alive = self._record_processes_alive(record)
            if record.state == "starting":
                if self._starting_within_ipc_grace(record):
                    refreshed.append(record)
                    continue
                if keeper_alive:
                    refreshed.append(self._update_if_changed(record, state="orphaned"))
                    continue
            elif keeper_alive:
                refreshed.append(record)
                continue
            target_state = "orphaned" if root_alive else "stopped"
            refreshed.append(self._update_if_changed(record, state=target_state))
        return refreshed

    def _active_records(self, app_name):
        self._reap_client()
        return [
            record
            for record in self._refresh_dead_active_records(app_name)
            if record.state in ACTIVE_STATES
        ]

    def _records_for(self, app_name, states=None):
        candidates = {str(app_name), slugify_app_id(str(app_name))}
        return [
            record
            for record in self.registry.indexed_records(candidates, include_latest=True)
            if record.app_id in candidates and (states is None or record.state in states)
        ]

    def _log_dir(self):
        log_dir = Path(self.config.get("log_dir", "./logs"))
        if not log_dir.is_absolute():
            config_dir = Path(self.config.get("_config_dir") or os.getcwd())
            log_dir = config_dir / log_dir
        log_dir.mkdir(parents=True, exist_ok=True)
        return log_dir.resolve()

    def _starting_within_ipc_grace(self, record):
        return self._record_age_seconds(record) <= STARTING_IPC_GRACE_SECONDS

    @staticmethod
    def _record_age_seconds(record):
        try:
            created_at = datetime.fromisoformat(record.created_at)
        except (TypeError, ValueError):
            return float("inf")
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        age_seconds = (datetime.now(timezone.utc) - created_at).total_seconds()
        if age_seconds < -STARTING_CLOCK_SKEW_TOLERANCE_SECONDS:
            return float("inf")
        return max(0.0, age_seconds)

    @staticmethod
    def _parse_timestamp(value):
        try:
            return datetime.fromisoformat(value)
        except (TypeError, ValueError):
            return datetime.now(timezone.utc)
