from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

from .process_identity import get_process_created_at, process_matches

try:
    from PyQt6.QtCore import QLockFile as _DefaultLockFile
except ImportError:

    class _DefaultLockFile:  # type: ignore[no-redef]
        """Cross-platform file lock fallback when PyQt6 is unavailable."""

        def __init__(self, path: str) -> None:
            self.path = Path(path)
            self._handle = None

        def tryLock(self, _timeout: int = 0) -> bool:
            if self._handle is not None:
                return True
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle = self.path.open("a+b")
            try:
                handle.seek(0, os.SEEK_END)
                if handle.tell() == 0:
                    created = get_process_created_at(os.getpid()) or 0.0
                    handle.write(f"{os.getpid()}:{created}\n".encode("utf-8"))
                    handle.flush()
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                self._handle = handle
                return True
            except OSError:
                handle.close()
                return False

        def removeStaleLockFile(self) -> bool:
            try:
                content = self.path.read_text(encoding="utf-8").strip()
                if ":" in content:
                    pid_str, created_str = content.split(":", 1)
                    if process_matches(int(pid_str), float(created_str)):
                        return False
                self.path.unlink()
                return True
            except FileNotFoundError:
                return True
            except (OSError, ValueError):
                return False

        def unlock(self) -> None:
            handle = self._handle
            self._handle = None
            if handle is None:
                return
            try:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
            finally:
                handle.close()
            try:
                self.path.unlink()
            except OSError:
                pass


class SingleInstanceLock:
    def __init__(
        self,
        path: str | os.PathLike[str],
        lock_factory: Callable[[str], object] = _DefaultLockFile,
    ) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = lock_factory(str(self.path))
        self._acquired = False

    @property
    def acquired(self) -> bool:
        return self._acquired

    def acquire(self) -> bool:
        if self._acquired:
            return True
        if self._lock.tryLock(0):
            self._acquired = True
            return True
        if self._lock.removeStaleLockFile() and self._lock.tryLock(0):
            self._acquired = True
            return True
        return False

    def release(self) -> None:
        if not self._acquired:
            return
        self._lock.unlock()
        self._acquired = False

    def __enter__(self) -> "SingleInstanceLock":
        if not self.acquire():
            raise RuntimeError(f"Another launcher holds {self.path}")
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.release()
