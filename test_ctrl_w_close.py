# -*- coding: utf-8 -*-
"""Ctrl+W 창 닫기 단위 테스트 (1.4.9)."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QTextEdit, QVBoxLayout, QWidget

import smartwork_pyside6 as sw

_app = None


def _ensure_app():
    global _app
    if _app is None:
        _app = QApplication.instance() or QApplication([])
    return _app


class FakeNotification(QWidget):
    """PersistentNotification 처럼 × 버튼(dismiss)이 있는 상주 알림창."""

    def __init__(self):
        super().__init__(None)
        self.dismissed_by_user = False
        self.dismissed = 0
        self.closed = 0

    def dismiss(self):
        self.dismissed += 1
        self.dismissed_by_user = True
        self.close()

    def closeEvent(self, event):
        self.closed += 1
        super().closeEvent(event)


class FakeMain(QWidget):
    """메인 창처럼 closeEvent 에서 트레이로 숨는 창."""

    def __init__(self):
        super().__init__(None)
        self.hidden_count = 0
        self.closed_count = 0

    def closeEvent(self, event):
        self.closed_count += 1
        event.ignore()
        self.hide()
        self.hidden_count += 1


def _key(key, mods, native=0, text=""):
    return QKeyEvent(QEvent.Type.KeyPress, key, mods, 0, native, 0, text, False, 1)


class CtrlWKeyDetectTests(unittest.TestCase):
    def test_ctrl_w_detected(self):
        self.assertTrue(sw.CtrlWCloseFilter.is_ctrl_w_event(
            _key(Qt.Key.Key_W, Qt.KeyboardModifier.ControlModifier)))

    def test_hangul_ime_native_key_detected(self):
        # 한글 IME 상태를 흉내: 키 값 대신 물리 키(VK 0x57 = W)로 판별
        ev = _key(Qt.Key.Key_unknown, Qt.KeyboardModifier.ControlModifier, native=0x57, text="ㅈ")
        self.assertTrue(sw.CtrlWCloseFilter.is_ctrl_w_event(ev))

    def test_plain_w_not_detected(self):
        self.assertFalse(sw.CtrlWCloseFilter.is_ctrl_w_event(
            _key(Qt.Key.Key_W, Qt.KeyboardModifier.NoModifier)))

    def test_ctrl_other_key_not_detected(self):
        self.assertFalse(sw.CtrlWCloseFilter.is_ctrl_w_event(
            _key(Qt.Key.Key_Q, Qt.KeyboardModifier.ControlModifier)))

    def test_ctrl_alt_w_not_detected(self):
        mods = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier
        self.assertFalse(sw.CtrlWCloseFilter.is_ctrl_w_event(_key(Qt.Key.Key_W, mods)))

    def test_install_is_idempotent(self):
        app = _ensure_app()
        first = sw.install_ctrl_w_close(app)
        second = sw.install_ctrl_w_close(app)
        self.assertIsNotNone(first)
        self.assertIs(first, second)


class CtrlWCloseBehaviourTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_app()
        sw.install_ctrl_w_close(cls.app)

    def _pump(self):
        for _ in range(3):
            self.app.processEvents()

    def test_dialog_lineedit_ctrl_w_closes_without_editing_text(self):
        dlg = QDialog()
        lay = QVBoxLayout(dlg)
        edit = QLineEdit("가나다라")
        lay.addWidget(edit)
        dlg.show()
        edit.setFocus()
        self._pump()
        QTest.keyClick(edit, Qt.Key.Key_W, Qt.KeyboardModifier.ControlModifier)
        self._pump()
        self.assertFalse(dlg.isVisible())
        self.assertEqual(edit.text(), "가나다라")
        self.assertEqual(dlg.result(), QDialog.DialogCode.Rejected)

    def test_dialog_textedit_ctrl_w_closes_without_editing_text(self):
        dlg = QDialog()
        lay = QVBoxLayout(dlg)
        edit = QTextEdit("hello world")
        lay.addWidget(edit)
        dlg.show()
        edit.setFocus()
        self._pump()
        QTest.keyClick(edit, Qt.Key.Key_W, Qt.KeyboardModifier.ControlModifier)
        self._pump()
        self.assertFalse(dlg.isVisible())
        self.assertEqual(edit.toPlainText(), "hello world")

    def test_hangul_ime_native_key_closes_dialog(self):
        dlg = QDialog()
        dlg.show()
        self._pump()
        ev = _key(Qt.Key.Key_unknown, Qt.KeyboardModifier.ControlModifier, native=0x57, text="ㅈ")
        QApplication.sendEvent(dlg, ev)
        self._pump()
        self.assertFalse(dlg.isVisible())

    def test_plain_w_in_lineedit_does_not_close(self):
        dlg = QDialog()
        lay = QVBoxLayout(dlg)
        edit = QLineEdit("abc")
        lay.addWidget(edit)
        dlg.show()
        edit.setFocus()
        self._pump()
        QTest.keyClick(edit, Qt.Key.Key_W, Qt.KeyboardModifier.NoModifier)
        self._pump()
        self.assertTrue(dlg.isVisible())
        dlg.close()

    def test_main_window_close_event_runs(self):
        win = FakeMain()
        win.show()
        self._pump()
        QTest.keyClick(win, Qt.Key.Key_W, Qt.KeyboardModifier.ControlModifier)
        self._pump()
        self.assertFalse(win.isVisible())
        self.assertEqual(win.hidden_count, 1)
        self.assertEqual(win.closed_count, 1)

    def test_notification_dismiss_called(self):
        note = FakeNotification()
        note.show()
        self._pump()
        QTest.keyClick(note, Qt.Key.Key_W, Qt.KeyboardModifier.ControlModifier)
        self._pump()
        self.assertFalse(note.isVisible())
        self.assertEqual(note.dismissed, 1)
        self.assertTrue(note.dismissed_by_user)


if __name__ == "__main__":
    unittest.main()
