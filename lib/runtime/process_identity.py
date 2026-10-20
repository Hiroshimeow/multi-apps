from __future__ import annotations

import ctypes
import os
from pathlib import Path

_LINUX_BOOT_TIME: float | None = None
_LINUX_CLK_TCK: int | None = None
_WIN32_KERNEL32 = None
_WIN32_FILETIME = None


def get_process_created_at(pid: int) -> float | None:
    if pid is None:
        return None
    pid = int(pid)
    if pid <= 0:
        return None
    if os.name == "nt":
        return _get_windows_process_created_at(pid)
    if Path(f"/proc/{pid}/stat").exists():
        return _get_linux_process_created_at(pid)
    return None


def process_matches(
    pid: int | None,
    created_at: float | None,
    tolerance: float = 0.25,
) -> bool:
    if pid is None or created_at is None:
        return False
    if int(pid) <= 0 or float(created_at) <= 0:
        return False
    actual = get_process_created_at(int(pid))
    return actual is not None and abs(actual - float(created_at)) <= tolerance


def _ensure_win32_bindings():
    global _WIN32_KERNEL32, _WIN32_FILETIME
    if _WIN32_KERNEL32 is not None:
        return _WIN32_KERNEL32, _WIN32_FILETIME

    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.GetProcessTimes.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
    ]
    kernel32.GetProcessTimes.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    _WIN32_KERNEL32 = kernel32
    _WIN32_FILETIME = wintypes.FILETIME
    return _WIN32_KERNEL32, _WIN32_FILETIME


def _get_windows_process_created_at(pid: int) -> float | None:
    kernel32, filetime_cls = _ensure_win32_bindings()
    process_query_limited_information = 0x1000
    handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
    if not handle:
        return None

    creation = filetime_cls()
    exit_time = filetime_cls()
    kernel_time = filetime_cls()
    user_time = filetime_cls()
    try:
        if not kernel32.GetProcessTimes(
            handle,
            ctypes.byref(creation),
            ctypes.byref(exit_time),
            ctypes.byref(kernel_time),
            ctypes.byref(user_time),
        ):
            return None
        exit_ticks = (exit_time.dwHighDateTime << 32) | exit_time.dwLowDateTime
        if exit_ticks != 0:
            return None
        ticks = (creation.dwHighDateTime << 32) | creation.dwLowDateTime
        return ticks / 10_000_000 - 11_644_473_600
    finally:
        kernel32.CloseHandle(handle)


def _get_linux_boot_constants() -> tuple[float, int] | None:
    global _LINUX_BOOT_TIME, _LINUX_CLK_TCK
    if _LINUX_BOOT_TIME is not None and _LINUX_CLK_TCK is not None:
        return _LINUX_BOOT_TIME, _LINUX_CLK_TCK
    try:
        boot_time = 0.0
        with open("/proc/stat", "r", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("btime "):
                    boot_time = float(line.split()[1])
                    break
        clk_tck = int(os.sysconf("SC_CLK_TCK"))
        if boot_time <= 0 or clk_tck <= 0:
            return None
        _LINUX_BOOT_TIME = boot_time
        _LINUX_CLK_TCK = clk_tck
        return boot_time, clk_tck
    except (OSError, ValueError, IndexError):
        return None


def _get_linux_process_created_at(pid: int) -> float | None:
    try:
        stat_text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        close_paren = stat_text.rfind(")")
        if close_paren < 0:
            return None
        fields = stat_text[close_paren + 2 :].split()
        if not fields or fields[0] in {"Z", "X", "x"}:
            return None
        start_ticks = int(fields[19])
        constants = _get_linux_boot_constants()
        if constants is None:
            return None
        boot_time, clk_tck = constants
        return boot_time + start_ticks / clk_tck
    except (OSError, ValueError, IndexError):
        return None
