"""Per-run, identity-gated stop fallback for an unavailable Windows IPC pipe.

The normal stop path remains the authenticated keeper IPC. The file is a
one-way local signal used only after the launcher has verified the exact
run's keeper PID + creation time and IPC delivery has timed out. It cannot
select a process by image name or signal a different run.
"""
from __future__ import annotations

import re
from pathlib import Path

_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


def stop_signal_path(runtime_dir, run_id) -> Path:
    normalized = str(run_id or "")
    if not _RUN_ID.fullmatch(normalized):
        raise ValueError("Invalid run_id for Stop marker")
    return Path(runtime_dir) / "stop-requests" / f"{normalized}.stop"


def request_stop_signal(runtime_dir, run_id) -> Path:
    target = stop_signal_path(runtime_dir, run_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    # Idempotent. No global index mutex or blocking pipe handshake.
    target.touch(exist_ok=True)
    return target
