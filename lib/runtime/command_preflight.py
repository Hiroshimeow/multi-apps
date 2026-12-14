"""Conservative Windows CLI executable preflight.

The keeper can become RUNNING before the Windows command interpreter has
started the requested executable, particularly when a virtualenv redirector
and a slow subprocess startup are involved. A synchronous CLI start must not
report success for an executable which cannot possibly be found.

Only reject an unambiguous simple executable invocation. Shell built-ins,
variables, shell operators, and complex expressions are left to the shell.
"""
from __future__ import annotations

import os
import shlex
import shutil
from pathlib import Path

_WINDOWS_BUILTINS = frozenset({
    "assoc", "break", "call", "cd", "chcp", "cls", "color", "copy",
    "date", "del", "dir", "echo", "endlocal", "erase", "exit", "for",
    "ftype", "if", "md", "mkdir", "mklink", "move", "path", "pause",
    "popd", "prompt", "pushd", "rd", "rem", "ren", "rename", "rmdir",
    "set", "setlocal", "shift", "start", "time", "title", "type", "ver",
    "verify", "vol",
})


def missing_windows_executable(command: str, workdir: str | None = None) -> str | None:
    """Return a diagnostic ONLY when the first executable is definitely missing.

    This is intentionally a safe negative check, not a shell parser or
    application health probe. None means "not disproved", not "app is ready".
    """
    if os.name != "nt":
        return None
    command = str(command or "").strip()
    if not command:
        return "Executable is empty"
    # Complex shell syntax and environment substitutions must be evaluated by
    # cmd.exe itself. Better to avoid a false rejection than to break configs.
    if any(token in command for token in ("\n", "\r", "&", "|", "<", ">", "%", "!", "^", "$")):
        return None
    try:
        parts = shlex.split(command, posix=False)
    except ValueError:
        return None
    if not parts:
        return "Executable is empty"
    executable = parts[0].strip("'\"")
    if not executable or executable.casefold() in _WINDOWS_BUILTINS:
        return None
    if any(token in executable for token in ("*", "?", "(", ")")):
        return None

    if "/" in executable or "\\" in executable:
        path = Path(executable)
        if not path.is_absolute():
            path = Path(workdir or os.getcwd()) / path
        if path.is_file():
            return None
        return f"Executable not found: {executable}"
    if shutil.which(executable):
        return None
    return f"Executable not found in PATH: {executable}"
