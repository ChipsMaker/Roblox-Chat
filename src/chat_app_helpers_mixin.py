import time
import threading
import requests
import html
from PyQt5.QtWidgets import (
    QLabel, QGraphicsOpacityEffect, QTextEdit, QSizePolicy, QFrame,
)
from PyQt5.QtGui import QTextOption
from PyQt5.QtCore import QTimer, Qt, QMetaObject, Q_ARG, pyqtSlot, QPropertyAnimation, QEasingCurve
from .config import MESSAGE_MAX_CHARACTERS
from .safe_errors import safe_error_text


class WrappedChatMessage(QTextEdit):

    def __init__(self, html_text, parent=None):
        super().__init__(parent)
        self._height_update_pending = False
        self.setReadOnly(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setLineWrapMode(QTextEdit.WidgetWidth)
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.setCursor(Qt.IBeamCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMinimumHeight(0)
        self.setContentsMargins(0, 0, 0, 0)
        self.document().setDocumentMargin(0)
        self.setStyleSheet(
            "QTextEdit { color: white; background: transparent; border: none; "
            "font-size: 13px; padding: 0px; }"
        )
        self.document().documentLayout().documentSizeChanged.connect(
            self._schedule_height_update
        )
        self.setHtml(html_text)
        QTimer.singleShot(0, self._update_height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._schedule_height_update()

    def _schedule_height_update(self, *_args):
        if self._height_update_pending:
            return
        self._height_update_pending = True
        QTimer.singleShot(0, self._update_height)

    def _update_height(self):
        self._height_update_pending = False
        try:
            document_height = self.document().documentLayout().documentSize().height()
            target_height = max(
                self.fontMetrics().lineSpacing(),
                int(document_height + 0.999) + self.frameWidth() * 2,
            )
            if abs(self.height() - target_height) > 1:
                self.setFixedHeight(target_height)
        except RuntimeError:
            pass


class ChatAppHelpersMixin:
    def _animate_widget_in(self, widget, duration=190):
        try:
            if widget is None:
                return None
            previous = getattr(widget, "_rbx_fade_animation", None)
            if previous is not None:
                previous.stop()
                previous.deleteLater()

            if widget.isWindow():
                animation = QPropertyAnimation(widget, b"windowOpacity", widget)
                widget.setWindowOpacity(0.0)
            else:
                ancestor = widget.parentWidget()
                while ancestor is not None:
                    if ancestor.graphicsEffect() is not None:
                        return None
                    ancestor = ancestor.parentWidget()

                effect = widget.graphicsEffect()
                if effect is not None and not isinstance(effect, QGraphicsOpacityEffect):
                    return None
                if effect is None:
                    effect = QGraphicsOpacityEffect(widget)
                    widget.setGraphicsEffect(effect)
                animation = QPropertyAnimation(effect, b"opacity", widget)
                effect.setOpacity(0.0)

            animation.setDuration(max(80, int(duration)))
            animation.setStartValue(0.0)
            animation.setEndValue(1.0)
            animation.setEasingCurve(QEasingCurve.OutCubic)
            widget._rbx_fade_animation = animation
            animation.start()
            return animation
        except RuntimeError:
            return None
        except Exception as exc:
            print(f"Не удалось запустить анимацию виджета: {safe_error_text(exc)}")
            return None

    def _animate_widget_out(self, widget, duration=150, hide=True):
        try:
            if widget is None:
                return None
            if widget.isWindow():
                target = widget
                prop = b"windowOpacity"
                start = widget.windowOpacity()
            else:
                ancestor = widget.parentWidget()
                while ancestor is not None:
                    if ancestor.graphicsEffect() is not None:
                        if hide:
                            widget.hide()
                        return None
                    ancestor = ancestor.parentWidget()
                effect = widget.graphicsEffect()
                if effect is not None and not isinstance(effect, QGraphicsOpacityEffect):
                    if hide:
                        widget.hide()
                    return None
                if effect is None:
                    effect = QGraphicsOpacityEffect(widget)
                    widget.setGraphicsEffect(effect)
                target = effect
                prop = b"opacity"
                start = effect.opacity()

            previous = getattr(widget, "_rbx_fade_animation", None)
            if previous is not None:
                previous.stop()
                previous.deleteLater()
            animation = QPropertyAnimation(target, prop, widget)
            animation.setDuration(max(70, int(duration)))
            animation.setStartValue(start)
            animation.setEndValue(0.0)
            animation.setEasingCurve(QEasingCurve.InCubic)
            if hide:
                animation.finished.connect(widget.hide)
            widget._rbx_fade_animation = animation
            animation.start()
            return animation
        except RuntimeError:
            return None

    def _animate_label_text(self, label, text, duration=150):
        try:
            if label.text() == text:
                return
            effect = label.graphicsEffect()
            if effect is None:
                effect = QGraphicsOpacityEffect(label)
                label.setGraphicsEffect(effect)
            elif not isinstance(effect, QGraphicsOpacityEffect):
                label.setText(text)
                return

            previous = getattr(label, "_rbx_text_animation", None)
            if previous is not None:
                previous.stop()
                previous.deleteLater()

            animation = QPropertyAnimation(effect, b"opacity", label)
            animation.setDuration(max(80, int(duration)))
            animation.setStartValue(effect.opacity())
            animation.setKeyValueAt(0.48, 0.18)
            animation.setEndValue(1.0)
            animation.setEasingCurve(QEasingCurve.InOutCubic)
            animation.valueChanged.connect(
                lambda value, target=label, new_text=text:
                    target.setText(new_text) if value <= 0.2 and target.text() != new_text else None
            )
            label._rbx_text_animation = animation
            animation.start()
        except RuntimeError:
            try:
                label.setText(text)
            except RuntimeError:
                pass

    def update_typing_label(self, users):
        users = list(users or [])
        self._typing_users = users
        language = getattr(self, "settings", {}).get("language", "ru")
        if language == "en":
            if not users:
                text = ""
            elif len(users) == 1:
                text = f"{users[0]} is typing"
            elif len(users) == 2:
                text = f"{users[0]} and {users[1]} are typing"
            else:
                text = "Several people are typing"
        else:
            if not users:
                text = ""
            elif len(users) == 1:
                text = f"{users[0]} печатает"
            elif len(users) == 2:
                text = f"{users[0]} и {users[1]} печатают"
            else:
                text = "Несколько человек печатают"
        self._typing_base_source = text
        previous_base = getattr(self, "_typing_base_text", None)
        self._typing_base_text = text
        timer = getattr(self, "_typing_animation_timer", None)
        if text:
            if timer is None:
                timer = QTimer(self)
                timer.setInterval(420)
                timer.timeout.connect(self._animate_typing_indicator)
                self._typing_animation_timer = timer
            if not timer.isActive():
                self._typing_phase = 0
                timer.start()
            if text != previous_base:
                self._typing_phase = 1
                self._animate_label_text(self.typing_lbl, text + " ·", 145)
        else:
            if timer is not None:
                timer.stop()
            self._typing_phase = 0
            self._animate_label_text(self.typing_lbl, "", 145)

    def _animate_typing_indicator(self):
        if not getattr(self, "_typing_base_text", ""):
            timer = getattr(self, "_typing_animation_timer", None)
            if timer is not None:
                timer.stop()
            return
        self._typing_phase = (getattr(self, "_typing_phase", 0) % 3) + 1
        self.typing_lbl.setText(self._typing_base_text + " " + "·" * self._typing_phase)

    def on_input_changed(self):
        try:
            input_text = self.input_field.toPlainText()
            counter = getattr(self, "input_count_label", None)
            if counter is not None:
                current_length = len(input_text)
                counter.setText(f"{current_length}/{MESSAGE_MAX_CHARACTERS}")
                counter.setVisible(current_length >= int(MESSAGE_MAX_CHARACTERS * 0.95))
            has_content = bool(input_text.strip() or getattr(self, "pending_tasks", []))
            self._animate_button_feedback(self.send_btn, 1.0 if has_content else 0.68)
        except (AttributeError, RuntimeError):
            pass
        if not getattr(self, "room_code", None) or not getattr(self, "is_in_chat", False):
            return
        now = time.monotonic()
        if now - getattr(self, "_last_typing_sent", 0.0) >= 1.8:
            self._last_typing_sent = now
            threading.Thread(
                target=self.session.post,
                args=(f"{self.active_server}/typing",),
                kwargs={"params": {"room_code": self.room_code,
                                   "user_uuid": self.user_uuid,
                                   "username": self.settings.get("name", "User")},
                        "timeout": 3},
                daemon=True,
            ).start()

    @pyqtSlot(str, str)
    def add_system_message(self, text, color="#888"):
        if threading.current_thread() is not threading.main_thread():
            QMetaObject.invokeMethod(self, "add_system_message", Qt.QueuedConnection, Q_ARG(str, text), Q_ARG(str, color))
            return None

        source_text = text
        text = self._t(text)
        lbl = QLabel(text)
        lbl._rbx_i18n_source = source_text
        lbl.setStyleSheet(f"color: {color}; font-style: italic; font-size: 12px;")
        lbl.setWordWrap(True)
        lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lbl.setCursor(Qt.IBeamCursor)
        self.chat_layout.addWidget(lbl)
        if not getattr(self, "_history_loading", False):
            self._animate_widget_in(lbl, 170)
            self.scroll_chat_to_bottom()
        return lbl

    @pyqtSlot(str, str, str)
    def add_chat_message(self, user_name, text, sender_uuid):
        if threading.current_thread() is not threading.main_thread():
            QMetaObject.invokeMethod(self, "add_chat_message", Qt.QueuedConnection, Q_ARG(str, user_name), Q_ARG(str, text), Q_ARG(str, sender_uuid))
            return

        safe_user = html.escape(str(user_name))
        safe_text = (
            html.escape(str(text))
            .replace("\r\n", "\n")
            .replace("\r", "\n")
            .replace("\n", "<br>")
        )
        lbl = WrappedChatMessage(
            f"<b style='color:#E2D189'>{safe_user}:</b> {safe_text}"
        )
        self.chat_layout.addWidget(lbl)
        if not getattr(self, "_history_loading", False):
            self._animate_widget_in(lbl, 175)
            self.scroll_chat_to_bottom()
