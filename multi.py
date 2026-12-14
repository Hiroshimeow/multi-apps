# /// script
# requires-python = ">=3.13"
# dependencies = [
#     "pyqt6",
#     "PyYAML",
# ]
# ///
import sys
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

try:
    from PyQt6.QtWidgets import (
        QApplication,
        QSystemTrayIcon,
        QLabel,
        QVBoxLayout,
        QDialog,
        QDialogButtonBox,
        QLineEdit,
        QComboBox,
        QCheckBox,
        QPushButton,
        QHBoxLayout,
        QMessageBox,
    )
    from PyQt6.QtGui import QCursor, QIcon, QGuiApplication
    from PyQt6.QtCore import QTimer, Qt, QRect
    from lib.ui.app_context_popup import AppContextPopup
    from lib.ui.app_row import AppControlWidget, AppNameLabel, HoverLogButton
    from lib.ui.log_preference_owner import LogPreferenceOwner
    from lib.ui.lifecycle_commands import LifecycleCommandController
    from lib.ui.log_hover import LogHoverController
    from lib.ui.log_popup import LogPopupWindow
    from lib.ui.pinned_logs import PinnedLogManager
    from lib.ui.runtime_refresh import RuntimeRefreshCoordinator
    from lib.ui.tray_panel import TrayPanelWindow
    from lib.ui.transient_ui import TransientUiController
except ImportError:
    QApplication = object  # type: ignore[assignment,misc]
    QSystemTrayIcon = object  # type: ignore[assignment,misc]
    QLabel = object  # type: ignore[assignment,misc]
    QVBoxLayout = object  # type: ignore[assignment,misc]
    QDialog = object  # type: ignore[assignment,misc]
    QDialogButtonBox = object  # type: ignore[assignment,misc]
    QLineEdit = object  # type: ignore[assignment,misc]
    QComboBox = object  # type: ignore[assignment,misc]
    QCheckBox = object  # type: ignore[assignment,misc]
    QPushButton = object  # type: ignore[assignment,misc]
    QHBoxLayout = object  # type: ignore[assignment,misc]
    QMessageBox = object  # type: ignore[assignment,misc]
    QCursor = object  # type: ignore[assignment,misc]
    QIcon = object  # type: ignore[assignment,misc]
    QGuiApplication = object  # type: ignore[assignment,misc]
    QTimer = object  # type: ignore[assignment,misc]
    Qt = object  # type: ignore[assignment,misc]
    QRect = object  # type: ignore[assignment,misc]
    AppContextPopup = None  # type: ignore[assignment]
    AppControlWidget = None  # type: ignore[assignment]
    AppNameLabel = None  # type: ignore[assignment]
    HoverLogButton = None  # type: ignore[assignment]
    LogPreferenceOwner = None  # type: ignore[assignment]
    LifecycleCommandController = None  # type: ignore[assignment]
    LogHoverController = None  # type: ignore[assignment]
    LogPopupWindow = None  # type: ignore[assignment]
    PinnedLogManager = None  # type: ignore[assignment]
    RuntimeRefreshCoordinator = None  # type: ignore[assignment]
    TrayPanelWindow = None  # type: ignore[assignment]
    TransientUiController = None  # type: ignore[assignment]

# Import from modular library
from lib.core import AppController
from lib.profile_policy import newest_profiles, profile_auto_start
from lib.runners.command_runner import CommandRunner
from lib.runtime.single_instance import SingleInstanceLock
from lib.ui.app_tools import AppToolService
from lib.ui.log_preferences import (
    LogPanelPreferenceStore,
    default_log_preferences_path,
)
from lib.ui.log_reader import (
    BoundedLogReader,
    DEFAULT_MAX_BYTES,
    DEFAULT_TAIL_LINES,
    LogSnapshotState,
)
from lib.utils import is_windows, is_linux


@dataclass(frozen=True, slots=True)
class LauncherArgs:
    config_path: str
    qt_argv: tuple[str, ...]
    launcher_argv: tuple[str, ...]


def parse_launcher_args(argv):
    """Extract launcher-owned arguments while preserving all Qt arguments."""
    values = [str(value) for value in argv] or ["multi.py"]
    program = values[0]
    qt_argv = [program]
    config_value = "setting.yaml"

    index = 1
    while index < len(values):
        value = values[index]
        if value == "--config":
            index += 1
            if index >= len(values):
                raise ValueError("--config requires a path")
            config_value = values[index]
        elif value.startswith("--config="):
            config_value = value.split("=", 1)[1]
            if not config_value:
                raise ValueError("--config requires a path")
        else:
            qt_argv.append(value)
        index += 1

    config_path = str(Path(config_value).expanduser().resolve(strict=False))
    launcher_argv = (program, "--config", config_path, *qt_argv[1:])
    return LauncherArgs(
        config_path=config_path,
        qt_argv=tuple(qt_argv),
        launcher_argv=tuple(launcher_argv),
    )


# ==========================================
# 1. WRAPPERS
# ==========================================


class ArgsEditModel:
    """One-run argument override without parsing shell syntax."""

    def __init__(self, app_config):
        self.command = app_config["command"]
        self.args_text = CommandRunner.args_text(app_config.get("args", []))

    def set_args_text(self, value):
        self.args_text = str(value)

    def args_override(self):
        return CommandRunner.normalize_args([self.args_text])

    def final_command(self):
        return CommandRunner.build_command_text(
            self.command,
            self.args_override(),
        )


class ArgsEditDialog(QDialog):
    """Edit a persisted run profile or create a new one."""

    def __init__(self, app_config, parent=None):
        super().__init__(parent)
        self.model = ArgsEditModel(app_config)
        self._base_args = CommandRunner.args_text(app_config.get("args", []))
        self._profiles = newest_profiles(list(app_config.get("profiles") or []))
        self._app_auto_start = bool(app_config.get("auto_start", False))
        self._auto_start_user_changed = False
        self.setWindowTitle(f"Start {app_config['name']}")
        self.setMinimumWidth(460)

        layout = QVBoxLayout(self)
        self.profile_select = QComboBox(self)
        self.profile_select.setAccessibleName("Launch profile")
        self.profile_select.setToolTip("Choose a saved profile, or use New profile to save new arguments.")
        self.profile_select.addItem("+ New profile", None)
        for profile in self._profiles:
            self.profile_select.addItem(str(profile["id"]), str(profile["id"]))
        # A dropdown only adds value once there are multiple saved profiles.
        # With one saved profile, show its name and a compact New/Use action.
        self.profile_select.setVisible(len(self._profiles) > 1)
        layout.addWidget(self.profile_select)
        single_row = QHBoxLayout()
        self.profile_single_label = QLabel("", self)
        self.profile_new_button = QPushButton("New profile", self)
        single_row.addWidget(self.profile_single_label)
        single_row.addStretch(1)
        single_row.addWidget(self.profile_new_button)
        layout.addLayout(single_row)
        self.profile_single_label.setVisible(len(self._profiles) == 1)
        self.profile_new_button.setVisible(len(self._profiles) == 1)
        self.profile_new_button.clicked.connect(self._toggle_single_profile)
        layout.addWidget(QLabel("Arguments"))

        self.args_input = QLineEdit(self.model.args_text)
        self.args_input.setPlaceholderText("Arguments saved with this profile")
        layout.addWidget(self.args_input)

        layout.addWidget(QLabel("Final command"))
        self.command_preview = QLabel()
        self.command_preview.setTextFormat(Qt.TextFormat.PlainText)
        self.command_preview.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.command_preview.setWordWrap(True)
        layout.addWidget(self.command_preview)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        self.auto_start_checkbox = QCheckBox("Auto start", self)
        self.auto_start_checkbox.setToolTip(
            "Automatically launch this profile when the launcher starts."
        )
        self.auto_start_checkbox.setChecked(self._app_auto_start)
        self.auto_start_checkbox.clicked.connect(self._mark_auto_start_edited)
        actions.addWidget(self.auto_start_checkbox)
        actions.addStretch(1)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        actions.addWidget(self.buttons)
        layout.addLayout(actions)

        self.args_input.textChanged.connect(self._update_preview)
        self.args_input.returnPressed.connect(self.accept)
        self.profile_select.currentIndexChanged.connect(self._select_profile)
        if self._profiles:
            self.profile_select.setCurrentIndex(len(self._profiles))
        self._update_single_profile_controls()
        self._update_preview(self.args_input.text())
        self.args_input.selectAll()
        self.args_input.setFocus()

    def _mark_auto_start_edited(self, _checked):
        self._auto_start_user_changed = True

    def _toggle_single_profile(self):
        if len(self._profiles) != 1:
            return
        self.profile_select.setCurrentIndex(
            1 if self.profile_id() is None else 0
        )

    def _update_single_profile_controls(self):
        if len(self._profiles) != 1:
            return
        saved = self.profile_id() is not None
        self.profile_single_label.setText(
            f"Profile: {self._profiles[0]['id']}" if saved else "New profile"
        )
        self.profile_new_button.setText(
            "New profile" if saved else "Use saved profile"
        )

    def _select_profile(self, _index):
        self._auto_start_user_changed = False
        profile_id = self.profile_id()
        self._update_single_profile_controls()
        profile = next(
            (item for item in self._profiles if str(item.get("id")) == profile_id),
            None,
        )
        if profile is None:
            self.args_input.setText(self._base_args)
            self.auto_start_checkbox.setChecked(self._app_auto_start)
            return
        self.args_input.setText(CommandRunner.args_text(profile.get("args") or []))
        self.auto_start_checkbox.setChecked(
            profile_auto_start(profile, self._app_auto_start)
        )

    def profile_id(self):
        return self.profile_select.currentData()

    def auto_start(self):
        return self.auto_start_checkbox.isChecked()

    def auto_start_setting(self):
        """Preserve inheritance unless a user changes the child checkbox."""
        profile_id = self.profile_id()
        selected = next(
            (p for p in self._profiles if str(p.get("id")) == profile_id),
            None,
        )
        if (
            selected is not None
            and "auto_start" not in selected
            and not self._auto_start_user_changed
        ):
            return None
        return self.auto_start()

    def _update_preview(self, value):
        self.model.set_args_text(value)
        self.command_preview.setText(self.model.final_command())

    def args_override(self):
        return self.model.args_override()


class AppManager:
    """
    Thin wrapper around AppController for a specific app (or specific multi_run instance).
    Adapts the interface for the GUI.
    """

    def __init__(
        self,
        controller,
        app_name,
        startup_auto_start_suppressed_ids=None,
        tool_service=None,
        log_reader=None,
        *,
        run_id=None,
        instance_index=None,
        instance_status=None,
    ):
        self.controller = controller
        self.name = app_name
        self.app_config = self.controller.config_manager.get_app(app_name)
        self._startup_auto_start_suppressed_ids = (
            startup_auto_start_suppressed_ids
            if startup_auto_start_suppressed_ids is not None
            else set()
        )
        self.tool_service = tool_service or AppToolService()
        self.log_reader = log_reader or BoundedLogReader()
        self.run_id = str(run_id) if run_id else None
        self.instance_index = int(instance_index) if instance_index is not None else None
        self.instance_status = dict(instance_status) if isinstance(instance_status, dict) else None
        self.active_run_id = None
        self.active_run_status = None

    def for_instance(self, run_info: dict, instance_index: int) -> "AppManager":
        """Create an instance-bound AppManager for a single active multi_run process."""
        return AppManager(
            self.controller,
            self.name,
            self._startup_auto_start_suppressed_ids,
            self.tool_service,
            self.log_reader,
            run_id=run_info.get("run_id"),
            instance_index=instance_index,
            instance_status=run_info,
        )

    @property
    def app_id(self):
        return str(self.app_config.get("id") or self.name)

    def context_run_id(self):
        return self.run_id or self.active_run_id

    def context_run_status(self):
        return self.instance_status or self.active_run_status or {}

    @property
    def target_id(self):
        if self.run_id:
            return f"{self.app_id}:{self.run_id}"
        return self.app_id

    @property
    def display_name(self):
        if self.instance_index is not None:
            return f"{self.name} #{self.instance_index}"
        return self.name

    @property
    def startup_auto_start_suppressed(self):
        return self.app_id in self._startup_auto_start_suppressed_ids

    def can_start_manually(self, status_info=None):
        if self.app_config.get("multi_run", False):
            return True
        status_info = status_info or self.get_status_info()
        return status_info.get("status", "STOPPED") in {"STOPPED", "FAILED"}

    def launch(self, *, manual=False, parent=None, status_info=None):
        """Start without blocking Qt; edit args only for a manual GUI request."""
        args_override = None
        if manual:
            if not self.can_start_manually(status_info):
                return False, "Start is blocked by an active or orphaned run"
            if self.app_config.get("args_edit", False):
                # Dequeue this app from the one-shot startup auto-start before
                # entering QDialog.exec(), which runs a nested Qt event loop.
                self._startup_auto_start_suppressed_ids.add(self.app_id)
                dialog = ArgsEditDialog(self.app_config, parent)
                accepted_code = getattr(
                    getattr(QDialog, "DialogCode", None),
                    "Accepted",
                    1,
                )
                if dialog.exec() != accepted_code:
                    return False, "Cancelled"
                args_override = dialog.args_override()
                try:
                    saved = self.controller.save_launch_profile(
                        self.name,
                        args_override,
                        dialog.auto_start_setting(),
                        dialog.profile_id(),
                    )
                    if isinstance(saved, tuple) and len(saved) == 2:
                        self.app_config["profiles"] = list(saved[1])
                except Exception as exc:
                    return False, f"Could not save profile: {exc}"

        kwargs = {"wait_for_ready": False}
        if args_override is not None:
            kwargs["args_override"] = args_override
        success = self.controller.start_app(self.name, **kwargs)
        return success, "Started" if success else "Failed"

    def recover_orphaned_run(self, run_id: str):
        recover = getattr(self.controller, "recover_orphaned_run", None)
        if not callable(recover):
            return False, "Recovery is unavailable"
        return recover(self.name, run_id)

    def restart_run(self, run_id: str):
        """Restart one run with its stored command, arguments and working directory."""
        restart_fn = getattr(self.controller, "restart_run", None)
        if callable(restart_fn):
            return restart_fn(self.name, run_id)
        return False

    def stop_run(self, run_id: str):
        """Stop a specific instance of this app by run_id."""
        stop_fn = getattr(self.controller, "stop_app", None)
        if callable(stop_fn):
            return stop_fn(self.name, run_id=run_id)
        return False

    def stop_entire_app(self):
        """Stop all active instances of this app."""
        return self.controller.stop_app(self.name)

    def stop_all(self):
        """Stop the bound run instance (if instance-scoped) or the app via controller."""
        if self.run_id:
            return self.stop_run(self.run_id)
        return self.controller.stop_app(self.name)

    def get_status_info(self):
        """Return the registry-backed status snapshot for this app or bound instance."""
        if self.run_id and isinstance(self.instance_status, dict):
            return dict(self.instance_status)
        app_status = self.controller.get_app_status(self.name)
        if self.run_id:
            for run in app_status.get("runs") or ():
                if str(run.get("run_id")) == self.run_id:
                    return dict(run)
        return app_status

    def view_logs(self):
        """Open the directory containing the newest relevant run logs."""
        for stream in ("out", "err"):
            path = self.get_log_path(stream)
            if path:
                log_dir = os.path.dirname(path)
                if os.path.isdir(log_dir):
                    self._open_path(log_dir)
                    return

        log_dir = self.controller.config_manager.get_log_dir() or os.path.join(
            os.getcwd(), "logs"
        )
        if os.path.isdir(log_dir):
            self._open_path(log_dir)

    def view_output_log(self):
        """Open the newest relevant run's stdout log file."""
        self._view_log("out")

    def view_error_log(self):
        """Open the newest relevant run's stderr log file."""
        self._view_log("err")

    def _view_log(self, stream):
        path = self.get_log_path(stream)
        if path and os.path.exists(path):
            self._open_path(path)
        else:
            self.view_logs()

    @staticmethod
    def _open_path(path):
        if is_windows():
            os.startfile(path)
        else:
            subprocess.Popen(["xdg-open", path])

    def get_status_presentation(self, status_info=None):
        """Return compact row text, color, and accessible status detail."""
        status_info = status_info or self.get_status_info()
        status = status_info.get("status", "STOPPED")
        instances = int(status_info.get("instances") or 0)

        if status == "RUNNING":
            uptime = status_info.get("uptime")
            active_instances = max(1, instances)
            instance_text = (
                f"{active_instances} active instances"
                if active_instances != 1
                else "1 active instance"
            )
            tooltip_lines = ["Running"]
            if self.instance_index is not None:
                tooltip_lines[0] = f"Running (Instance #{self.instance_index})"
            if uptime:
                text = uptime
            else:
                text = "—"
                tooltip_lines.append("Elapsed time unavailable")
            tooltip_lines.append(instance_text)
            return {
                "text": text,
                "color": "green",
                "tooltip": "\n".join(tooltip_lines),
            }
        if status == "STARTING":
            text = "Starting" if instances <= 1 else f"Starting ({instances} instances)"
            return {"text": text, "color": "#c58b00", "tooltip": text}
        if status == "STOPPING":
            text = "Stopping" if instances <= 1 else f"Stopping ({instances} instances)"
            return {"text": text, "color": "#c58b00", "tooltip": text}
        if status == "ORPHANED":
            text = "Orphaned" if instances <= 1 else f"Orphaned ({instances} instances)"
            return {
                "text": text, "color": "#b00020",
                "tooltip": "Run identity is uncertain. Right-click and use Recover Orphaned.",
            }
        if status == "FAILED":
            code = status_info.get("exit_code")
            text = "Crashed" if code is None else f"Crashed ({code})"
            return {"text": text, "color": "#c62828", "tooltip": text}
        if status == "ERROR":
            text = "Status error"
            return {
                "text": text, "color": "#c62828",
                "tooltip": str(status_info.get("error") or "Runtime status refresh failed"),
            }

        last_used_time = status_info.get("last_used_time")
        text = last_used_time or "—"
        tooltip = (
            f"Last used: {last_used_time}"
            if last_used_time
            else "Last-used time unavailable"
        )
        return {"text": text, "color": "#c62828", "tooltip": tooltip}

    def get_status_text(self, status_info=None):
        """Return the compact primary status text used by launcher rows."""
        return self.get_status_presentation(status_info)["text"]

    def get_pid_presentation(self, status_info=None):
        """Return the managed root PID subtitle without implying stale PIDs are live."""
        status_info = status_info or self.get_status_info()
        status = status_info.get("status", "STOPPED")
        pid = int(status_info.get("pid") or 0)
        text = f"PID: {pid}" if pid > 0 else "PID: -"
        if status in {"STOPPED", "FAILED"}:
            tooltip = f"Last run PID: {pid}" if pid > 0 else "Last run PID unavailable"
        else:
            tooltip = (
                f"Managed root PID: {pid}"
                if pid > 0
                else "Managed root PID unavailable"
            )
            if self.run_id:
                tooltip += f"\nRun ID: {self.run_id}"
            run_args = status_info.get("args")
            if run_args:
                tooltip += f"\nArgs: {' '.join(str(x) for x in run_args)}"
        return {"text": text, "tooltip": tooltip}

    def get_workdir(self):
        """Return the directory opened when the app name is clicked."""
        return self.controller.get_app_workdir(self.name)

    def open_workdir(self):
        return self.tool_service.open_folder(self.get_workdir())

    def terminal_status(self):
        return self.tool_service.terminal_status(self.get_workdir())

    def open_terminal(self):
        return self.tool_service.open_terminal(self.get_workdir())

    def run_with_terminal(self):
        command = CommandRunner.build_command_text(
            self.app_config["command"],
            self.app_config.get("args", []),
        )
        return self.tool_service.open_terminal(self.get_workdir(), command)

    def get_log_path(self, stream):
        """Return the bound instance's, or newest active/historical run's, log path."""
        status_info = self.get_status_info()
        key = "stdout_path" if stream == "out" else "stderr_path"
        path = status_info.get(key)
        if path:
            return os.path.abspath(path)

        log_dir = self.controller.config_manager.get_log_dir() or os.path.join(
            os.getcwd(), "logs"
        )
        suffix = "out" if stream == "out" else "err"
        if self.run_id:
            return os.path.abspath(
                os.path.join(log_dir, self.app_id, f"{self.run_id}.{suffix}.log")
            )
        return os.path.join(log_dir, f"{self.name}.{suffix}.log")

    def get_log_snapshot(
        self,
        stream,
        *,
        max_lines=DEFAULT_TAIL_LINES,
        max_bytes=DEFAULT_MAX_BYTES,
    ):
        return self.log_reader.read(
            self.get_log_path(stream),
            max_lines=max_lines,
            max_bytes=max_bytes,
        )

    def read_log_tail(self, stream, max_lines=7, max_bytes=65536, max_line_chars=220):
        """Return the existing formatted preview from a bounded structured snapshot."""
        snapshot = self.get_log_snapshot(
            stream,
            max_lines=max_lines,
            max_bytes=max_bytes,
        )
        label = "output" if stream == "out" else "error"
        if snapshot.state == LogSnapshotState.MISSING:
            return f"[{label} log does not exist]"
        if snapshot.state == LogSnapshotState.EMPTY:
            return f"[{label} log is empty]"
        if snapshot.state == LogSnapshotState.UNREADABLE:
            return f"[cannot read {label} log: {snapshot.error}]"

        tail = []
        for line in snapshot.lines[-max_lines:]:
            line = line.replace("	", "    ")
            if len(line) > max_line_chars:
                line = line[: max_line_chars - 3] + "..."
            tail.append(line)
        return "\n".join(tail)


# ==========================================
# 2. GUI COMPONENTS (PyQt6)
# ==========================================


class SystemTrayApp(QSystemTrayIcon):
    def __init__(
        self,
        icon,
        parent=None,
        instance_lock=None,
        config_path="setting.yaml",
        launcher_argv=None,
        log_preferences_path=None,
    ):
        super().__init__(icon, parent)
        self.config_path = str(Path(config_path).expanduser().resolve(strict=False))
        preference_path = (
            log_preferences_path
            if log_preferences_path is not None
            else default_log_preferences_path(self.config_path)
        )
        self.log_preference_store = LogPanelPreferenceStore(preference_path)
        self.log_preference_owner = LogPreferenceOwner(self.log_preference_store)
        if launcher_argv is None:
            parsed = parse_launcher_args(sys.argv)
            launcher_argv = (
                parsed.qt_argv[0],
                "--config",
                self.config_path,
                *parsed.qt_argv[1:],
            )
        self.launcher_argv = tuple(launcher_argv)
        self.managers = []
        self.row_widgets = []
        self._row_signature = None
        self.controller = None
        self.tool_service = AppToolService()
        self.shared_log_reader = BoundedLogReader()
        self.startup_auto_start_suppressed_ids = set()
        self.instance_lock = instance_lock
        self._restart_requested = False
        self._ui_shutdown = False
        self.status_snapshot_count = 0
        self.load_config()

        self.tray_panel = TrayPanelWindow()
        self.log_popup = LogPopupWindow()
        self.app_context_popup = AppContextPopup()
        self.lifecycle_controller = LifecycleCommandController(parent=self)
        self.pinned_logs = PinnedLogManager(
            self.log_preference_owner,
            placement_provider=self._pinned_log_placement,
            parent=self,
        )
        self.log_controller = LogHoverController(
            self.log_popup,
            self.log_preference_owner,
            placement_provider=self._log_popup_placement,
            pin_handler=self._handle_log_pin,
            is_pinned=self.pinned_logs.is_pinned,
            parent=self,
        )
        self.pinned_logs.changed.connect(self._pinned_logs_changed)
        self.log_controller.viewer_closed.connect(self._log_viewer_closed)
        self.lifecycle_controller.command_finished.connect(self._lifecycle_finished)
        self.tray_panel.hidden.connect(self._tray_panel_hidden)
        runtime_dir = getattr(
            self.controller.session_manager,
            "runtime_dir",
            Path(self.config_path).parent / ".runtime",
        )
        self.runtime_refresh = RuntimeRefreshCoordinator(
            runtime_dir,
            self.refresh_status_snapshot,
            parent=self,
        )
        self.transient_ui = TransientUiController(
            windows_provider=self._protected_windows,
            dismiss_callback=self.hide_transient_ui,
            parent=self,
        )
        self.rebuild_panel()

        self.activated.connect(self.on_tray_activated)
        application = QApplication.instance()
        if application is not None:
            application.aboutToQuit.connect(self.shutdown_ui)

        self.auto_start_timer = QTimer(self)
        self.auto_start_timer.setSingleShot(True)
        self.auto_start_timer.timeout.connect(self.auto_start_apps)
        self.auto_start_timer.start(1000)

    def auto_start_apps(self):
        print("Auto-starting apps with auto_start=true...")
        suppressed_ids = getattr(
            self,
            "startup_auto_start_suppressed_ids",
            None,
        )
        try:
            self.controller.reconcile()
            for mgr in self.managers:
                if getattr(mgr, "startup_auto_start_suppressed", False):
                    continue
                app_config = getattr(mgr, "app_config", None) or {}
                profiles = list(app_config.get("profiles") or [])
                if profiles:
                    running = self.controller.get_app_runs(mgr.name)
                    if any(
                        item.get("status") == "ORPHANED" for item in running
                    ):
                        print(f"  -> Skipping {mgr.name}: orphaned run must be recovered first")
                        continue
                    for profile in profiles:
                        if not profile_auto_start(
                            profile, app_config.get("auto_start", False)
                        ):
                            continue
                        args = list(profile.get("args") or [])
                        if any(
                            item.get("status") in {"STARTING", "RUNNING", "STOPPING", "ORPHANED"}
                            and list(item.get("args") or []) == args
                            for item in running
                        ):
                            continue
                        if not mgr.app_config.get("multi_run", False) and running:
                            break
                        if self.lifecycle_controller.request_start_profile(mgr, profile):
                            print(f"  -> Starting: {mgr.name} [{profile['id']}]")
                            running.append({"status": "STARTING", "args": args})
                    continue
                if self.controller.should_auto_start(mgr.name):
                    print(f"  -> Starting: {mgr.name}")
                    mgr.launch()
        finally:
            if suppressed_ids is not None:
                suppressed_ids.clear()

    def load_config(self):
        self._latest_status_snapshot = {}
        self.controller = AppController(self.config_path)
        tool_service = getattr(self, "tool_service", None)
        if tool_service is None:
            tool_service = AppToolService()
            self.tool_service = tool_service
        log_reader = getattr(self, "shared_log_reader", None)
        if log_reader is None:
            log_reader = BoundedLogReader()
            self.shared_log_reader = log_reader

        apps = self.controller.list_apps()
        for app in apps:
            if not app.get("enabled", True):
                continue

            allowed_os = app.get("os")
            if allowed_os:
                if isinstance(allowed_os, str):
                    allowed_os = [allowed_os]
                allowed_os = [str(x).lower() for x in allowed_os]

                is_visible = False
                if is_windows():
                    is_visible = any(
                        x in ["win", "windows", "win10", "win11"]
                        for x in allowed_os
                    )
                elif is_linux():
                    is_visible = any(
                        x in ["linux", "ubuntu", "debian"] for x in allowed_os
                    )
                if not is_visible:
                    continue

            self.managers.append(
                AppManager(
                    self.controller,
                    app["name"],
                    self.startup_auto_start_suppressed_ids,
                    tool_service,
                    log_reader,
                )
            )

    def _build_row_managers(self, snapshot=None):
        """Build the ordered list of row managers, expanding multi_run active instances."""
        row_specs = []
        for manager in self.managers:
            app_id = str(manager.app_id)
            app_status = (
                snapshot.get(app_id, {"status": "STOPPED", "instances": 0})
                if isinstance(snapshot, dict)
                else {"status": "STOPPED", "instances": 0}
            )
            runs = app_status.get("runs") or []
            manager.active_run_id = None
            manager.active_run_status = None
            if len(runs) == 1:
                manager.active_run_id = str(runs[0].get("run_id") or "") or None
                manager.active_run_status = dict(runs[0])
                merged_status = dict(app_status)
                merged_status.setdefault("run_id", manager.active_run_id)
                row_specs.append((manager, merged_status))
            elif manager.app_config.get("multi_run", False) and len(runs) >= 2:
                for idx, run_info in enumerate(runs, start=1):
                    instance_mgr = manager.for_instance(run_info, idx)
                    row_specs.append((instance_mgr, dict(run_info)))
            else:
                if len(runs) == 1:
                    merged_status = dict(app_status)
                    merged_status.setdefault("run_id", runs[0].get("run_id"))
                    row_specs.append((manager, merged_status))
                else:
                    row_specs.append((manager, dict(app_status)))
        return row_specs

    @staticmethod
    def _signature_for_specs(row_specs):
        return tuple(
            (
                str(mgr.app_id),
                getattr(mgr, "run_id", None),
                getattr(mgr, "instance_index", None),
            )
            for mgr, _status in row_specs
        )

    def _mount_row_specs(self, row_specs, *, force=False):
        """Keyed reconciliation: never rebuild all rows for one child's exit."""
        if force:
            for prior in self.row_widgets:
                prior.shutdown()
                prior.hide()
                prior.deleteLater()
        reusable = {} if force else {
            (str(row.manager.app_id), getattr(row, "run_id", None)): row
            for row in self.row_widgets
        }
        ordered = []
        for manager, status_info in row_specs:
            key = (str(manager.app_id), getattr(manager, "run_id", None))
            row = reusable.pop(key, None)
            if row is None:
                row = AppControlWidget(
                    manager,
                    parent=self.tray_panel.rows_container,
                    result_notifier=self.notify_app_tool_failure,
                    log_controller=self.log_controller,
                    lifecycle_controller=self.lifecycle_controller,
                )
                row.apply_status(status_info)
                row.context_requested.connect(self.show_app_context)
                row.refresh_requested.connect(self._row_refresh_requested)
                row.start_failed.connect(self._start_failed)
            else:
                row.rebind(manager, status_info)
            ordered.append(row)
        for old_row in reusable.values():
            old_row.shutdown()
            old_row.hide()
            old_row.deleteLater()
        self.row_widgets = ordered
        self._row_signature = self._signature_for_specs(row_specs)
        if ordered:
            rows = ordered
        else:
            empty = QLabel("No apps configured", self.tray_panel.rows_container)
            empty.setContentsMargins(10, 8, 10, 8)
            rows = [empty]
        self.tray_panel.reconcile_rows(rows)

    def rebuild_panel(self):
        self.log_controller.hide_popup()
        row_specs = self._build_row_managers()
        self._mount_row_specs(row_specs, force=True)

        self.tray_panel.clear_actions()
        config_status = self.tool_service.file_status(self.config_path)
        self.open_config_action = self.tray_panel.add_action(
            "Open Config",
            self.open_config,
            enabled=config_status.ok,
            tooltip=config_status.message,
        )
        self.stop_all_action = self.tray_panel.add_action(
            "Stop All Apps",
            self.stop_all_apps,
        )
        self.restart_action = self.tray_panel.add_action(
            "Restart Launcher",
            self.restart_app,
        )
        self.exit_action = self.tray_panel.add_action(
            "Exit Launcher",
            self.exit_app,
        )

    def _tray_anchor_and_screen(self):
        anchor = self.geometry()
        if anchor.isNull() or not anchor.isValid():
            cursor = QCursor.pos()
            anchor = QRect(cursor.x(), cursor.y(), 1, 1)
        screen = QGuiApplication.screenAt(anchor.center()) or QGuiApplication.primaryScreen()
        if screen is None:
            return anchor, QRect(anchor.x(), anchor.y(), 1, 1)
        return anchor, screen.availableGeometry()

    def _pinned_log_placement(self):
        tray_rect = self.tray_panel.frameGeometry()
        if tray_rect.isNull() or not tray_rect.isValid():
            _anchor, available = self._tray_anchor_and_screen()
            tray_rect = QRect(
                available.right() - max(1, self.tray_panel.minimumWidth()) + 1,
                available.bottom() - 260,
                max(1, self.tray_panel.minimumWidth()),
                240,
            )
        screen = (
            QGuiApplication.screenAt(tray_rect.center())
            or QGuiApplication.primaryScreen()
        )
        available = screen.availableGeometry() if screen is not None else tray_rect
        return tray_rect, available

    def _log_popup_placement(self):
        tray_rect, available = self._pinned_log_placement()
        return self.pinned_logs.transient_anchor_rect(tray_rect), available

    def _protected_windows(self):
        return (
            self.tray_panel,
            self.log_popup,
            self.app_context_popup,
            *self.pinned_logs.windows(),
        )

    def _tray_panel_hidden(self):
        self.runtime_refresh.stop()
        self.log_controller.hide_popup()
        self.app_context_popup.hide()
        self._release_idle_log_preferences()
        self._sync_transient_activity()

    def hide_transient_ui(self):
        self.app_context_popup.hide()
        self.log_controller.hide_popup()
        self.tray_panel.hide()
        self._release_idle_log_preferences()
        self._sync_transient_activity()

    def show_app_context(self, manager, global_pos):
        status = manager.terminal_status()
        context_run_id = manager.context_run_id()
        context_run_status = manager.context_run_status()
        self.app_context_popup.show_actions(
            global_pos,
            run_callback=lambda current=manager: self._run_with_terminal(current),
            run_enabled=status.ok,
            run_tooltip=status.message,
            terminal_callback=lambda current=manager: self._open_terminal(current),
            terminal_enabled=status.ok,
            terminal_tooltip=status.message,
            restart_callback=lambda current=manager: self._restart_run(current),
            restart_enabled=(
                bool(context_run_id)
                and self.lifecycle_controller is not None
                and context_run_status.get("status")
                in {"STARTING", "RUNNING", "STOPPING"}
                and not self.lifecycle_controller.is_pending(
                    f"{manager.app_id}:{context_run_id}",
                    app_id=manager.app_id,
                )
            ),
            restart_tooltip=(
                "Restart this exact run with its saved command and working directory"
                if context_run_id
                else "No active run to restart"
            ),
            recover_callback=lambda current=manager: self._recover_orphaned(current),
            recover_enabled=(
                bool(context_run_id)
                and context_run_status.get("status") == "ORPHANED"
                and self.lifecycle_controller is not None
                and not self.lifecycle_controller.is_pending(
                    f"{manager.app_id}:{context_run_id}", app_id=manager.app_id
                )
            ),
            recover_tooltip="Verify and recover this exact orphaned process tree",
        )
        self._sync_transient_activity()

    def _run_with_terminal(self, manager):
        result = manager.run_with_terminal()
        if not result.ok:
            self.showMessage(
                "Run with terminal failed",
                f"{manager.name}: {result.message}",
                QSystemTrayIcon.MessageIcon.Warning,
                5000,
            )

    def _restart_run(self, manager):
        run_id = manager.context_run_id()
        if not run_id or self.lifecycle_controller is None:
            return
        if not self.lifecycle_controller.request_restart(manager, run_id):
            self.showMessage(
                "Restart unavailable",
                f"{manager.name}: another lifecycle action is pending or this run cannot be restarted.",
                QSystemTrayIcon.MessageIcon.Warning,
                4000,
            )

    def _recover_orphaned(self, manager):
        run_id = manager.context_run_id()
        status = manager.context_run_status()
        if (
            not run_id or status.get("status") != "ORPHANED"
            or self.lifecycle_controller is None
        ):
            return
        answer = QMessageBox.question(
            None,
            "Recover Orphaned run",
            f"Recover {manager.name} ({run_id[:12]})?\n\n"
            "This will verify process identities and may force-stop only "
            "this run's keeper and managed process tree. Other runs are not targeted.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        if not self.lifecycle_controller.request_recover(manager, run_id):
            self.showMessage(
                "Recovery unavailable",
                f"{manager.name}: a lifecycle operation is pending.",
                QSystemTrayIcon.MessageIcon.Warning, 4000,
            )

    def _open_terminal(self, manager):
        result = manager.open_terminal()
        if not result.ok:
            self.showMessage(
                "Open terminal failed",
                f"{manager.name}: {result.message}",
                QSystemTrayIcon.MessageIcon.Warning,
                5000,
            )

    def _handle_log_pin(self, target, stream, pinned, panel):
        key = self.pinned_logs.key_for(target, stream)
        if pinned:
            self.pinned_logs.pin(
                target,
                stream,
                line_count=panel.line_count.value(),
                filter_expression=panel.filter_edit.text(),
            )
        else:
            self.pinned_logs.unpin(key)
        self._sync_transient_activity()
        return True

    def _pinned_logs_changed(self):
        self.log_controller.refresh_pin_state()
        self.log_controller.reposition_popup()
        self._release_idle_log_preferences()
        self._sync_transient_activity()

    def _log_viewer_closed(self):
        self._release_idle_log_preferences()
        self._sync_transient_activity()

    def _lifecycle_finished(self, target_key, ok, result):
        key = str(target_key)
        matching_ids = (
            str(manager.app_id)
            for manager in self.managers
            if key == str(manager.app_id) or key.startswith(f"{manager.app_id}:")
        )
        app_id = max(matching_ids, key=len, default=key)
        self._refresh_visible((app_id,))
        if not ok:
            message = str(result)
            self.showMessage(
                "Lifecycle action failed",
                f"{target_key}: {message}",
                QSystemTrayIcon.MessageIcon.Warning,
                5000,
            )

    def _start_failed(self, app_name, message):
        self.showMessage(
            "Start failed", f"{app_name}: {message}",
            QSystemTrayIcon.MessageIcon.Warning, 5000,
        )

    def _row_refresh_requested(self, app_id):
        self._refresh_visible((str(app_id),))

    def _refresh_visible(self, app_ids=None):
        if self.tray_panel.isVisible():
            return self.refresh_status_snapshot(app_ids)
        return None

    def refresh_status_snapshot(self, app_ids=None):
        self.status_snapshot_count += 1
        all_ids = tuple(manager.app_id for manager in self.managers)
        requested = tuple(
            str(value)
            for value in (
                app_ids
                if app_ids is not None
                else all_ids
            )
        )
        snapshot = self.controller.get_status_snapshot(requested)
        requested_set = set(requested)

        full_snapshot = dict(self._latest_status_snapshot)
        for app_id, status_info in snapshot.items():
            full_snapshot[str(app_id)] = dict(status_info)
        self._latest_status_snapshot = full_snapshot

        desired_specs = self._build_row_managers(full_snapshot)
        desired_signature = self._signature_for_specs(desired_specs)

        if self._row_signature is not None and desired_signature != self._row_signature:
            was_visible = self.tray_panel.isVisible()
            self._mount_row_specs(desired_specs)
            if was_visible:
                anchor, available = self._tray_anchor_and_screen()
                self.tray_panel.show_at(
                    anchor,
                    available,
                    reserved_top_height=self.log_popup.reserved_height,
                )
                self.log_controller.reposition_popup()
        else:
            spec_by_key = {
                (
                    str(mgr.app_id),
                    getattr(mgr, "run_id", None),
                    getattr(mgr, "instance_index", None),
                ): status_info
                for mgr, status_info in desired_specs
            }
            for row in self.row_widgets:
                app_id = str(row.manager.app_id)
                if app_ids is None or app_id in requested_set:
                    row_key = (
                        app_id,
                        getattr(row.manager, "run_id", None),
                        getattr(row.manager, "instance_index", None),
                    )
                    status_payload = spec_by_key.get(
                        row_key,
                        snapshot.get(app_id, {"status": "STOPPED", "instances": 0}),
                    )
                    row.apply_status(status_payload)

        active_apps = 0
        active_instances = 0
        for mgr in self.managers:
            st = full_snapshot.get(mgr.app_id, {"status": "STOPPED", "instances": 0})
            if st.get("status", "STOPPED") != "STOPPED":
                active_apps += 1
                active_instances += max(1, int(st.get("instances") or 1))
        update_header = getattr(self.tray_panel, "update_header_summary", None)
        if callable(update_header):
            update_header(active_apps, active_instances)

        return snapshot

    def _release_idle_log_preferences(self):
        if self.log_popup.isVisible() or self.pinned_logs.count():
            return
        self.log_preference_owner.request_shutdown()

    def _sync_transient_activity(self):
        transient = getattr(self, "transient_ui", None)
        if transient is not None:
            transient.sync_activity()

    def show_panel(self):
        anchor, available = self._tray_anchor_and_screen()
        self.refresh_status_snapshot()
        self.tray_panel.show_at(
            anchor,
            available,
            reserved_top_height=self.log_popup.reserved_height,
        )
        self.runtime_refresh.start()
        self.pinned_logs.ensure_visible_all()
        self.log_controller.reposition_popup()
        self._sync_transient_activity()

    def toggle_panel(self):
        if self.tray_panel.isVisible():
            self.tray_panel.hide()
        else:
            self.show_panel()

    def refresh_all(self):
        was_visible = self.tray_panel.isVisible()
        self.tray_panel.hide()
        self.managers = []
        self.load_config()
        self.rebuild_panel()
        if was_visible:
            self.show_panel()

    def on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Context:
            self.toggle_panel()
        elif reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.show_toast()

    def show_toast(self):
        active_apps = []
        snapshot = self.controller.get_status_snapshot(
            tuple(manager.app_id for manager in self.managers)
        )
        for mgr in self.managers:
            status_info = snapshot.get(
                mgr.app_id,
                {"status": "STOPPED", "instances": 0},
            )
            status = status_info.get("status", "STOPPED")
            if status != "STOPPED":
                runs = status_info.get("runs") or []
                if mgr.app_config.get("multi_run", False) and len(runs) > 1:
                    for idx, run in enumerate(runs, start=1):
                        active_apps.append(
                            f"• {mgr.name} #{idx} (PID {run.get('pid', '-')}): {mgr.get_status_text(run)}"
                        )
                else:
                    active_apps.append(
                        f"• {mgr.name}: {mgr.get_status_text(status_info)}"
                    )

        if active_apps:
            title = f"{len(active_apps)} Active Instance(s)"
            msg = "\n".join(active_apps)
        else:
            title = "Launcher Idle"
            msg = "No applications are currently running."
        self.showMessage(title, msg, QSystemTrayIcon.MessageIcon.Information, 3000)

    def open_config(self):
        result = self.tool_service.open_file(self.config_path)
        if not result.ok:
            self.notify_launcher_tool_failure(result)

    def stop_all_apps(self):
        lifecycle_controller = getattr(self, "lifecycle_controller", None)
        if lifecycle_controller is not None:
            return lifecycle_controller.request_stop_all(tuple(self.managers))
        if self.controller:
            return self.controller.stop_all()
        return 0

    def notify_launcher_tool_failure(self, result):
        self.showMessage(
            "Launcher action failed",
            result.message,
            QSystemTrayIcon.MessageIcon.Warning,
            5000,
        )

    def notify_app_tool_failure(self, app_name, result):
        self.showMessage(
            "Open folder failed",
            f"{app_name}: {result.message}",
            QSystemTrayIcon.MessageIcon.Warning,
            5000,
        )

    def _capture_launcher_ui_activity(self):
        snapshot = {
            "auto_start": None,
            "runtime_refresh": None,
            "ui_timers": [],
        }
        if hasattr(self, "auto_start_timer"):
            timer = self.auto_start_timer
            active = timer.isActive()
            remaining_ms = timer.remainingTime() if active else -1
            snapshot["auto_start"] = (timer, active, remaining_ms)

        timers = []
        runtime_refresh = getattr(self, "runtime_refresh", None)
        if runtime_refresh is not None:
            snapshot["runtime_refresh"] = (
                runtime_refresh,
                runtime_refresh.is_active,
            )
        if hasattr(self, "tray_panel"):
            timers.extend(self.tray_panel.findChildren(QTimer))
        if hasattr(self, "log_controller"):
            timers.extend(self.log_controller.findChildren(QTimer))
        if hasattr(self, "pinned_logs"):
            timers.extend(self.pinned_logs.findChildren(QTimer))
        unique = {id(timer): timer for timer in timers}
        snapshot["ui_timers"] = [
            (timer, timer.isActive()) for timer in unique.values()
        ]
        return snapshot

    def _stop_launcher_ui_activity(self):
        snapshot = self._capture_launcher_ui_activity()
        auto_start = snapshot["auto_start"]
        if auto_start is not None:
            auto_start[0].stop()
        runtime_refresh = getattr(self, "runtime_refresh", None)
        if runtime_refresh is not None:
            runtime_refresh.stop()
        for timer, _was_active in snapshot["ui_timers"]:
            timer.stop()
        return snapshot

    @staticmethod
    def _restore_launcher_ui_activity(snapshot):
        auto_start = snapshot.get("auto_start")
        if auto_start is not None:
            timer, was_active, remaining_ms = auto_start
            if was_active:
                timer.start(max(1, remaining_ms))
        for timer, was_active in snapshot.get("ui_timers", []):
            if was_active:
                timer.start()
        runtime_refresh = snapshot.get("runtime_refresh")
        if runtime_refresh is not None:
            coordinator, was_active = runtime_refresh
            if was_active:
                coordinator.start()

    def shutdown_ui(self):
        if getattr(self, "_ui_shutdown", False):
            return
        self._ui_shutdown = True
        auto_start = getattr(self, "auto_start_timer", None)
        if auto_start is not None:
            auto_start.stop()
        runtime_refresh = getattr(self, "runtime_refresh", None)
        if runtime_refresh is not None:
            runtime_refresh.stop()
        transient = getattr(self, "transient_ui", None)
        if transient is not None:
            transient.shutdown()
        for row in tuple(getattr(self, "row_widgets", ())):
            row.shutdown()
        lifecycle = getattr(self, "lifecycle_controller", None)
        if lifecycle is not None:
            lifecycle.shutdown()
        controller = getattr(self, "log_controller", None)
        if controller is not None:
            controller.shutdown()
        pinned = getattr(self, "pinned_logs", None)
        if pinned is not None:
            pinned.shutdown()
        preferences = getattr(self, "log_preference_owner", None)
        if preferences is not None:
            preferences.shutdown()
        context = getattr(self, "app_context_popup", None)
        if context is not None:
            context.hide()
        popup = getattr(self, "log_popup", None)
        if popup is not None:
            popup.hide()
        panel = getattr(self, "tray_panel", None)
        if panel is not None:
            panel.hide()

    def _shutdown_log_controller(self):
        self.shutdown_ui()

    def _spawn_replacement_launcher(self):
        project_root = os.path.dirname(os.path.abspath(__file__))
        kwargs = {
            "cwd": project_root,
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if is_windows():
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        else:
            kwargs["start_new_session"] = True
        launcher_argv = getattr(self, "launcher_argv", tuple(sys.argv))
        return subprocess.Popen([sys.executable] + list(launcher_argv), **kwargs)

    def restart_app(self):
        if self._restart_requested:
            return
        self._restart_requested = True
        self.restart_action.setEnabled(False)
        ui_activity = self._stop_launcher_ui_activity()

        released_lock = bool(self.instance_lock and self.instance_lock.acquired)
        if released_lock:
            self.instance_lock.release()

        try:
            self._spawn_replacement_launcher()
        except Exception as exc:
            lock_restored = not released_lock or self.instance_lock.acquire()
            if not lock_restored:
                self.showMessage(
                    "Restart failed",
                    f"Could not restore launcher lock: {exc}",
                    QSystemTrayIcon.MessageIcon.Critical,
                    5000,
                )
                QApplication.quit()
                return
            self._restart_requested = False
            self.restart_action.setEnabled(True)
            self._restore_launcher_ui_activity(ui_activity)
            self.showMessage(
                "Restart failed",
                str(exc),
                QSystemTrayIcon.MessageIcon.Critical,
                5000,
            )
            return

        SystemTrayApp.shutdown_ui(self)
        QApplication.quit()

    def exit_app(self):
        self._stop_launcher_ui_activity()
        SystemTrayApp.shutdown_ui(self)
        QApplication.quit()


def main():
    try:
        launcher_args = parse_launcher_args(sys.argv)
    except ValueError as exc:
        print(f"[ERROR] {exc}")
        return 2

    app = QApplication(list(launcher_args.qt_argv))
    app.setQuitOnLastWindowClosed(
        False
    )  # Important: Do not exit when window is closed (since we have no window)

    runtime_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".runtime")
    instance_lock = SingleInstanceLock(os.path.join(runtime_dir, "launcher.lock"))
    if not instance_lock.acquire():
        QMessageBox.information(
            None,
            "Launcher already running",
            "Another launcher instance is already active.",
        )
        return 1
    app._single_instance_lock = instance_lock

    # Create icon
    if os.path.exists("icon.png"):
        icon = QIcon("icon.png")
    else:
        # Fallback system icon
        icon = app.style().standardIcon(app.style().StandardPixmap.SP_ComputerIcon)

    tray = SystemTrayApp(
        icon,
        instance_lock=instance_lock,
        config_path=launcher_args.config_path,
        launcher_argv=launcher_args.launcher_argv,
    )
    tray.show()

    # Start Toast
    tray.showMessage(
        "Launcher Started",
        "Right-click icon to manage apps.",
        QSystemTrayIcon.MessageIcon.Information,
        2000,
    )

    try:
        return app.exec()
    finally:
        instance_lock.release()


if __name__ == "__main__":
    sys.exit(main())
