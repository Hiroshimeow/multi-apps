from __future__ import annotations

from PyQt6.QtCore import QPoint, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .log_hover import LogTarget

_START_BTN_STYLE = (
    "QPushButton { padding: 1px 6px; border-radius: 4px; font-weight: 600; }"
    "QPushButton:enabled { color: #1b5e20; }"
)
_STOP_BTN_STYLE = (
    "QPushButton { padding: 1px 6px; border-radius: 4px; font-weight: 600; }"
    "QPushButton:enabled { color: #b71c1c; }"
)
_LOG_BTN_STYLE = (
    "QPushButton { padding: 1px 6px; border-radius: 4px; }"
)


class AppNameLabel(QLabel):
    """Clickable app label that opens the configured working directory."""

    left_clicked = pyqtSignal()
    context_requested = pyqtSignal(QPoint)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.left_clicked.emit()
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton:
            self.context_requested.emit(event.globalPosition().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        is_menu_key = event.key() == Qt.Key.Key_Menu
        is_shift_f10 = (
            event.key() == Qt.Key.Key_F10
            and bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        )
        if is_menu_key or is_shift_f10:
            self.context_requested.emit(self.mapToGlobal(self.rect().bottomLeft()))
            event.accept()
            return
        super().keyPressEvent(event)


class HoverLogButton(QPushButton):
    """Log button with live hover and an explicit right-click file action."""

    hover_entered = pyqtSignal()
    hover_left = pyqtSignal()
    secondary_clicked = pyqtSignal()

    def enterEvent(self, event):
        self.hover_entered.emit()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.hover_left.emit()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            self.secondary_clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)


class AppControlWidget(QWidget):
    """Presenter-only app/instance row; the tray coordinator owns status refreshes."""

    context_requested = pyqtSignal(object, object)
    refresh_requested = pyqtSignal(str)

    def __init__(
        self,
        manager,
        parent=None,
        result_notifier=None,
        log_controller=None,
        lifecycle_controller=None,
    ):
        super().__init__(parent)
        self.manager = manager
        self.result_notifier = result_notifier
        self.log_controller = log_controller
        self.lifecycle_controller = lifecycle_controller
        run_id = getattr(manager, "run_id", None)
        self.run_id = run_id if isinstance(run_id, str) and run_id else None
        instance_index = getattr(manager, "instance_index", None)
        self.instance_index = (
            instance_index
            if type(instance_index) is int and instance_index > 0
            else None
        )
        target_id = (
            f"{manager.app_id}:{self.run_id}"
            if self.run_id
            else str(manager.app_id)
        )
        self.target_id = target_id
        self.log_target = LogTarget(target_id, manager)
        self._shutdown = False
        initial_status = getattr(manager, "instance_status", None)
        self._status_info = dict(
            initial_status
            if isinstance(initial_status, dict)
            else {"status": "STOPPED", "instances": 0}
        )

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self.top_row = QWidget(self)
        layout = QHBoxLayout(self.top_row)
        left_margin = 18 if (self.instance_index or 0) > 1 else 8
        layout.setContentsMargins(left_margin, 3, 8, 3)
        layout.setSpacing(4)

        self.name_container = QWidget(self.top_row)
        self.name_container.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )
        name_layout = QVBoxLayout(self.name_container)
        name_layout.setContentsMargins(0, 0, 0, 0)
        name_layout.setSpacing(0)

        display_name = getattr(manager, "display_name", None)
        if not isinstance(display_name, str) or not display_name:
            display_name = manager.name
        self.lbl_name = AppNameLabel(display_name)
        self.lbl_name.setTextFormat(Qt.TextFormat.PlainText)
        name_font = self.lbl_name.font()
        name_font.setBold(True)
        self.lbl_name.setFont(name_font)
        self.lbl_name.left_clicked.connect(self.on_name_clicked)
        self.lbl_name.context_requested.connect(self._context_requested)
        instance_hint = (
            f" (Instance #{self.instance_index} • {self.run_id[:8]})"
            if self.run_id and self.instance_index
            else ""
        )
        self.lbl_name.setToolTip(
            f"{manager.name}{instance_hint}\n"
            "Left-click to open the application working directory.\n"
            "Right-click, Menu, or Shift+F10 to open app actions."
        )
        self.lbl_name.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )
        self.lbl_name.setMinimumWidth(96)
        self.name_container.setMinimumWidth(96)

        self.lbl_pid = QLabel("PID: -")
        pid_font = self.lbl_pid.font()
        if pid_font.pointSize() > 0:
            pid_font.setPointSize(max(7, pid_font.pointSize() - 2))
        self.lbl_pid.setFont(pid_font)
        self.lbl_pid.setStyleSheet("color: #808080;")
        name_layout.addWidget(self.lbl_name)
        name_layout.addWidget(self.lbl_pid)

        self.lbl_status = QLabel()
        self.lbl_status.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        timestamp_width = self.lbl_status.fontMetrics().horizontalAdvance(
            "2000-00-00 00:00:00"
        )
        self.lbl_status.setMinimumWidth(timestamp_width + 6)
        self.lbl_status.setContentsMargins(2, 0, 4, 0)

        self.btn_start = QPushButton("Start")
        self.btn_start.setToolTip(
            f"Start a new instance of {manager.name}"
            if manager.app_config.get("multi_run", False)
            else f"Start {manager.name}"
        )
        self.btn_start.setStyleSheet(_START_BTN_STYLE)
        self.btn_start.clicked.connect(self.on_start)

        stop_target_label = (
            f"{manager.name} #{self.instance_index}"
            if self.instance_index
            else manager.name
        )
        self.btn_stop = QPushButton("Stop")
        self.btn_stop.setToolTip(f"Stop {stop_target_label}")
        self.btn_stop.setStyleSheet(_STOP_BTN_STYLE)
        self.btn_stop.clicked.connect(self.on_stop)

        self.btn_ologs = HoverLogButton("O.Logs")
        self.btn_ologs.setToolTip(
            "Click to view output log; right-click to open the physical file"
        )
        self.btn_ologs.setStyleSheet(_LOG_BTN_STYLE)
        if self.log_controller is not None:
            self.btn_ologs.clicked.connect(
                lambda: self.log_controller.open_target(self.log_target, "stdout")
            )
        else:
            self.btn_ologs.clicked.connect(self.manager.view_output_log)
        self.btn_ologs.secondary_clicked.connect(self.manager.view_output_log)

        self.btn_elogs = HoverLogButton("E.Logs")
        self.btn_elogs.setToolTip(
            "Click to view error log; right-click to open the physical file"
        )
        self.btn_elogs.setStyleSheet(_LOG_BTN_STYLE)
        if self.log_controller is not None:
            self.btn_elogs.clicked.connect(
                lambda: self.log_controller.open_target(self.log_target, "stderr")
            )
        else:
            self.btn_elogs.clicked.connect(self.manager.view_error_log)
        self.btn_elogs.secondary_clicked.connect(self.manager.view_error_log)

        for button in (
            self.btn_start,
            self.btn_stop,
            self.btn_ologs,
            self.btn_elogs,
        ):
            self._fit_button_to_caption(button)

        layout.addWidget(self.name_container)
        layout.addWidget(self.lbl_status)
        layout.addWidget(self.btn_start)
        layout.addWidget(self.btn_stop)
        layout.addWidget(self.btn_ologs)
        layout.addWidget(self.btn_elogs)
        layout.setStretch(0, 1)
        root_layout.addWidget(self.top_row)

        if self.log_controller is not None:
            self.btn_ologs.hover_entered.connect(self._stdout_entered)
            self.btn_ologs.hover_left.connect(self._stdout_left)
            self.btn_elogs.hover_entered.connect(self._stderr_entered)
            self.btn_elogs.hover_left.connect(self._stderr_left)
        if self.lifecycle_controller is not None:
            self.lifecycle_controller.pending_changed.connect(self._pending_changed)

        root_layout.activate()
        self.setMinimumWidth(max(self.top_row.sizeHint().width(), 500))

        self.apply_status(self._status_info)

    def _stdout_entered(self):
        self.log_controller.hover_enter(self.log_target, "stdout")

    def _stdout_left(self):
        self.log_controller.hover_leave(self.log_target, "stdout")

    def _stderr_entered(self):
        self.log_controller.hover_enter(self.log_target, "stderr")

    def _stderr_left(self):
        self.log_controller.hover_leave(self.log_target, "stderr")

    def _context_requested(self, global_pos):
        self.context_requested.emit(self.manager, global_pos)

    def _pending_changed(self, pending_key, _pending):
        key_str = str(pending_key)
        app_id = str(self.manager.app_id)
        target_id = getattr(self, "target_id", app_id)
        active_run_id = getattr(self.manager, "active_run_id", None)
        if key_str in {app_id, target_id} or (
            active_run_id and key_str == f"{app_id}:{active_run_id}"
        ):
            self.update_ui()

    def shutdown(self):
        if self._shutdown:
            return
        self._shutdown = True
        try:
            self.lbl_name.context_requested.disconnect(self._context_requested)
        except (TypeError, RuntimeError):
            pass
        if self.log_controller is not None:
            for signal, callback in (
                (self.btn_ologs.hover_entered, self._stdout_entered),
                (self.btn_ologs.hover_left, self._stdout_left),
                (self.btn_elogs.hover_entered, self._stderr_entered),
                (self.btn_elogs.hover_left, self._stderr_left),
            ):
                try:
                    signal.disconnect(callback)
                except (TypeError, RuntimeError):
                    pass
        if self.lifecycle_controller is not None:
            try:
                self.lifecycle_controller.pending_changed.disconnect(self._pending_changed)
            except (TypeError, RuntimeError):
                pass

    @staticmethod
    def _fit_button_to_caption(button):
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setFixedHeight(max(24, min(26, button.sizeHint().height())))
        text_width = button.fontMetrics().horizontalAdvance(button.text()) + 24
        button.setMinimumWidth(max(button.sizeHint().width(), text_width))

    def apply_status(self, status_info):
        self._status_info = dict(status_info or {"status": "STOPPED", "instances": 0})
        if getattr(self, "run_id", None):
            self.manager.instance_status = self._status_info
        active_run_id = getattr(self.manager, "active_run_id", None)
        if active_run_id and str(self._status_info.get("run_id") or "") == active_run_id:
            self.manager.active_run_status = self._status_info
        self.update_ui()

    def update_ui(self, status_info=None):
        if status_info is not None:
            self._status_info = dict(status_info)
        status_info = getattr(
            self,
            "_status_info",
            {"status": "STOPPED", "instances": 0},
        )
        status = status_info.get("status", "STOPPED")
        presentation = self.manager.get_status_presentation(status_info)
        self.lbl_status.setText(presentation["text"])
        self.lbl_status.setStyleSheet(f"color: {presentation['color']};")
        self.lbl_status.setToolTip(presentation["tooltip"])

        pid_presentation = self.manager.get_pid_presentation(status_info)
        self.lbl_pid.setText(pid_presentation["text"])
        self.lbl_pid.setToolTip(pid_presentation["tooltip"])

        multi_run = self.manager.app_config.get("multi_run", False)
        lifecycle_controller = getattr(self, "lifecycle_controller", None)
        target_id = getattr(self, "target_id", self.manager.app_id)
        active_run_id = getattr(self.manager, "active_run_id", None)
        lifecycle_target = (
            f"{self.manager.app_id}:{active_run_id}"
            if active_run_id
            else target_id
        )
        pending = (
            lifecycle_controller is not None
            and lifecycle_controller.is_pending(
                lifecycle_target,
                app_id=self.manager.app_id,
            )
        )
        if pending:
            self.lbl_status.setText("Working...")
            self.lbl_status.setStyleSheet("color: #c58b00;")
            self.lbl_status.setToolTip("Lifecycle action is running in the background")
        controllable = status in {"STARTING", "RUNNING", "STOPPING"}
        self.btn_stop.setEnabled(controllable and not pending)
        self.btn_start.setEnabled((status == "STOPPED" or multi_run) and not pending)

    def on_start(self):
        self.manager.launch(
            manual=True,
            parent=self,
            status_info=self._status_info,
        )
        self.refresh_requested.emit(str(self.manager.app_id))

    def on_stop(self):
        lifecycle_controller = getattr(self, "lifecycle_controller", None)
        run_id = getattr(self, "run_id", None)
        if (
            run_id is None
            and self.manager.app_config.get("multi_run", False)
            and isinstance(getattr(self, "_status_info", None), dict)
        ):
            candidate = self._status_info.get("run_id")
            if candidate and self._status_info.get("status") in {
                "STARTING",
                "RUNNING",
                "STOPPING",
            }:
                run_id = str(candidate)

        if lifecycle_controller is not None:
            if run_id is not None and getattr(self.manager, "run_id", None) is None:
                lifecycle_controller.request_stop(self.manager, run_id=run_id)
            else:
                lifecycle_controller.request_stop(self.manager)
        else:
            if run_id is not None and hasattr(self.manager, "stop_run"):
                self.manager.stop_run(run_id)
            else:
                self.manager.stop_all()
        self.refresh_requested.emit(str(self.manager.app_id))

    def _notify_result(self, result):
        if not result.ok and self.result_notifier is not None:
            self.result_notifier(self.manager.name, result)

    def on_name_clicked(self):
        self._notify_result(self.manager.open_workdir())
