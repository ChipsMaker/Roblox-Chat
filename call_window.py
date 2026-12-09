import time

from PyQt5.QtCore import Qt, QTimer, pyqtSignal, QPropertyAnimation, QEasingCurve
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFrame,
    QScrollArea, QSizeGrip,
)


class CallWindow(QWidget):
    close_signal = pyqtSignal()

    GOLD = "#E2D189"
    MUTED = "#9A9A9A"
    PANEL = "rgba(20, 20, 23, 248)"

    def __init__(self, user_name, is_creator=False, parent=None):
        super().__init__(parent)
        self.chat_app = parent
        self.language = getattr(parent, "settings", {}).get("language", "ru") if parent is not None else "ru"
        self.user_name = user_name
        self.is_creator = is_creator
        self.participants = []
        self.oldPos = None
        self._closing_from_button = False
        self._started_at = None
        self._connected = False

        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setMinimumSize(320, 250)
        self.resize(360, 300)
        self._init_ui()

        self.clock_timer = QTimer(self)
        self.clock_timer.setInterval(1000)
        self.clock_timer.timeout.connect(self._update_clock)

        self.fade_animation = QPropertyAnimation(self, b"windowOpacity", self)
        self.fade_animation.setDuration(180)
        self.fade_animation.setStartValue(0.0)
        self.fade_animation.setEndValue(1.0)
        self.fade_animation.setEasingCurve(QEasingCurve.OutCubic)

    def _t(self, text):
        from .localization import translate_text
        return translate_text(text, self.language)

    def set_language(self, language):
        self.language = "en" if str(language).lower().startswith("en") else "ru"
        self.title_label.setText(self._t("Голосовой звонок"))
        self.close_btn.setToolTip(self._t("Скрыть окно звонка"))
        self.mute_btn.setToolTip(self._t("Включить микрофон") if self.mute_btn.isChecked() else self._t("Отключить микрофон"))
        self.video_btn.setToolTip(self._t("Включить камеру"))
        self.screen_btn.setToolTip(self._t("Демонстрация экрана"))
        self.deafen_btn.setToolTip(self._t("Включить звук собеседника") if self.deafen_btn.isChecked() else self._t("Отключить звук собеседника"))
        self.status_label.setText(self._t("Соединение установлено") if self._connected else self._t("Ожидание участника…"))
        self.participants_title.setText(self._t("УЧАСТНИКИ"))
        self.end_call_btn.setToolTip(self._t("Завершить звонок"))
        self.refresh_participants()

    def _init_ui(self):
        self.main_frame = QFrame(self)
        self.main_frame.setObjectName("callPanel")
        self.main_frame.setGeometry(0, 0, self.width(), self.height())
        self.main_frame.setStyleSheet(f"""
            QFrame#callPanel {{
                background: {self.PANEL};
                border: 1px solid rgba(226, 209, 137, 175);
                border-radius: 18px;
            }}
            QLabel {{ background: transparent; border: none; }}
        """)

        root = QVBoxLayout(self.main_frame)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(7)
        self.status_dot = QLabel("●")
        self.status_dot.setStyleSheet("color: #E0A84A; font-size: 11px;")
        header.addWidget(self.status_dot)

        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        self.title_label = QLabel(self._t("Голосовой звонок"))
        self.title_label.setStyleSheet("color: #FFFFFF; font-size: 13px; font-weight: 700;")
        self.status_label = QLabel(self._t("Ожидание участника…"))
        self.status_label.setStyleSheet(f"color: {self.MUTED}; font-size: 9px;")
        title_col.addWidget(self.title_label)
        title_col.addWidget(self.status_label)
        header.addLayout(title_col)
        header.addStretch(1)

        self.clock_label = QLabel("00:00")
        self.clock_label.setStyleSheet("color: #D8D8D8; font-size: 11px; font-weight: 600;")
        header.addWidget(self.clock_label)

        close_btn = QPushButton("×")
        self.close_btn = close_btn
        close_btn.setFixedSize(25, 25)
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.setToolTip(self._t("Скрыть окно звонка"))
        close_btn.setStyleSheet("""
            QPushButton { color: #B8B8B8; background: rgba(255,255,255,12); border: 0; border-radius: 13px; font-size: 18px; }
            QPushButton:hover { color: white; background: rgba(255,255,255,28); }
        """)
        close_btn.clicked.connect(self.close)
        header.addWidget(close_btn)
        root.addLayout(header)

        separator = QFrame()
        separator.setFixedHeight(1)
        separator.setStyleSheet("background: rgba(255,255,255,18); border: none;")
        root.addWidget(separator)

        participants_header = QHBoxLayout()
        self.participants_title = QLabel(self._t("УЧАСТНИКИ"))
        self.participants_title.setStyleSheet("color: #8F8F96; font-size: 9px; font-weight: 700; letter-spacing: 1px;")
        participants_header.addWidget(self.participants_title)
        participants_header.addStretch(1)
        self.participant_count = QLabel("0")
        self.participant_count.setStyleSheet(f"color: {self.GOLD}; font-size: 10px; font-weight: 700;")
        participants_header.addWidget(self.participant_count)
        root.addLayout(participants_header)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; border: none; } QScrollBar:vertical { width: 5px; background: transparent; } QScrollBar::handle:vertical { background: rgba(226,209,137,90); border-radius: 2px; min-height: 20px; }")
        self.participants_widget = QWidget()
        self.participants_widget.setStyleSheet("background: transparent;")
        self.participants_layout = QVBoxLayout(self.participants_widget)
        self.participants_layout.setContentsMargins(0, 2, 3, 2)
        self.participants_layout.setSpacing(7)
        self.participants_layout.setAlignment(Qt.AlignTop)
        self.scroll.setWidget(self.participants_widget)
        root.addWidget(self.scroll, 1)

        controls = QHBoxLayout()
        controls.setSpacing(7)
        controls.addStretch(1)
        self.mute_btn = self._make_control("🎙", self._t("Микрофон"), checkable=True)
        self.mute_btn.clicked.connect(self.toggle_mute)
        controls.addWidget(self.mute_btn)

        self.video_btn = self._make_control("▣", self._t("Включить камеру"))
        self.video_btn.setEnabled(False)
        self.video_btn.clicked.connect(self.on_video_clicked)
        controls.addWidget(self.video_btn)

        self.screen_btn = self._make_control("▤", self._t("Демонстрация экрана"))
        self.screen_btn.setEnabled(False)
        self.screen_btn.clicked.connect(self.on_screen_clicked)
        controls.addWidget(self.screen_btn)

        self.deafen_btn = self._make_control("♫", self._t("Отключить звук собеседника"), checkable=True)
        self.deafen_btn.clicked.connect(self.toggle_deafen)
        controls.addWidget(self.deafen_btn)

        self.end_call_btn = QPushButton("☎")
        self.end_call_btn.setFixedSize(42, 42)
        self.end_call_btn.setCursor(Qt.PointingHandCursor)
        self.end_call_btn.setToolTip(self._t("Завершить звонок"))
        self.end_call_btn.setStyleSheet("""
            QPushButton { color: white; background: #D94B55; border: 0; border-radius: 21px; font-size: 18px; }
            QPushButton:hover { background: #F05B65; }
            QPushButton:pressed { background: #B93A45; }
        """)
        self.end_call_btn.clicked.connect(self.close_call)
        controls.addWidget(self.end_call_btn)
        controls.addStretch(1)
        root.addLayout(controls)

        self.size_grip = QSizeGrip(self)
        self.size_grip.setFixedSize(12, 12)
        self.size_grip.setStyleSheet("background: transparent;")

    def _make_control(self, symbol, tooltip, checkable=False):
        button = QPushButton(symbol)
        button.setFixedSize(38, 38)
        button.setCheckable(checkable)
        button.setCursor(Qt.PointingHandCursor)
        button.setToolTip(tooltip)
        button.setStyleSheet("""
            QPushButton { color: #E6E6E6; background: rgba(255,255,255,17); border: 1px solid rgba(255,255,255,18); border-radius: 19px; font-size: 17px; }
            QPushButton:hover { background: rgba(226,209,137,35); border: 1px solid rgba(226,209,137,100); }
            QPushButton:checked { color: #FF777D; background: rgba(217,75,85,30); border: 1px solid rgba(217,75,85,130); }
        """)
        return button

    def set_connected(self, connected=True):
        self._connected = bool(connected)
        self.video_btn.setEnabled(bool(connected))
        self.screen_btn.setEnabled(bool(connected))
        if connected:
            self.status_dot.setStyleSheet("color: #57C785; font-size: 11px;")
            self.status_label.setText(self._t("Соединение установлено"))
            if self._started_at is None:
                self._started_at = time.monotonic()
                self.clock_timer.start()
        else:
            self.status_dot.setStyleSheet("color: #E0A84A; font-size: 11px;")
            self.status_label.setText(self._t("Ожидание участника…"))
            self.clock_timer.stop()

    def _update_clock(self):
        if self._started_at is None:
            return
        elapsed = max(0, int(time.monotonic() - self._started_at))
        minutes, seconds = divmod(elapsed, 60)
        hours, minutes = divmod(minutes, 60)
        self.clock_label.setText(f"{hours:02d}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}")

    def on_video_clicked(self):
        if self.chat_app and hasattr(self.chat_app, "start_video"):
            self.chat_app.start_video()

    def on_screen_clicked(self):
        if self.chat_app and hasattr(self.chat_app, "start_screen_share"):
            self.chat_app.start_screen_share()

    def toggle_mute(self):
        muted = self.mute_btn.isChecked()
        self.mute_btn.setText("×" if muted else "🎙")
        self.mute_btn.setToolTip(self._t("Включить микрофон" if muted else "Отключить микрофон"))
        if self.chat_app and getattr(self.chat_app, "call_manager", None):
            self.chat_app.call_manager.set_mute(muted)

    def toggle_deafen(self):
        deafened = self.deafen_btn.isChecked()
        self.deafen_btn.setText("×" if deafened else "♫")
        self.deafen_btn.setToolTip(self._t("Включить звук собеседника" if deafened else "Отключить звук собеседника"))
        if self.chat_app and getattr(self.chat_app, "call_manager", None):
            self.chat_app.call_manager.set_deafened(deafened)

    def add_participant(self, name, uuid):
        frame = QFrame()
        frame.setStyleSheet("QFrame { background: rgba(255,255,255,10); border: 1px solid rgba(255,255,255,12); border-radius: 10px; }")
        row = QHBoxLayout(frame)
        row.setContentsMargins(8, 5, 7, 5)
        row.setSpacing(7)

        avatar = QLabel("●")
        avatar.setAlignment(Qt.AlignCenter)
        avatar.setFixedSize(26, 26)
        avatar.setStyleSheet(f"color: {self.GOLD}; background: rgba(226,209,137,20); border: 1px solid rgba(226,209,137,55); border-radius: 13px; font-size: 12px;")
        row.addWidget(avatar)

        name_label = QLabel(name)
        name_label.setStyleSheet("color: #F1F1F1; font-size: 11px; font-weight: 600;")
        row.addWidget(name_label)
        if uuid == getattr(self.chat_app, "user_uuid", None):
            you_label = QLabel(self._t("ВЫ"))
            you_label.setStyleSheet("color: #A9A9A9; font-size: 8px; font-weight: 700; padding: 3px 5px; background: rgba(255,255,255,10); border-radius: 4px;")
            row.addWidget(you_label)

        row.addStretch(1)
        if self.is_creator and self.chat_app and uuid != getattr(self.chat_app, "user_uuid", None):
            for symbol, action, tip in (("−", True, self._t("Отключить микрофон участника")), ("+", False, self._t("Разрешить микрофон участнику"))):
                control = QPushButton(symbol)
                control.setFixedSize(22, 22)
                control.setToolTip(tip)
                control.setCursor(Qt.PointingHandCursor)
                control.setStyleSheet("QPushButton { color: #D8D8D8; background: rgba(255,255,255,12); border: 0; border-radius: 11px; font-weight: 700; } QPushButton:hover { color: #E2D189; background: rgba(226,209,137,30); }")
                control.clicked.connect(lambda checked=False, u=uuid, mute=action: self.chat_app.mute_participant(u, mute))
                row.addWidget(control)
        self.participants_layout.addWidget(frame)

    def refresh_participants(self):
        while self.participants_layout.count():
            item = self.participants_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()
        unique = {}
        for participant in self.participants:
            if participant.get("uuid"):
                unique[participant["uuid"]] = participant
        self.participants = list(unique.values())
        for participant in self.participants:
            self.add_participant(participant.get("name", self._t("Участник")), participant["uuid"])
        self.participant_count.setText(str(len(self.participants)))

    def close_call(self):
        self.close_signal.emit()
        self.close()

    def showEvent(self, event):
        super().showEvent(event)
        self.fade_animation.stop()
        self.setWindowOpacity(0.0)
        self.fade_animation.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.main_frame.setGeometry(0, 0, self.width(), self.height())
        self.size_grip.move(self.width() - self.size_grip.width() - 6, self.height() - self.size_grip.height() - 6)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.oldPos = event.globalPos()
            event.accept()

    def mouseMoveEvent(self, event):
        if self.oldPos is not None and event.buttons() & Qt.LeftButton:
            delta = event.globalPos() - self.oldPos
            self.move(self.x() + delta.x(), self.y() + delta.y())
            self.oldPos = event.globalPos()
            event.accept()

    def mouseReleaseEvent(self, event):
        self.oldPos = None
        super().mouseReleaseEvent(event)

