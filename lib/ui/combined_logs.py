from __future__ import annotations

from .log_reader import LogSnapshot, LogSnapshotState, DEFAULT_MAX_BYTES


def read_combined_log(reader, source, *, max_lines: int, max_bytes: int = DEFAULT_MAX_BYTES) -> LogSnapshot:
    """One bounded snapshot from stdout and stderr. Never fabricates cross-stream timestamps.

    stdout and stderr are independent files, so a precise interleaved timeline is
    impossible without a combined OS-level log. Prefix lines to retain provenance.
    """
    stdout_path, stderr_path = source
    per_stream_bytes = max(1024, int(max_bytes) // 2)
    out = reader.read(stdout_path, max_lines=max_lines, max_bytes=per_stream_bytes)
    err = reader.read(stderr_path, max_lines=max_lines, max_bytes=per_stream_bytes)
    path = f"{out.path} | {err.path}"
    present = [snap for snap in (out, err) if snap.state == LogSnapshotState.READY]
    if present:
        # Group by stream, do not claim a chronology we cannot establish.
        lines = tuple(
            line
            for tag, snap in (("OUT", out), ("ERR", err))
            if snap.state == LogSnapshotState.READY
            for line in (f"[{tag}] {item}" for item in snap.lines)
        )[-max_lines:]
        return LogSnapshot(
            path=path,
            state=LogSnapshotState.READY,
            lines=lines,
            size_bytes=out.size_bytes + err.size_bytes,
            file_identity=(
                hash((out.path, out.file_identity, out.size_bytes)),
                hash((err.path, err.file_identity, err.size_bytes)),
            ),
            truncated=out.truncated or err.truncated or len(out.lines) + len(err.lines) > max_lines,
        )
    if any(snap.state == LogSnapshotState.UNREADABLE for snap in (out, err)):
        return LogSnapshot(
            path=path,
            state=LogSnapshotState.UNREADABLE,
            error="; ".join(
                snap.error or "Unreadable"
                for snap in (out, err)
                if snap.state == LogSnapshotState.UNREADABLE
            ),
        )
    if any(snap.state == LogSnapshotState.EMPTY for snap in (out, err)):
        return LogSnapshot(path=path, state=LogSnapshotState.EMPTY)
    return LogSnapshot(path=path, state=LogSnapshotState.MISSING)


def read_log_source(reader, source, *, max_lines: int, max_bytes: int = DEFAULT_MAX_BYTES) -> LogSnapshot:
    if isinstance(source, tuple) and len(source) == 2:
        return read_combined_log(reader, source, max_lines=max_lines, max_bytes=max_bytes)
    return reader.read(source, max_lines=max_lines, max_bytes=max_bytes)
