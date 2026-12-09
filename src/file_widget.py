import os
from io import BytesIO

from PyQt5.QtWidgets import *
from PyQt5.QtCore import *
from PyQt5.QtGui import *
from PIL import Image

from .localization import translate_text
from .safe_errors import safe_error_text
from .file_widget_utils import RISKY_FILE_EXTENSIONS, human_readable_size, sanitize_filename
from .file_widget_security_mixin import FileWidgetSecurityMixin
from .file_widget_download_mixin import FileWidgetDownloadMixin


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

class MaliciousFileDialog(QDialog):
    def __init__(self, file_name, parent=None, language="ru"):
        super().__init__(parent)
        app_window = parent.window() if parent is not None else None
        self.language = getattr(app_window, "settings", {}).get("language", language)
        self.setWindowTitle(translate_text("⚠️ Предупреждение безопасности", self.language))
        self.setMinimumWidth(400)
        self.setStyleSheet("background-color: #1e1e1e; color: white; font-size: 12px;")
        layout = QVBoxLayout(self)

        msg = QLabel(
            f"<b style='color:#ff5c5c;'>{translate_text('ASMI обнаружил угрозу в файле:', self.language)}</b><br><br>"
            f"<span style='color:#ccc;'>{file_name}</span><br><br>"
            f"{translate_text('Открытие этого файла может нанести вред вашему компьютеру.', self.language)}<br>"
            f"{translate_text('Продолжайте только если вы абсолютно уверены в его безопасности.', self.language)}"
        )
        msg.setWordWrap(True)
        layout.addWidget(msg)

        self.btn = QPushButton(translate_text("Подождите...", self.language))
        self.btn.setEnabled(False)
        self.btn.setStyleSheet("""
            QPushButton { background: #ff5c5c; color: white; border: none; padding: 8px;
                          border-radius: 5px; font-weight: bold; font-size: 14px; }
            QPushButton:disabled { background: #666; color: #aaa; }
        """)
        layout.addWidget(self.btn)

        cancel_btn = QPushButton(translate_text("Отмена", self.language))
        cancel_btn.clicked.connect(self.reject)
        layout.addWidget(cancel_btn)

        self.seconds_left = 3
        self.timer = QTimer()
        self.timer.timeout.connect(self.update_btn_text)
        self.timer.start(1000)
        self.update_btn_text()

    def update_btn_text(self):
        if self.seconds_left > 0:
            self.btn.setText(str(self.seconds_left))
            self.seconds_left -= 1
        else:
            self.btn.setText(translate_text("Открыть файл", self.language))
            self.btn.setEnabled(True)
            self.btn.clicked.connect(self.accept)
            self.timer.stop()

class FileWidget(QFrame, FileWidgetSecurityMixin, FileWidgetDownloadMixin):
    scan_finished = pyqtSignal(bool)

    file_verified = pyqtSignal(bool, str)

    download_progress = pyqtSignal(int, int, float)

    download_complete = pyqtSignal(int)

    def __init__(self, username, file_name, file_id, text, crypto, active_server,
                 room_code=None, user_uuid=None, device_token=None, parent=None, language="ru",
                 file_size_bytes=None):
        super().__init__(parent)
        self.setMaximumWidth(320)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        self.username = username
        self.language = language or "ru"
        self.file_name = sanitize_filename(file_name)
        self.file_id = file_id
        self.text = text
        self.crypto = crypto
        self.active_server = active_server
        self.room_code = room_code
        self.user_uuid = user_uuid
        self.device_token = device_token
        self.downloader = None
        self.is_safe = None
        self.scanning = False
        self.scan_status = "not_scanned"
        self._scan_fingerprint = None
        self._open_verification_running = False
        self._file_verified_for_open = False
        self._risky_open_confirmed = False
        self._progress_value_animation = None
        self._progress_height_animation = None
        self._hover_animation = None
        self._status_source = None
        self._image_viewer = None
        self._downloaded_size_bytes = None
        self._known_size_bytes = None
        if type(file_size_bytes) is int and 0 <= file_size_bytes <= 1024 ** 3:
            self._known_size_bytes = file_size_bytes

        self.setStyleSheet("""
            FileWidget {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                            stop:0 #2c2c2c, stop:1 #1e1e1e);
                border: 1px solid #E2D189;
                border-radius: 10px;
                padding: 8px;
            }
            QToolTip {
                background-color: #333;
                color: #E2D189;
                border: 1px solid #E2D189;
                padding: 4px;
                border-radius: 4px;
            }
        """)
        self.scan_finished.connect(self.on_scan_finished)
        self.file_verified.connect(self._on_file_verified)
        self.init_ui()

    def _t(self, text):
        return translate_text(text, self.language)

    def set_language(self, language):
        self.language = "en" if str(language).lower().startswith("en") else "ru"
        if self.is_safe is True and self._scan_fingerprint:
            self.open_btn.setToolTip(self._t("Открыть файл"))
        elif os.path.isfile(os.path.join(self.get_download_dir(), self.file_name)):
            self.open_btn.setToolTip(self._t("Открытие заблокировано: безопасность файла не подтверждена"))
        else:
            self.open_btn.setToolTip(self._t("Скачать файл"))
        self.folder_btn.setToolTip(self._t("Показать файл в папке"))
        self._update_size_label()
        if self._status_source is not None:
            self._set_status(self._status_source)
        else:
            self.update_ui_state()

    def _set_status(self, source_text):
        self._status_source = str(source_text)
        translated = self._t(self._status_source)
        self.status_lbl.setText(translated)
        self.status_lbl.setToolTip(translated)

    def _update_size_label(self, size_bytes=None):
        if size_bytes is None:
            local_path = os.path.join(self.get_download_dir(), self.file_name)
            try:
                if os.path.isfile(local_path):
                    size_bytes = os.path.getsize(local_path)
                    self._downloaded_size_bytes = size_bytes
                elif self._downloaded_size_bytes is not None:
                    size_bytes = self._downloaded_size_bytes
                else:
                    size_bytes = self._known_size_bytes
            except OSError:
                size_bytes = self._downloaded_size_bytes
                if size_bytes is None:
                    size_bytes = self._known_size_bytes
        else:
            try:
                size_bytes = max(0, int(size_bytes))
                self._downloaded_size_bytes = size_bytes
            except (TypeError, ValueError, OverflowError):
                size_bytes = self._known_size_bytes

        if size_bytes is None:
            text = "Размер: неизвестен"
        else:
            text = f"Размер: {human_readable_size(size_bytes)}"
        translated = self._t(text)
        self.size_lbl.setText(translated)
        self.size_lbl.setToolTip(translated)

    def enterEvent(self, event):
        try:
            self.setStyleSheet(self.styleSheet().replace("border: 1px solid #E2D189;", "border: 1px solid #F5E6A8;"))
        except RuntimeError:
            pass
        super().enterEvent(event)

    def leaveEvent(self, event):
        try:
            self.setStyleSheet(self.styleSheet().replace("border: 1px solid #F5E6A8;", "border: 1px solid #E2D189;"))
        except RuntimeError:
            pass
        super().leaveEvent(event)

    def init_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(10, 10, 10, 10)
        main_layout.setSpacing(8)

        top_layout = QHBoxLayout()
        top_layout.setSpacing(10)

        self.icon_lbl = QLabel()
        self.icon_lbl.setFixedSize(48, 48)
        self.icon_lbl.setAlignment(Qt.AlignCenter)
        self._set_default_icon()
        self.icon_lbl.mousePressEvent = lambda event: self.on_open_clicked()
        self.icon_lbl.setCursor(Qt.PointingHandCursor)
        top_layout.addWidget(self.icon_lbl)

        info_layout = QVBoxLayout()
        info_layout.setSpacing(3)

        self.file_name_lbl = _ElidedLabel()
        self.file_name_lbl.setStyleSheet("color: white; font-weight: bold; font-size: 13px; background: transparent; border: none;")
        self.file_name_lbl.setText(self.file_name)
        info_layout.addWidget(self.file_name_lbl)

        self.status_lbl = QLabel()
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setMinimumWidth(0)
        self.status_lbl.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.status_lbl.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.status_lbl.setStyleSheet("color: #aaa; font-size: 11px; background: transparent; border: none;")
        info_layout.addWidget(self.status_lbl)

        self.size_lbl = QLabel()
        self.size_lbl.setWordWrap(False)
        self.size_lbl.setMinimumWidth(0)
        self.size_lbl.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.size_lbl.setStyleSheet("color: #aaa; font-size: 10px; background: transparent; border: none;")
        info_layout.addWidget(self.size_lbl)

        sender_lbl = QLabel(f"📤 {self.username}")
        sender_lbl.setStyleSheet("color: #E2D189; font-size: 11px; background: transparent; border: none;")
        info_layout.addWidget(sender_lbl)

        if self.text:
            text_lbl = QLabel(self.text)
            text_lbl.setWordWrap(True)
            text_lbl.setStyleSheet("color: #ccc; font-size: 11px; background: transparent; border: none; padding-top: 2px;")
            info_layout.addWidget(text_lbl)

        top_layout.addLayout(info_layout, 1)

        btn_layout = QVBoxLayout()
        btn_layout.setSpacing(4)

        self.open_btn = QPushButton()
        self.open_btn.setCursor(Qt.PointingHandCursor)
        self.open_btn.setFixedSize(40, 40)
        self.open_btn.setToolTip(self._t("Открыть файл"))
        self.open_btn.setStyleSheet("""
            QPushButton {
                background: #E2D189;
                color: black;
                border-radius: 8px;
                font-size: 22px;
                border: none;
            }
            QPushButton:hover {
                background: #f5e6a8;
            }
            QPushButton:disabled {
                background: #666;
                color: #aaa;
            }
        """)
        self.open_btn.clicked.connect(self.on_open_clicked)
        btn_layout.addWidget(self.open_btn)

        self.folder_btn = QPushButton("📂")
        self.folder_btn.setCursor(Qt.PointingHandCursor)
        self.folder_btn.setFixedSize(40, 40)
        self.folder_btn.setToolTip(self._t("Показать файл в папке"))
        self.folder_btn.setStyleSheet("""
            QPushButton {
                background: #555;
                color: white;
                border-radius: 8px;
                font-size: 22px;
                border: none;
            }
            QPushButton:hover {
                background: #777;
            }
            QPushButton:disabled {
                background: #444;
                color: #888;
            }
        """)
        self.folder_btn.clicked.connect(self.on_folder_clicked)
        btn_layout.addWidget(self.folder_btn)

        top_layout.addLayout(btn_layout)

        main_layout.addLayout(top_layout)

        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        self.progress_bar.setMinimumHeight(0)
        self.progress_bar.setMaximumHeight(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setStyleSheet("""
            QProgressBar {
                background: rgba(255,255,255,10);
                border-radius: 2px;
                border: none;
            }
            QProgressBar::chunk {
                background: #E2D189;
                border-radius: 2px;
            }
        """)
        main_layout.addWidget(self.progress_bar)

        self.update_ui_state()
        self.check_local_file()
        self.download_progress.connect(self._on_download_progress)
        self.download_complete.connect(self._on_download_complete)

    def _update_thumbnail(self):
        download_dir = self.get_download_dir()
        local_path = os.path.join(download_dir, self.file_name)
        ext = self.file_name.split('.')[-1].lower()
        if ext in ('jpg', 'jpeg', 'png', 'gif', 'bmp') and os.path.exists(local_path):
            try:
                with Image.open(local_path) as source_image:
                    img = source_image.copy()
                resampling = getattr(Image, "Resampling", Image)
                img.thumbnail((48, 48), resampling.LANCZOS)
                if img.mode not in ("RGB", "RGBA"):
                    img = img.convert("RGBA")
                image_buffer = BytesIO()
                img.save(image_buffer, format="PNG", optimize=True)

                pixmap = QPixmap()
                if not pixmap.loadFromData(image_buffer.getvalue(), "PNG") or pixmap.isNull():
                    raise ValueError("Qt could not decode the generated thumbnail")

                self.icon_lbl.setPixmap(pixmap)
                self.icon_lbl.setStyleSheet("background: transparent; border-radius: 10px;")
                self.icon_lbl.setText("")
                return
            except Exception as e:
                print(f"Ошибка создания миниатюры: {safe_error_text(e)}")
        self._set_default_icon()

    def _set_default_icon(self):
        self.icon_lbl.setPixmap(QPixmap())
        ext = self.file_name.split('.')[-1].lower()
        icon_map = {
            'jpg': '🖼️', 'jpeg': '🖼️', 'png': '🖼️', 'gif': '🖼️', 'bmp': '🖼️',
            'mp4': '🎬', 'mkv': '🎬', 'avi': '🎬',
            'mp3': '🎵', 'wav': '🎵', 'ogg': '🎵',
            'pdf': '📑'
        }
        self.icon_lbl.setText(icon_map.get(ext, '🔗'))
        self.icon_lbl.setStyleSheet("background: #3a3a3a; border-radius: 10px; font-size: 30px;")

    def update_ui_state(self):
        download_dir = self.get_download_dir()
        local_path = os.path.join(download_dir, self.file_name)
        file_exists = os.path.isfile(local_path)
        self._update_size_label()

        if self.scanning or self._open_verification_running:
            self.open_btn.setText("🔍")
            self.open_btn.setEnabled(False)
            self.open_btn.setToolTip(self._t("Идёт проверка безопасности..."))
            self.folder_btn.setEnabled(False)
            self._set_status("Идёт проверка безопасности...")
            self.status_lbl.setStyleSheet("color: #aaa; font-size: 11px; background: transparent; border: none;")
        elif not file_exists:
            self.open_btn.setText("⬇")
            self.open_btn.setEnabled(True)
            self.open_btn.setToolTip(self._t("Скачать файл"))
            self.folder_btn.setEnabled(False)
            self._set_status("")
            self.status_lbl.setStyleSheet("color: #aaa; font-size: 11px; background: transparent; border: none;")
        elif self.is_safe is True and self._scan_fingerprint:
            self.open_btn.setText("▶")
            self.open_btn.setEnabled(True)
            self.open_btn.setToolTip(self._t("Открыть файл"))
            self.folder_btn.setEnabled(True)
            self._set_status("✅ Файл прошёл проверку безопасности")
            self.status_lbl.setStyleSheet("color: #4CAF50; font-size: 11px; background: transparent; border: none;")
        else:
            self.open_btn.setText("⛔")
            self.open_btn.setEnabled(False)
            self.open_btn.setToolTip(self._t("Открытие заблокировано: безопасность файла не подтверждена"))
            self.folder_btn.setEnabled(True)
            if self.scan_status == "detected":
                status_text = "⛔ Обнаружена угроза; открытие заблокировано"
            elif self.scan_status == "blocked":
                status_text = "⛔ Проверка заблокирована системой; открытие заблокировано"
            else:
                status_text = "⚠️ Не удалось подтвердить безопасность файла; открытие заблокировано"
            self._set_status(status_text)
            self.status_lbl.setStyleSheet("color: #ff8a80; font-size: 11px; background: transparent; border: none;")

    def get_download_dir(self):
        parent = self.window()
        if hasattr(parent, 'settings'):
            download_path = parent.settings.get("download_path")
            if download_path:
                return download_path
        return QStandardPaths.writableLocation(QStandardPaths.DownloadLocation)

    def check_local_file(self):
        download_dir = self.get_download_dir()
        local_path = os.path.join(download_dir, self.file_name)
        if os.path.isfile(local_path):
            self._update_size_label(os.path.getsize(local_path))
            self._set_default_icon()
            self.start_scan()
        else:
            self._downloaded_size_bytes = None
            self._update_size_label(None)
            self._set_status("")
            self._update_thumbnail()
        self.update_ui_state()
