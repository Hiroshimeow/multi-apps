from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass

from PyQt6.QtCore import QObject, pyqtSignal


@dataclass(frozen=True, slots=True)
class _Command:
    key: str
    callback: object


class BackgroundCommandExecutor(QObject):
    """One bounded worker for blocking launcher commands with key deduplication."""

    finished = pyqtSignal(object, bool, object)

    def __init__(self, *, max_pending=256, parent=None):
        super().__init__(parent)
        self.max_pending = max(1, int(max_pending))
        self._condition = threading.Condition()
        self._queue = deque()
        self._keys = set()
        self._closed = False
        self._thread = threading.Thread(
            target=self._run,
            name="launcher-command-worker",
            daemon=True,
        )
        self._thread.start()

    def submit(self, key, callback):
        normalized = str(key)
        with self._condition:
            if self._closed or normalized in self._keys:
                return False
            if len(self._queue) >= self.max_pending:
                return False
            self._keys.add(normalized)
            self._queue.append(_Command(normalized, callback))
            self._condition.notify()
            return True

    def _run(self):
        while True:
            with self._condition:
                while not self._queue and not self._closed:
                    self._condition.wait()
                if self._closed and not self._queue:
                    return
                command = self._queue.popleft()
            try:
                result = command.callback()
                ok = (
                    bool(result[0])
                    if isinstance(result, tuple) and result and type(result[0]) is bool
                    else result is not False
                )
            except Exception as exc:
                result = exc
                ok = False
            with self._condition:
                self._keys.discard(command.key)
            self.finished.emit(command.key, ok, result)

    def is_pending(self, key):
        with self._condition:
            return str(key) in self._keys

    def shutdown(self, timeout=5.0):
        with self._condition:
            if self._closed:
                return
            self._closed = True
            self._queue.clear()
            self._keys.clear()
            self._condition.notify_all()
        self._thread.join(timeout=float(timeout))

    def is_alive(self):
        return self._thread.is_alive()


class LifecycleCommandController(QObject):
    """Qt-facing nonblocking lifecycle command coordinator supporting per-run targets."""

    pending_changed = pyqtSignal(str, bool)
    command_finished = pyqtSignal(str, bool, object)

    def __init__(self, *, executor=None, parent=None):
        super().__init__(parent)
        self.executor = executor
        self._owns_executor = executor is None
        self._pending = set()
        self._shutdown = False
        if self.executor is not None:
            self.executor.finished.connect(self._on_finished)

    def _ensure_executor(self):
        if self.executor is None:
            self.executor = BackgroundCommandExecutor(parent=self)
            self.executor.finished.connect(self._on_finished)
        return self.executor

    def _release_idle_executor(self):
        if not self._owns_executor or self.executor is None or self._pending:
            return
        executor = self.executor
        try:
            executor.finished.disconnect(self._on_finished)
        except (TypeError, RuntimeError):
            pass
        self.executor = None
        executor.shutdown()
        executor.deleteLater()

    @staticmethod
    def _app_id(manager):
        return str(getattr(manager, "app_id", None) or getattr(manager, "name", ""))

    @classmethod
    def _target_key(cls, manager, run_id=None):
        app_id = cls._app_id(manager)
        effective_run_id = run_id if run_id is not None else getattr(manager, "run_id", None)
        if effective_run_id:
            return f"{app_id}:{effective_run_id}"
        return app_id

    def request_stop(self, manager, *, run_id=None):
        if self._shutdown:
            return False
        key = self._target_key(manager, run_id=run_id)
        app_id = self._app_id(manager)
        if not key or key in self._pending or app_id in self._pending:
            return False

        if run_id is not None:
            stop_run = getattr(manager, "stop_run", None)
            if not callable(stop_run):
                return False
            callback = lambda current=manager, target=run_id: current.stop_run(target)
        else:
            callback = manager.stop_all

        self._pending.add(key)
        accepted = self._ensure_executor().submit(key, callback)
        if not accepted:
            self._pending.discard(key)
            return False
        self.pending_changed.emit(key, True)
        return True

    def request_start_profile(self, manager, profile):
        """Launch one saved profile on the existing bounded lifecycle worker."""
        if self._shutdown:
            return False
        profile_id = str(profile.get("id") or "")
        app_id = self._app_id(manager)
        if not app_id or not profile_id:
            return False
        key = f"{app_id}:profile:{profile_id}"
        if key in self._pending or app_id in self._pending:
            return False
        start = getattr(getattr(manager, "controller", None), "start_app", None)
        if not callable(start):
            return False
        args = list(profile.get("args") or [])
        self._pending.add(key)
        accepted = self._ensure_executor().submit(
            key,
            lambda current=manager, values=args: current.controller.start_app(
                current.name, wait_for_ready=False, args_override=values
            ),
        )
        if not accepted:
            self._pending.discard(key)
            return False
        self.pending_changed.emit(key, True)
        return True

    def request_recover(self, manager, run_id):
        """Queue an explicit, user-confirmed orphan recovery for one run."""
        if self._shutdown:
            return False
        recover = getattr(manager, "recover_orphaned_run", None)
        if not callable(recover) or not str(run_id or ""):
            return False
        key = self._target_key(manager, run_id=run_id)
        app_id = self._app_id(manager)
        if key in self._pending or app_id in self._pending:
            return False
        self._pending.add(key)
        accepted = self._ensure_executor().submit(
            key,
            lambda current=manager, selected=run_id: current.recover_orphaned_run(selected),
        )
        if not accepted:
            self._pending.discard(key)
            return False
        self.pending_changed.emit(key, True)
        return True

    def request_restart(self, manager, run_id):
        """Queue a deduplicated restart for exactly one persisted run."""
        if self._shutdown:
            return False
        target_id = str(run_id or "").strip()
        restart = getattr(manager, "restart_run", None)
        if not target_id or not callable(restart):
            return False
        key = self._target_key(manager, run_id=target_id)
        app_id = self._app_id(manager)
        if not key or key in self._pending or app_id in self._pending:
            return False
        self._pending.add(key)
        accepted = self._ensure_executor().submit(
            key,
            lambda current=manager, target=target_id: current.restart_run(target),
        )
        if not accepted:
            self._pending.discard(key)
            return False
        self.pending_changed.emit(key, True)
        return True

    def request_stop_all(self, managers):
        accepted = 0
        seen = set()
        for manager in managers:
            app_id = self._app_id(manager)
            if not app_id or app_id in seen:
                continue
            seen.add(app_id)
            stop_entire = getattr(manager, "stop_entire_app", None)
            if callable(stop_entire):
                if self._shutdown or app_id in self._pending:
                    continue
                self._pending.add(app_id)
                ok = self._ensure_executor().submit(app_id, stop_entire)
                if not ok:
                    self._pending.discard(app_id)
                    continue
                self.pending_changed.emit(app_id, True)
                accepted += 1
            else:
                accepted += int(self.request_stop(manager))
        return accepted

    def _on_finished(self, key, ok, result):
        key = str(key)
        self._pending.discard(key)
        self.pending_changed.emit(key, False)
        self.command_finished.emit(key, bool(ok), result)
        self._release_idle_executor()

    def is_pending(self, key, *, app_id=None):
        normalized = str(key)
        if normalized in self._pending:
            return True
        if app_id is not None:
            return str(app_id) in self._pending
        if ":" in normalized:
            return normalized.rsplit(":", 1)[0] in self._pending
        return False

    def pending_ids(self):
        return tuple(sorted(self._pending))

    def shutdown(self):
        if self._shutdown:
            return
        self._shutdown = True
        executor = self.executor
        if executor is not None:
            try:
                executor.finished.disconnect(self._on_finished)
            except (TypeError, RuntimeError):
                pass
        self._pending.clear()
        self.executor = None
        if executor is not None:
            executor.shutdown()

    def is_alive(self):
        return self.executor is not None and self.executor.is_alive()


__all__ = ["BackgroundCommandExecutor", "LifecycleCommandController"]
