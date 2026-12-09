import ctypes
from PyQt5.QtWidgets import *
from PyQt5.QtCore import *
from PyQt5.QtGui import *


class ChatAppUIInteractionMixin:
    def _animate_button_feedback(self, button, opacity):
        try:
            ancestor = button.parentWidget()
            while ancestor is not None:
                if ancestor.graphicsEffect() is not None:
                    return
                ancestor = ancestor.parentWidget()
            effect = button.graphicsEffect()
            if effect is None:
                effect = QGraphicsOpacityEffect(button)
                button.setGraphicsEffect(effect)
            elif not isinstance(effect, QGraphicsOpacityEffect):
                return
            previous = getattr(button, "_rbx_feedback_animation", None)
            if previous is not None:
                previous.stop()
                previous.deleteLater()
            animation = QPropertyAnimation(effect, b"opacity", button)
            animation.setDuration(95 if opacity < 0.9 else 125)
            animation.setStartValue(effect.opacity())
            animation.setEndValue(float(opacity))
            animation.setEasingCurve(QEasingCurve.OutCubic)
            button._rbx_feedback_animation = animation
            animation.start()
        except RuntimeError:
            pass

    def eventFilter(self, watched, event):
        if getattr(self, "_startup_update_gate_active", False) and isinstance(watched, QWidget):
            try:
                if watched.window() is self:
                    blocked_types = {
                        QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick,
                        QEvent.MouseMove, QEvent.KeyPress, QEvent.KeyRelease, QEvent.Wheel,
                        QEvent.ContextMenu, QEvent.Shortcut, QEvent.ShortcutOverride,
                        QEvent.TouchBegin, QEvent.TouchUpdate, QEvent.TouchEnd,
                    }
                    if event.type() in blocked_types:
                        return True
            except RuntimeError:
                pass
        if isinstance(watched, QPushButton) and event.type() == QEvent.Show:
            localizer = getattr(self, "_localize_standard_dialog_button", None)
            if callable(localizer):
                localizer(watched)

        if isinstance(watched, QPushButton):
            if event.type() == QEvent.Enter:
                self._animate_button_feedback(watched, 0.96)
            elif event.type() == QEvent.Leave:
                self._animate_button_feedback(watched, 1.0)
            elif event.type() == QEvent.MouseButtonPress:
                self._animate_button_feedback(watched, 0.78)
            elif event.type() == QEvent.MouseButtonRelease:
                self._animate_button_feedback(watched, 0.96)

        if isinstance(watched, QMenu) and event.type() == QEvent.Show:
            try:
                if not watched.property("rbx_menu_fade_started"):
                    watched.setProperty("rbx_menu_fade_started", True)
                    watched.setWindowOpacity(0.0)
                    def _begin_menu_fade(menu=watched):
                        try:
                            if not menu.isVisible():
                                return
                            animation = QPropertyAnimation(menu, b"windowOpacity", menu)
                            animation.setDuration(135)
                            animation.setStartValue(0.0)
                            animation.setEndValue(1.0)
                            animation.setEasingCurve(QEasingCurve.OutCubic)
                            menu._rbx_menu_fade = animation
                            animation.start()
                        except RuntimeError:
                            pass
                    QTimer.singleShot(0, _begin_menu_fade)
            except RuntimeError:
                pass

        if watched is getattr(self, "input_field", None):
            if event.type() == QEvent.FocusIn:
                self.input_container.setStyleSheet("QFrame { background-color: rgba(0, 0, 0, 205); border: 1px solid rgba(226,209,137,145); border-radius: 9px; }")
            elif event.type() == QEvent.FocusOut:
                self.input_container.setStyleSheet("QFrame { background-color: rgba(0, 0, 0, 190); border: 1px solid rgba(226,209,137,0); border-radius: 9px; }")

        emoji_menu = getattr(self, "_emoji_menu", None)
        if emoji_menu is not None:
            try:
                menu_visible = emoji_menu.isVisible()
            except RuntimeError:
                self._emoji_menu_hidden(emoji_menu)
                menu_visible = False

            if menu_visible and event.type() == QEvent.MouseButtonPress:
                try:
                    point = event.globalPos()
                    inside_popup = emoji_menu.geometry().contains(point)
                    if not inside_popup:
                        self._close_emoji_menu_animated()
                        return True
                except (AttributeError, RuntimeError):
                    self._emoji_menu_hidden(emoji_menu)
            elif menu_visible and event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape:
                self._close_emoji_menu_animated()
                return True

        if isinstance(watched, QDialog) and event.type() == QEvent.Polish:
            try:
                if not watched.property("rbx_dialog_window_flags_prepared"):
                    watched.setProperty("rbx_dialog_window_flags_prepared", True)
                    flags = watched.windowFlags()
                    desired_flags = (flags | Qt.WindowStaysOnTopHint) & ~Qt.WindowContextHelpButtonHint
                    if desired_flags != flags:
                        watched.setWindowFlags(desired_flags)
            except RuntimeError:
                pass

        if isinstance(watched, QDialog) and event.type() == QEvent.Show:
            try:
                if not watched.property("rbx_dialog_raise_scheduled"):
                    watched.setProperty("rbx_dialog_raise_scheduled", True)
                    def _raise_dialog(dialog=watched):
                        try:
                            if dialog.isVisible():
                                dialog.raise_()
                                dialog.activateWindow()
                        except RuntimeError:
                            pass
                    QTimer.singleShot(0, _raise_dialog)

                if not watched.property("rbx_fade_started"):
                    watched.setProperty("rbx_fade_started", True)
                    watched.setWindowOpacity(0.0)
                    def _begin_fade(dialog=watched):
                        try:
                            if not dialog.isVisible():
                                return
                            animation = QPropertyAnimation(dialog, b"windowOpacity", dialog)
                            animation.setDuration(180)
                            animation.setStartValue(0.0)
                            animation.setEndValue(1.0)
                            animation.setEasingCurve(QEasingCurve.OutCubic)
                            dialog._rbx_dialog_fade = animation
                            animation.start()
                        except RuntimeError:
                            pass
                    QTimer.singleShot(0, _begin_fade)
            except RuntimeError:
                pass
        return False

    def resizeEvent(self, event):
        QWidget.resizeEvent(self, event)
        if hasattr(self, 'drag_overlay'):
            self.drag_overlay.setGeometry(self.main_frame.rect())
        overlay = getattr(self, "_update_check_overlay", None)
        if overlay is not None and overlay.isVisible():
            overlay.setGeometry(self.rect())
            overlay.raise_()

    def force_activate(self):
        self.show()
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized | Qt.WindowActive)
        try:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32

            self.previous_hwnd = user32.GetForegroundWindow()
            if self.previous_hwnd == int(self.winId()):
                self.previous_hwnd = None

            foreground_thread_id = user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), 0)
            current_thread_id = kernel32.GetCurrentThreadId()
            if foreground_thread_id != current_thread_id:
                user32.AttachThreadInput(current_thread_id, foreground_thread_id, True)
                hwnd = int(self.winId())
                user32.SetForegroundWindow(hwnd)
                user32.BringWindowToTop(hwnd)
                user32.AttachThreadInput(current_thread_id, foreground_thread_id, False)
        except Exception as e:
            print(f"Ошибка привязки ввода: {e}")
        QTimer.singleShot(100, self.input_field.setFocus)

    def restore_focus(self):
        if hasattr(self, 'previous_hwnd') and self.previous_hwnd:
            try:
                user32 = ctypes.windll.user32
                if user32.IsWindow(self.previous_hwnd) and self.previous_hwnd != int(self.winId()):
                    user32.SetForegroundWindow(self.previous_hwnd)
            except:
                pass
            finally:
                self.previous_hwnd = None

    def mousePressEvent(self, event):
        child = self.childAt(event.pos())
        if child is self.chat_widget or (child is not None and self.chat_widget.isAncestorOf(child)):
            return
        self.oldPos = event.globalPos()

    def mouseMoveEvent(self, event):
        if self.oldPos is not None:
            delta = QPoint(event.globalPos() - self.oldPos)
            self.move(self.x() + delta.x(), self.y() + delta.y())
            self.oldPos = event.globalPos()
