from __future__ import annotations

import os
import time

import psutil

from .process_identity import process_matches


def _verified_process(pid, created_at):
    if not process_matches(pid, created_at):
        return None
    try:
        process = psutil.Process(int(pid))
        if abs(process.create_time() - float(created_at)) > 0.25:
            return None
        return process
    except (psutil.NoSuchProcess, psutil.AccessDenied, ValueError):
        return None


def _safe_terminate(process):
    """Terminate only the captured process identity; never kill by image name."""
    try:
        if not process.is_running():
            return
        process.terminate()
    except psutil.NoSuchProcess:
        return


def _safe_wait(process, timeout):
    try:
        process.wait(timeout=timeout)
    except psutil.NoSuchProcess:
        return True
    except psutil.TimeoutExpired:
        return False
    return True


def _force_tree(root, root_created_at, timeout):
    # Capture child identities before any termination. Do not cross a PID reuse.
    if not process_matches(root.pid, root_created_at):
        return False, "Root PID identity changed"
    try:
        descendants = [
            (process, float(process.create_time()))
            for process in root.children(recursive=True)
        ]
    except (psutil.NoSuchProcess, psutil.AccessDenied) as exc:
        return False, f"Cannot inspect process tree safely: {exc}"
    members = descendants + [(root, float(root_created_at))]
    try:
        for process, created in reversed(members):
            if process_matches(process.pid, created):
                _safe_terminate(process)
        deadline = time.monotonic() + float(timeout)
        for process, created in members:
            if not process_matches(process.pid, created):
                continue
            if not _safe_wait(process, max(0.1, deadline - time.monotonic())):
                if process_matches(process.pid, created):
                    process.kill()
        return (
            not any(process_matches(process.pid, created) for process, created in members),
            "Verified process tree termination attempted",
        )
    except (psutil.AccessDenied, OSError) as exc:
        return False, f"Could not terminate verified run: {exc}"


def keeper_identity_is_verified(record) -> bool:
    """Check both PID identity and this precise run's keeper command line."""
    keeper = _verified_process(record.keeper_pid, record.keeper_created_at)
    if keeper is None:
        return False
    try:
        parts = keeper.cmdline()
    except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
        return False
    return (
        any("lib.runtime.process_keeper" in str(part) for part in parts)
        and str(record.run_id) in parts
    )


def release_verified_orphan(record, *, timeout=5.0):
    """Explicit user-initiated repair for orphaned *Windows* runs only.

    No image-wide kills. The keeper has a per-run Job Object with
    KILL_ON_JOB_CLOSE. When verified keeper termination closes its Job handle,
    its owned process tree also exits. A root-only fallback is identity guarded.
    """
    if os.name != "nt":
        return False, "Verified force recovery is supported only on Windows"
    if record.state != "orphaned":
        return False, "Run is no longer orphaned"
    keeper = _verified_process(record.keeper_pid, record.keeper_created_at)
    root = _verified_process(record.root_pid, record.root_created_at)
    if keeper is None and root is None:
        return True, "Keeper and managed root already stopped"

    if keeper is not None:
        try:
            command_line = keeper.cmdline()
        except (psutil.NoSuchProcess, psutil.AccessDenied) as exc:
            return False, f"Keeper command line unavailable: {exc}"
        if not (
            any("lib.runtime.process_keeper" in part for part in command_line)
            and str(record.run_id) in command_line
        ):
            return False, "Refusing unverified keeper command line"
        try:
            _safe_terminate(keeper)
            _safe_wait(keeper, timeout)
        except (psutil.AccessDenied, OSError) as exc:
            return False, f"Keeper could not be terminated: {exc}"

    if process_matches(record.root_pid, record.root_created_at):
        root = _verified_process(record.root_pid, record.root_created_at)
        if root is None:
            return False, "Root PID identity could not be rechecked"
        try:
            command_line = root.cmdline()
        except (psutil.NoSuchProcess, psutil.AccessDenied) as exc:
            return False, f"Root command line unavailable: {exc}"
        if not (
            any("lib.runtime.process_bootstrap" in arg for arg in command_line)
            and any(str(record.run_id) in arg for arg in command_line)
        ):
            return False, "Refusing unverified root bootstrap command line"
        ok, message = _force_tree(root, record.root_created_at, timeout)
        if not ok:
            return False, message

    if process_matches(record.keeper_pid, record.keeper_created_at):
        return False, "Verified keeper remains alive"
    if process_matches(record.root_pid, record.root_created_at):
        return False, "Verified root process remains alive"
    return True, "Recovered this exact run; keeper and root no longer alive"
