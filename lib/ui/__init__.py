"""Focused UI components used by the launcher."""

from __future__ import annotations

import importlib

from .app_tools import AppToolActionResult, AppToolService
from .log_filter import (
    FILTER_WARNING_STANDALONE_BANG,
    FilteredLine,
    HighlightRange,
    LogFilterResult,
    LogFilterResultState,
    LogFilterSpec,
    apply_log_filter,
    highlight_ranges,
    parse_filter_expression,
)
from .log_preferences import (
    LogPanelPreference,
    LogPanelPreferenceStore,
    default_log_preferences_path,
)
from .log_reader import (
    DEFAULT_MAX_BYTES,
    DEFAULT_TAIL_LINES,
    MAX_READ_BYTES,
    MAX_TAIL_LINES,
    MIN_READ_BYTES,
    MIN_TAIL_LINES,
    BoundedLogReader,
    LogChangeKind,
    LogReader,
    LogSnapshot,
    LogSnapshotState,
    classify_log_change,
)

_LAZY_QT_EXPORTS = {
    "AppContextPopup": (".app_context_popup", "AppContextPopup"),
    "compute_context_popup_rect": (".app_context_popup", "compute_context_popup_rect"),
    "AppControlWidget": (".app_row", "AppControlWidget"),
    "AppNameLabel": (".app_row", "AppNameLabel"),
    "HoverLogButton": (".app_row", "HoverLogButton"),
    "FILTER_SOFT_MIN_WIDTH": (".inline_log_panel", "FILTER_SOFT_MIN_WIDTH"),
    "InlineLogPanel": (".inline_log_panel", "InlineLogPanel"),
    "LogRangeHighlighter": (".inline_log_panel", "LogRangeHighlighter"),
    "PANEL_EMERGENCY_MIN_HEIGHT": (".inline_log_panel", "PANEL_EMERGENCY_MIN_HEIGHT"),
    "PANEL_MAX_HEIGHT": (".inline_log_panel", "PANEL_MAX_HEIGHT"),
    "PANEL_PREFERRED_HEIGHT": (".inline_log_panel", "PANEL_PREFERRED_HEIGHT"),
    "BackgroundCommandExecutor": (".lifecycle_commands", "BackgroundCommandExecutor"),
    "LifecycleCommandController": (".lifecycle_commands", "LifecycleCommandController"),
    "LatestLogReader": (".log_hover", "LatestLogReader"),
    "LogHoverController": (".log_hover", "LogHoverController"),
    "LogTarget": (".log_hover", "LogTarget"),
    "LogPreferenceOwner": (".log_preference_owner", "LogPreferenceOwner"),
    "LogPopupWindow": (".log_popup", "LogPopupWindow"),
    "PinnedLogWindow": (".log_popup", "PinnedLogWindow"),
    "compute_log_popup_rect": (".log_popup", "compute_log_popup_rect"),
    "MultiLogReader": (".pinned_logs", "MultiLogReader"),
    "PinnedLogManager": (".pinned_logs", "PinnedLogManager"),
    "compute_initial_pinned_log_rect": (
        ".pinned_logs",
        "compute_initial_pinned_log_rect",
    ),
    "compute_pinned_log_rects": (".pinned_logs", "compute_pinned_log_rects"),
    "recover_pinned_log_rect": (".pinned_logs", "recover_pinned_log_rect"),
    "TrayActionButton": (".tray_panel", "TrayActionButton"),
    "TrayPanelWindow": (".tray_panel", "TrayPanelWindow"),
    "compute_tray_panel_rect": (".tray_panel", "compute_tray_panel_rect"),
    "TransientUiController": (".transient_ui", "TransientUiController"),
}


def __getattr__(name: str):
    target = _LAZY_QT_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = target
    module = importlib.import_module(module_name, __name__)
    value = getattr(module, attr_name)
    globals()[name] = value
    return value


__all__ = [
    "compute_initial_pinned_log_rect",
    "compute_pinned_log_rects",
    "compute_context_popup_rect",
    "TransientUiController",
    "PinnedLogManager",
    "MultiLogReader",
    "LifecycleCommandController",
    "BackgroundCommandExecutor",
    "AppContextPopup",
    "AppControlWidget",
    "AppNameLabel",
    "AppToolActionResult",
    "AppToolService",
    "BoundedLogReader",
    "DEFAULT_MAX_BYTES",
    "DEFAULT_TAIL_LINES",
    "FILTER_SOFT_MIN_WIDTH",
    "FILTER_WARNING_STANDALONE_BANG",
    "FilteredLine",
    "HighlightRange",
    "HoverLogButton",
    "InlineLogPanel",
    "LatestLogReader",
    "LogChangeKind",
    "LogFilterResult",
    "LogFilterResultState",
    "LogFilterSpec",
    "LogHoverController",
    "LogPanelPreference",
    "LogPreferenceOwner",
    "LogPanelPreferenceStore",
    "LogPopupWindow",
    "PinnedLogWindow",
    "LogRangeHighlighter",
    "LogReader",
    "LogSnapshot",
    "LogSnapshotState",
    "LogTarget",
    "MAX_READ_BYTES",
    "MAX_TAIL_LINES",
    "MIN_READ_BYTES",
    "MIN_TAIL_LINES",
    "PANEL_EMERGENCY_MIN_HEIGHT",
    "PANEL_MAX_HEIGHT",
    "PANEL_PREFERRED_HEIGHT",
    "TrayActionButton",
    "TrayPanelWindow",
    "apply_log_filter",
    "classify_log_change",
    "compute_log_popup_rect",
    "compute_tray_panel_rect",
    "default_log_preferences_path",
    "highlight_ranges",
    "parse_filter_expression",
    "recover_pinned_log_rect",
]
