from __future__ import annotations

import re

# Only ports explicitly passed as arguments are displayed; this is not a
# claim that the server has successfully bound its socket.
_PORT_PATTERN = re.compile(r"(?:^|\s)(?:--port|--listen-port|-p)(?:=|\s+)(\d{1,5})(?=\s|$)", re.I)


def configured_port(command: str, args: list[str] | tuple[str, ...]) -> str:
    text = " ".join((str(command or ""), *(str(value) for value in (args or ()))))
    matches = _PORT_PATTERN.findall(text)
    if not matches:
        return "-"
    try:
        port = int(matches[-1])
    except ValueError:
        return "-"
    return str(port) if 0 <= port <= 65535 else "-"


def runtime_metadata(manager) -> dict[str, str]:
    info = (
        getattr(manager, "instance_status", None)
        or getattr(manager, "active_run_status", None)
        or {}
    )
    if not info:
        status_fn = getattr(manager, "get_status_info", None)
        if callable(status_fn):
            info = status_fn() or {}
    app = getattr(manager, "app_config", None) or {}
    command = str(info.get("command") or app.get("command") or "")
    args = info.get("args")
    if args is None:
        args = app.get("args") or []
    if isinstance(args, str):
        args = [args]
    args_text = " ".join(str(value) for value in args)
    return {
        "port": configured_port(command, args),
        "args": args_text or "-",
        "command": " ".join(item for item in (command, args_text) if item),
        "pid": str(info.get("pid") or "-"),
        "run_id": str(info.get("run_id") or getattr(manager, "run_id", None) or "-"),
    }
