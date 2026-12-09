import threading
from PyQt5.QtWidgets import (
    QFrame, QVBoxLayout, QLabel, QProgressBar, QHBoxLayout,
    QPushButton, QApplication, QStyle, QStyleOptionButton, QStylePainter, QSizePolicy,
)
from PyQt5.QtCore import Qt, QTimer, pyqtSignal, QPropertyAnimation, QEasingCurve, QPointF, QEvent
from PyQt5.QtGui import QColor, QPainter, QPen, QFontMetrics
from .localization import translate_text


class _ElidedLabel(QLabel):

    def __init__(self, text="", parent=None):
        self._full_text = ""
        super().__init__(parent)
        self.setWordWrap(False)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setText(text)

    def setText(self, text):
        self._full_text = str(text or "")
        self.setToolTip(self._full_text)
        self._refresh_elided_text()

    def fullText(self):
        return self._full_text

    def _refresh_elided_text(self):
        width = max(0, self.contentsRect().width())
        if width <= 0:
            display_text = self._full_text
        else:
            display_text = QFontMetrics(self.font()).elidedText(
                self._full_text, Qt.ElideRight, width
            )
        QLabel.setText(self, display_text)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._refresh_elided_text()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.FontChange, QEvent.StyleChange, QEvent.ApplicationFontChange):
            self._refresh_elided_text()


class _CenteredCloseButton(QPushButton):

    def paintEvent(self, event):
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = ""
        surface = QStylePainter(self)
        surface.drawControl(QStyle.CE_PushButton, option)
        surface.end()

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        if not self.isEnabled():
            color = QColor(255, 119, 125, 90)
        elif self.isDown() or self.underMouse():
            color = QColor(255, 255, 255)
        else:
            color = QColor("#FF777D")

        pen = QPen(color, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.setPen(pen)
        center = QPointF(self.width() / 2.0, self.height() / 2.0)
        half_size = 4.0
        painter.drawLine(
            QPointF(center.x() - half_size, center.y() - half_size),
            QPointF(center.x() + half_size, center.y() + half_size),
        )
        painter.drawLine(
            QPointF(center.x() + half_size, center.y() - half_size),
            QPointF(center.x() - half_size, center.y() + half_size),
        )
        painter.end()


class UploadTaskWidget(QFrame):
    progress_signal = pyqtSignal(int, object)
    error_signal = pyqtSignal(str)
    stage_signal = pyqtSignal(str)

    def __init__(self, filename, file_path, parent=None, language="ru"):
        super().__init__(parent)
        self.filename = filename
        self.file_path = file_path
        self.language = language or "ru"
        self.cancelled = False
        self.is_uploading = False
        self.cancel_callback = None
        self.completion_callback = None
        self.abort_callback = None
        self.cancel_event = threading.Event()
        self._progress_animation = None
        self._status_source = None
        self.setMaximumWidth(300)
        self.setStyleSheet("background: rgba(30,30,30,200); border-radius:8px; padding:8px;")
        self.init_ui()
        self.set_pending()

        self.progress_signal.connect(self._safe_set_progress)
        self.error_signal.connect(self._safe_set_error)
        self.stage_signal.connect(self._safe_set_stage)

    def _t(self, text):
        return translate_text(text, self.language)

    def set_language(self, language):
        self.language = "en" if str(language).lower().startswith("en") else "ru"
        source = getattr(self, "_status_source", None)
        if source is not None:
            self.status_lbl.setText(self._t(source))
        elif self.is_uploading:
            self.status_lbl.setText(self._t("Загрузка..."))
        elif self.progress_bar.value() >= 100:
            self.status_lbl.setText(self._t("Загружено"))
        else:
            self.status_lbl.setText(self._t("Нажмите Отправить"))

    def init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8,4,8,4)
        layout.setSpacing(4)

        header = QHBoxLayout()
        self.name_lbl = _ElidedLabel()
        self.name_lbl.setStyleSheet("color:#E2D189; font-weight:bold; font-size:11px;")
        self.name_lbl.setText(self.filename)
        header.addWidget(self.name_lbl, 1)

        self.cancel_btn = _CenteredCloseButton()
        self.cancel_btn.setFixedSize(24, 24)
        self.cancel_btn.setCursor(Qt.PointingHandCursor)
        self.cancel_btn.setFocusPolicy(Qt.NoFocus)
        self.cancel_btn.setAutoDefault(False)
        self.cancel_btn.setToolTip(self._t("Убрать файл из очереди"))
        self.cancel_btn.setAccessibleName(self._t("Убрать файл из очереди"))
        self.cancel_btn.setStyleSheet("""
            QPushButton {
                color: #FF777D;
                background: rgba(255, 92, 92, 10);
                border: 1px solid rgba(255, 92, 92, 48);
                border-radius: 7px;
                padding: 0px;
                margin: 0px;
            }
            QPushButton:hover {
                color: #FFFFFF;
                background: rgba(255, 92, 92, 52);
                border-color: rgba(255, 120, 125, 180);
            }
            QPushButton:pressed {
                color: #FFFFFF;
                background: rgba(210, 55, 65, 115);
                border-color: rgba(255, 140, 145, 210);
            }
            QPushButton:disabled {
                color: rgba(255, 119, 125, 90);
                background: transparent;
                border-color: transparent;
            }
        """)
        self.cancel_btn.clicked.connect(self.handle_cancel)
        header.addWidget(self.cancel_btn, 0, Qt.AlignRight | Qt.AlignVCenter)
        layout.addLayout(header)

        self.progress_layout = QHBoxLayout()
        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedHeight(8)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setStyleSheet("QProgressBar{ background:rgba(255,255,255,10); border-radius:3px; } QProgressBar::chunk{ background:#E2D189; border-radius:3px; }")
        self.progress_layout.addWidget(self.progress_bar, 1)

        self.status_lbl = QLabel()
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setMinimumWidth(0)
        self.status_lbl.setStyleSheet("color:#aaa; font-size:9px;")
        self.progress_layout.addWidget(self.status_lbl)
        layout.addLayout(self.progress_layout)

    def set_pending(self):
        self.is_uploading = False
        self.cancelled = False
        self.cancel_event.clear()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self._status_source = "Нажмите Отправить"
        self.status_lbl.setText(self._t(self._status_source))
        self.name_lbl.setStyleSheet("color:#E2D189; font-weight:bold; font-size:11px;")

    def set_uploading(self):
        self.cancelled = False
        self.cancel_event.clear()
        self.is_uploading = True
        self.progress_bar.setRange(0, 0)
        self._status_source = "Подготовка файла"
        self.status_lbl.setText(self._t(self._status_source))
        self.cancel_btn.setToolTip(self._t("Отменить отправку"))
        self.cancel_btn.setAccessibleName(self._t("Отменить отправку"))
        self.name_lbl.setStyleSheet("color:#E2D189;font-weight:bold;font-size:11px;")

    def set_stage(self, stage):
        self.stage_signal.emit(str(stage))

    def _safe_set_stage(self, stage):
        if self.cancelled:
            return
        self._status_source = str(stage)
        self.status_lbl.setText(self._t(self._status_source))
        if stage == "Отправка на сервер":
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(0)

    def set_finished(self):
        self.is_uploading = False
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100)
        self._status_source = "Загружено"
        self.status_lbl.setText(self._t(self._status_source))
        self.name_lbl.setStyleSheet("color:#4CAF50; font-weight:bold; font-size:11px;")
        self.cancel_btn.setEnabled(False)
        self.progress_bar.update()
        self.status_lbl.update()
        self.name_lbl.update()

    def finish_cancelled(self):
        self.is_uploading = False
        self._status_source = "Отменено"
        self.status_lbl.setText(self._t(self._status_source))
        self.name_lbl.setStyleSheet("color:#ff5c5c;font-weight:bold;font-size:11px;")
        self.cancel_btn.setEnabled(False)
        QTimer.singleShot(900, self.deleteLater)

    def set_error(self, msg):
        self.error_signal.emit(msg)

    def _safe_set_error(self, msg):
        self._status_source = msg
        self.status_lbl.setText(self._t(msg))
        self.name_lbl.setStyleSheet("color:#ff5c5c; font-weight:bold; font-size:11px;")

    def set_progress(self, percent, speed=None):
        self.progress_signal.emit(percent, speed)

    def _safe_set_progress(self, percent, speed=None):
        if self.cancelled:
            return
        self.progress_bar.setRange(0, 100)
        target = max(0, min(100, int(percent)))
        if self._progress_animation is not None:
            self._progress_animation.stop()
        self._progress_animation = QPropertyAnimation(self.progress_bar, b"value", self)
        self._progress_animation.setDuration(170)
        self._progress_animation.setStartValue(self.progress_bar.value())
        self._progress_animation.setEndValue(target)
        self._progress_animation.setEasingCurve(QEasingCurve.OutCubic)
        self._progress_animation.start()
        if percent >= 100:
            self._status_source = "Ожидание подтверждения сервера"
        elif speed is not None:
            self._status_source = f"Отправка: {percent}% — {self._format_speed(speed)}"
        else:
            self._status_source = f"Отправка: {percent}%"
        self.status_lbl.setText(self._t(self._status_source))

    @staticmethod
    def _format_speed(bytes_per_sec):
        for unit in ['B/s', 'KB/s', 'MB/s', 'GB/s']:
            if bytes_per_sec < 1024:
                return f"{bytes_per_sec:.1f} {unit}"
            bytes_per_sec /= 1024
        return f"{bytes_per_sec:.1f} TB/s"

    def handle_cancel(self):
        if self.is_uploading:
            if not self.cancelled:
                self.cancelled = True
                self.cancel_event.set()
                abort_callback = self.abort_callback
                if abort_callback:
                    try:
                        abort_callback()
                    except Exception:
                        pass
                self.cancel_btn.setEnabled(False)
                self._status_source = "Отмена отправки..."
                self.status_lbl.setText(self._t(self._status_source))
                self.name_lbl.setStyleSheet("color:#ff5c5c;font-weight:bold;font-size:11px;")
            return
        self.cancelled = True
        self.cancel_event.set()
        if self.cancel_callback:
            self.cancel_callback(self)
        self.deleteLater()
