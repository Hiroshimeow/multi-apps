import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest.mock import MagicMock

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QTextCursor
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QFrame

from lib.ui.inline_log_panel import (
    FILTER_SOFT_MIN_WIDTH,
    InlineLogPanel,
    LogRangeHighlighter,
    PANEL_EMERGENCY_MIN_HEIGHT,
    PANEL_MAX_HEIGHT,
    PANEL_PREFERRED_HEIGHT,
)
from lib.ui.log_reader import DEFAULT_MAX_BYTES, LogSnapshot, LogSnapshotState


_QT_APP = QApplication.instance() or QApplication([])


def ready_snapshot(*lines, size=None, identity=(1, 1), truncated=False):
    return LogSnapshot(
        path="C:/logs/demo.log",
        state=LogSnapshotState.READY,
        lines=tuple(lines),
        size_bytes=size if size is not None else sum(len(line) + 1 for line in lines),
        file_identity=identity,
        truncated=truncated,
    )


class InlineLogPanelWidgetTests(unittest.TestCase):
    def setUp(self):
        self.host = QFrame()
        self.host.resize(800, 260)
        self.panel = InlineLogPanel(self.host)
        self.panel.resize(760, 220)
        self.host.show()
        QApplication.processEvents()

    def tearDown(self):
        self.host.close()
        self.host.deleteLater()
        QApplication.processEvents()

    def test_hierarchy_defaults_and_plain_text_contract(self):
        self.assertIsInstance(self.panel, QFrame)
        self.assertFalse(self.panel.isWindow())
        self.assertFalse(self.panel.isVisible())
        self.assertEqual(self.panel.stream_label.text(), "stdout")
        self.assertEqual(self.panel.line_count.value(), 100)
        self.assertEqual(self.panel.line_count.minimum(), 10)
        self.assertEqual(self.panel.line_count.maximum(), 5000)
        self.assertTrue(self.panel.log_view.isReadOnly())
        self.assertEqual(
            self.panel.log_view.lineWrapMode(),
            self.panel.log_view.LineWrapMode.NoWrap,
        )
        self.assertEqual(self.panel.filter_label.buddy(), self.panel.filter_edit)
        self.assertEqual(self.panel.lines_label.buddy(), self.panel.line_count)
        self.assertIn("!term excludes", self.panel.filter_edit.toolTip())

    def test_compact_log_toolbar_fits_pinned_width_without_clipping(self):
        self.panel.resize(520, 220)
        self.panel.set_source_name("Copy-Content")
        self.panel.set_stream("combined")
        self.panel.set_pin_state(True)
        self.panel.set_runtime_metadata({
            "port": "9999", "args": '--port 9999 --root "C:/Long Path"',
            "command": "uv run main.py", "pid": "24776", "run_id": "run-123",
        })
        self.panel.show()
        QApplication.processEvents()

        for widget in (
            self.panel.meta_port,
            self.panel.meta_args,
            self.panel.meta_pid,
            self.panel.source_label,
            self.panel.stream_label,
            self.panel.state_label,
            self.panel.pin_button,
            self.panel.filter_label,
            self.panel.filter_edit,
            self.panel.lines_label,
            self.panel.line_count,
        ):
            with self.subTest(widget=widget.objectName() or type(widget).__name__):
                self.assertTrue(widget.isVisible())
                top_left = widget.mapTo(self.panel, QPoint(0, 0))
                self.assertGreaterEqual(top_left.x(), 0)
                self.assertGreaterEqual(top_left.y(), 0)
                self.assertLessEqual(top_left.x() + widget.width(), self.panel.width())
                self.assertLessEqual(top_left.y() + widget.height(), self.panel.height())
        self.assertGreaterEqual(self.panel.log_view.height(), 50)

    def test_long_source_name_elides_but_keeps_full_tooltip(self):
        source = "Lantern-" + "very-long-name-" * 15
        self.panel.set_source_name(source)
        self.panel.show()
        QApplication.processEvents()
        self.assertEqual(self.panel.source_label.toolTip(), source)
        self.assertLessEqual(
            self.panel.source_label.fontMetrics().horizontalAdvance(
                self.panel.source_label.text()
            ),
            180,
        )
        self.assertNotEqual(self.panel.source_label.text(), source)

    def test_ready_filter_highlights_and_copy_plain_text(self):
        self.panel.show()
        self.panel.set_stream("stdout")
        self.panel.filter_edit.setText("[alpha,beta,!drop-me]")
        self.panel.update_snapshot(
            ready_snapshot("alpha one", "drop-me alpha", "beta two")
        )
        QApplication.processEvents()

        self.assertEqual(self.panel.log_view.toPlainText(), "alpha one\nbeta two")
        self.assertEqual(self.panel.state_label.text(), "Live")
        self.assertIsInstance(self.panel.highlighter, LogRangeHighlighter)
        self.assertEqual(len(self.panel.highlighter.ranges_by_block), 2)
        cursor = self.panel.log_view.textCursor()
        cursor.select(QTextCursor.SelectionType.Document)
        self.panel.log_view.setTextCursor(cursor)
        self.assertEqual(cursor.selectedText(), "alpha one\u2029beta two")
        self.assertNotIn("<", self.panel.log_view.toPlainText())

    def test_exact_empty_missing_unreadable_and_fully_filtered_states(self):
        cases = (
            (
                LogSnapshot("x", LogSnapshotState.MISSING),
                "Log file missing",
            ),
            (
                LogSnapshot("x", LogSnapshotState.EMPTY, file_identity=(1, 1)),
                "Log is empty",
            ),
            (
                LogSnapshot(
                    "x",
                    LogSnapshotState.UNREADABLE,
                    size_bytes=4,
                    file_identity=(1, 1),
                    error="OSError: late io",
                ),
                "Cannot read log",
            ),
        )
        for snapshot, expected in cases:
            with self.subTest(expected=expected):
                self.panel.update_snapshot(snapshot)
                self.assertEqual(self.panel.state_label.text(), expected)
                self.assertEqual(self.panel.log_view.toPlainText(), "")
        self.panel.filter_edit.setText("!alpha")
        self.panel.update_snapshot(ready_snapshot("alpha"))
        self.assertEqual(self.panel.state_label.text(), "All lines filtered")
        self.assertEqual(self.panel.log_view.toPlainText(), "")

    def test_standalone_bang_warning_is_nonfatal(self):
        self.panel.filter_edit.setText("!")
        self.panel.update_snapshot(ready_snapshot("line"))
        self.assertEqual(self.panel.log_view.toPlainText(), "line")
        self.assertEqual(self.panel.state_label.text(), "Live")
        self.assertIn("Standalone ! ignored", self.panel.state_label.toolTip())

    def test_unchanged_snapshot_does_not_replace_document_or_selection(self):
        snapshot = ready_snapshot("alpha", "beta")
        self.panel.update_snapshot(snapshot)
        document = self.panel.log_view.document()
        cursor = self.panel.log_view.textCursor()
        cursor.setPosition(1)
        cursor.setPosition(4, QTextCursor.MoveMode.KeepAnchor)
        self.panel.log_view.setTextCursor(cursor)

        changed = self.panel.update_snapshot(snapshot)

        self.assertFalse(changed)
        self.assertIs(self.panel.log_view.document(), document)
        current = self.panel.log_view.textCursor()
        self.assertEqual((current.anchor(), current.position()), (1, 4))
        self.assertEqual(current.selectedText(), "lph")

    def test_appended_refresh_preserves_selection_caret_direction_and_focus(self):
        first = ready_snapshot("zero", "alpha target", "tail", size=24)
        second = ready_snapshot("zero", "alpha target", "tail", "new", size=28)
        self.panel.show()
        self.panel.update_snapshot(first)
        self.panel.log_view.setFocus()
        text = self.panel.log_view.toPlainText()
        start = text.index("alpha")
        cursor = self.panel.log_view.textCursor()
        cursor.setPosition(start + len("alpha"))
        cursor.setPosition(start, QTextCursor.MoveMode.KeepAnchor)
        self.panel.log_view.setTextCursor(cursor)
        before = self.panel.log_view.textCursor()
        self.assertGreater(before.anchor(), before.position())

        self.panel.update_snapshot(second)
        QApplication.processEvents()

        after = self.panel.log_view.textCursor()
        self.assertEqual(after.selectedText(), "alpha")
        self.assertGreater(after.anchor(), after.position())
        self.assertTrue(self.panel.log_view.hasFocus())

    def test_duplicate_selection_survives_bounded_tail_prefix_eviction(self):
        clipboard = QApplication.clipboard()
        previous_clipboard = clipboard.text()
        try:
            old_lines = ("same", "X", "same", "Y", "same", "Z")
            new_lines = ("X", "same", "Y", "same", "Z", "N")
            self.panel.show()
            self.panel.update_snapshot(ready_snapshot(*old_lines, size=100))
            self.panel.log_view.setFocus()

            old_text = self.panel.log_view.toPlainText()
            start = old_text.index("same", old_text.index("same") + 1)
            end = old_text.index("Y") + 1
            cursor = self.panel.log_view.textCursor()
            cursor.setPosition(start)
            cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
            self.panel.log_view.setTextCursor(cursor)
            before = self.panel.log_view.textCursor()
            before_direction = before.anchor() < before.position()
            self.panel.log_view.copy()
            self.assertEqual(clipboard.text(), "same\nY")

            self.panel.update_snapshot(ready_snapshot(*new_lines, size=110))
            QApplication.processEvents()
            self.panel.log_view.copy()

            after = self.panel.log_view.textCursor()
            new_text = self.panel.log_view.toPlainText()
            expected_start = new_text.index("same")
            expected_end = new_text.index("Y") + 1
            self.assertEqual(
                (after.anchor(), after.position()),
                (expected_start, expected_end),
            )
            self.assertEqual(after.selectedText(), "same\u2029Y")
            self.assertEqual(after.anchor() < after.position(), before_direction)
            self.assertEqual(clipboard.text(), "same\nY")
            self.assertTrue(self.panel.log_view.hasFocus())
        finally:
            clipboard.setText(previous_clipboard)

    def test_scroll_status_pauses_and_resumes(self):
        lines = tuple(f"line-{index:03d}" for index in range(200))
        self.panel.resize(500, 180)
        self.panel.show()
        self.panel.update_snapshot(ready_snapshot(*lines))
        QApplication.processEvents()
        bar = self.panel.log_view.verticalScrollBar()
        bar.setValue(max(0, bar.maximum() // 2))
        QApplication.processEvents()
        self.assertEqual(self.panel.state_label.text(), "Live paused while scrolled")
        bar.setValue(bar.maximum())
        QApplication.processEvents()
        self.assertEqual(self.panel.state_label.text(), "Live")

    def test_bottom_follow_stays_at_bottom_during_append(self):
        lines = tuple(f"line-{index:03d}" for index in range(120))
        self.panel.resize(500, 180)
        self.panel.show()
        self.panel.update_snapshot(ready_snapshot(*lines, size=1800))
        QApplication.processEvents()
        bar = self.panel.log_view.verticalScrollBar()
        bar.setValue(bar.maximum())

        self.panel.update_snapshot(
            ready_snapshot(*lines, "appended", size=1810)
        )
        QApplication.processEvents()

        self.assertEqual(bar.value(), bar.maximum())
        self.assertEqual(self.panel.state_label.text(), "Live")

    def test_copy_result_stays_stable_across_append(self):
        clipboard = QApplication.clipboard()
        previous = clipboard.text()
        try:
            self.panel.show()
            self.panel.update_snapshot(
                ready_snapshot("zero", "copy target", "tail", size=24)
            )
            text = self.panel.log_view.toPlainText()
            start = text.index("copy target")
            cursor = self.panel.log_view.textCursor()
            cursor.setPosition(start)
            cursor.setPosition(start + len("copy target"), QTextCursor.MoveMode.KeepAnchor)
            self.panel.log_view.setTextCursor(cursor)
            self.panel.log_view.setFocus()
            self.panel.log_view.copy()
            self.assertEqual(clipboard.text(), "copy target")

            self.panel.update_snapshot(
                ready_snapshot("zero", "copy target", "tail", "new", size=28)
            )
            self.panel.log_view.copy()

            self.assertEqual(clipboard.text(), "copy target")
            self.assertEqual(
                self.panel.log_view.textCursor().selectedText(),
                "copy target",
            )
            self.assertTrue(self.panel.log_view.hasFocus())
        finally:
            clipboard.setText(previous)

    def test_paused_append_preserves_first_visible_line_when_tail_shifts(self):
        first_lines = tuple(f"line-{index:03d}" for index in range(120))
        second_lines = first_lines[5:] + tuple(f"new-{index:03d}" for index in range(5))
        self.panel.resize(500, 180)
        self.panel.show()
        self.panel.update_snapshot(ready_snapshot(*first_lines, size=2000))
        QApplication.processEvents()
        bar = self.panel.log_view.verticalScrollBar()
        bar.setValue(40)
        QApplication.processEvents()
        before = self.panel.log_view.firstVisibleBlock().text()

        self.panel.update_snapshot(ready_snapshot(*second_lines, size=2100))
        QApplication.processEvents()

        self.assertEqual(self.panel.log_view.firstVisibleBlock().text(), before)
        self.assertEqual(self.panel.state_label.text(), "Live paused while scrolled")

    def test_focused_caret_without_selection_survives_append(self):
        self.panel.show()
        self.panel.update_snapshot(ready_snapshot("zero", "target", "tail", size=20))
        text = self.panel.log_view.toPlainText()
        position = text.index("target") + 3
        cursor = self.panel.log_view.textCursor()
        cursor.setPosition(position)
        self.panel.log_view.setTextCursor(cursor)
        self.panel.log_view.setFocus()

        self.panel.update_snapshot(
            ready_snapshot("zero", "target", "tail", "new", size=24)
        )
        QApplication.processEvents()

        current = self.panel.log_view.textCursor()
        self.assertFalse(current.hasSelection())
        self.assertEqual(current.position(), position)
        self.assertTrue(self.panel.log_view.hasFocus())

    def test_repeated_line_caret_survives_bounded_tail_prefix_eviction(self):
        old_lines = ("same", "X", "same", "Y", "same", "Z")
        new_lines = ("X", "same", "Y", "same", "Z", "N")
        self.panel.show()
        self.panel.update_snapshot(ready_snapshot(*old_lines, size=100))
        old_text = self.panel.log_view.toPlainText()
        repeated_start = old_text.index("same", old_text.index("same") + 1)
        cursor = self.panel.log_view.textCursor()
        cursor.setPosition(repeated_start + 2)
        self.panel.log_view.setTextCursor(cursor)
        self.panel.log_view.setFocus()

        self.panel.update_snapshot(ready_snapshot(*new_lines, size=110))
        QApplication.processEvents()

        current = self.panel.log_view.textCursor()
        expected = self.panel.log_view.toPlainText().index("same") + 2
        self.assertFalse(current.hasSelection())
        self.assertEqual((current.anchor(), current.position()), (expected, expected))
        self.assertTrue(self.panel.log_view.hasFocus())

    def test_structural_transition_may_reset_selection(self):
        self.panel.update_snapshot(ready_snapshot("alpha", "beta", size=12))
        cursor = self.panel.log_view.textCursor()
        cursor.setPosition(0)
        cursor.setPosition(5, QTextCursor.MoveMode.KeepAnchor)
        self.panel.log_view.setTextCursor(cursor)

        rotated = ready_snapshot("replacement", size=11, identity=(2, 2))
        self.panel.update_snapshot(rotated)

        self.assertEqual(self.panel.log_view.toPlainText(), "replacement")
        self.assertFalse(self.panel.log_view.textCursor().hasSelection())
        self.assertEqual(
            self.panel.log_view.verticalScrollBar().value(),
            self.panel.log_view.verticalScrollBar().maximum(),
        )

    def test_filter_and_spin_focus_survive_append_refresh(self):
        self.panel.show()
        self.panel.update_snapshot(ready_snapshot("alpha", size=6))
        for control in (self.panel.filter_edit, self.panel.line_count):
            with self.subTest(control=control.objectName() or type(control).__name__):
                control.setFocus()
                QApplication.processEvents()
                self.panel.update_snapshot(ready_snapshot("alpha", "beta", size=11))
                QApplication.processEvents()
                self.assertTrue(control.hasFocus())






if __name__ == "__main__":
    unittest.main()
