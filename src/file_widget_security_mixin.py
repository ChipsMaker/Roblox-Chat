
import hashlib
import os
import subprocess
import threading

from PyQt5.QtCore import Qt, QTimer, pyqtSlot
from PyQt5.QtGui import QPixmap
from PyQt5.QtWidgets import QApplication, QDialog, QLabel, QMessageBox, QSizePolicy, QVBoxLayout

from .ASMI_checker import scan_file
from .safe_errors import safe_error_text
from .file_widget_utils import RISKY_FILE_EXTENSIONS


class ImagePreviewDialog(QDialog):

    def __init__(self, pixmap: QPixmap, title: str, parent=None):
        super().__init__(parent, Qt.Window)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.setWindowModality(Qt.NonModal)
        self.setWindowTitle(str(title or "Image preview"))
        self.setMinimumSize(320, 240)
        self.setStyleSheet("QDialog { background: #111111; } QLabel { background: #111111; }")

        self._source_pixmap = QPixmap(pixmap)
        self.image_label = QLabel(self)
        self.image_label.setAlignment(Qt.AlignCenter)
        self.image_label.setMinimumSize(1, 1)
        self.image_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.image_label.setScaledContents(False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(0)
        layout.addWidget(self.image_label, 1)

        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(20)
        self._resize_timer.timeout.connect(self._refresh_scaled_image)

        screen = parent.screen() if parent is not None and hasattr(parent, "screen") else QApplication.primaryScreen()
        available = screen.availableGeometry().size() if screen is not None else None
        if available is not None:
            width = min(max(640, min(self._source_pixmap.width() + 40, 1100)), available.width())
            height = min(max(480, min(self._source_pixmap.height() + 60, 850)), available.height())
            self.resize(max(320, width), max(240, height))
        else:
            self.resize(900, 700)

    def showEvent(self, event):
        super().showEvent(event)
        self._resize_timer.start(0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._resize_timer.start()

    def _refresh_scaled_image(self):
        if self._source_pixmap.isNull():
            self.image_label.clear()
            return
        target_size = self.image_label.contentsRect().size()
        if target_size.width() <= 0 or target_size.height() <= 0:
            return
        scaled = self._source_pixmap.scaled(
            target_size, Qt.KeepAspectRatio, Qt.SmoothTransformation
        )
        self.image_label.setPixmap(scaled)


class FileWidgetSecurityMixin:

    def open_file(self):
        if self.is_safe is not True or not self._file_verified_for_open or not self._scan_fingerprint:
            QMessageBox.warning(self, self._t("Открытие заблокировано"),
                               self._t("Безопасность файла не подтверждена. Открытие запрещено."))
            return
        extension = os.path.splitext(self.file_name)[1].lower()
        if extension in RISKY_FILE_EXTENSIONS and not self._risky_open_confirmed:
            QMessageBox.warning(self, self._t("Открытие заблокировано"),
                               self._t("Для этого типа файла требуется отдельное подтверждение."))
            return
        self._file_verified_for_open = False
        self._risky_open_confirmed = False
        local_path = os.path.join(self.get_download_dir(), self.file_name)
        if not os.path.isfile(local_path):
            QMessageBox.information(self, self._t("Файл не загружен"), self._t("Сначала скачайте файл через Acerum."))
            return
        ext = self.file_name.rsplit('.', 1)[-1].lower() if '.' in self.file_name else ''
        if ext in ['jpg', 'jpeg', 'png', 'gif', 'bmp']:
            try:
                pixmap = QPixmap(local_path)
                if not pixmap.isNull():
                    owner_window = self.window()
                    viewer = ImagePreviewDialog(pixmap, self.file_name, owner_window)
                    self._image_viewer = viewer
                    viewer.show()
                    viewer.raise_()
                    viewer.activateWindow()
                    return
            except Exception as exc:
                print(f"Ошибка открытия изображения: {safe_error_text(exc)}")
        try:
            os.startfile(local_path)
        except OSError as exc:
            if getattr(exc, "winerror", None) != 1223:
                QMessageBox.warning(self, self._t("Ошибка открытия"),
                                   self._t(f"Не удалось открыть файл:\n{safe_error_text(exc)}"))
        except Exception as exc:
            QMessageBox.warning(self, self._t("Ошибка открытия"),
                               self._t(f"Не удалось открыть файл:\n{safe_error_text(exc)}"))
    def _verify_file_before_open(self):
        if self._open_verification_running or self.is_safe is not True or not self._scan_fingerprint:
            return
        local_path = os.path.join(self.get_download_dir(), self.file_name)
        expected = self._scan_fingerprint
        self._open_verification_running = True
        self.update_ui_state()

        def worker():
            valid = False
            reason = "Файл изменился после сканирования"
            try:
                before = os.stat(local_path)
                digest = hashlib.sha256()
                with open(local_path, "rb") as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                        digest.update(chunk)
                after = os.stat(local_path)
                current = (after.st_size, after.st_mtime_ns, digest.hexdigest())
                stable = before.st_size == after.st_size and before.st_mtime_ns == after.st_mtime_ns
                valid = stable and current == expected
                if valid:
                    reason = ""
            except Exception as exc:
                reason = f"Не удалось повторно проверить файл: {safe_error_text(exc)}"
            self.file_verified.emit(valid, reason)

        threading.Thread(target=worker, daemon=True, name="RobloxChat-FileVerify").start()
    @pyqtSlot(bool, str)
    def _on_file_verified(self, valid, reason):
        self._open_verification_running = False
        if valid:
            self._file_verified_for_open = True
            self.update_ui_state()
            self.open_file()
            return
        self.is_safe = None
        self._file_verified_for_open = False
        self.scan_status = "unavailable"
        self._scan_fingerprint = None
        self._set_default_icon()
        self._set_status("⚠️ " + (reason or "Файл изменился; требуется повторная проверка"))
        self.update_ui_state()
        self.start_scan()
    def start_scan(self):
        if self.scanning:
            return
        local_path = os.path.join(self.get_download_dir(), self.file_name)
        if not os.path.isfile(local_path):
            return

        self.scanning = True
        self.is_safe = None
        self._file_verified_for_open = False
        self._risky_open_confirmed = False
        self.scan_status = "scanning"
        self._scan_fingerprint = None
        self._set_default_icon()
        self.update_ui_state()

        def scan_thread():
            status = "unavailable"
            fingerprint = None
            try:
                status, fingerprint = scan_file(local_path, self.file_name)
            except Exception as exc:
                print(f"Ошибка сканирования: {safe_error_text(exc)}")
                status = "unavailable"
            result = status == "clean" and fingerprint is not None
            self.scanning = False
            self.scan_status = status
            self.is_safe = result
            self._scan_fingerprint = fingerprint if result else None
            self.scan_finished.emit(result)

        threading.Thread(target=scan_thread, daemon=True, name="RobloxChat-AMSI").start()
    @pyqtSlot(bool)
    def on_scan_finished(self, is_safe):
        if is_safe and self._scan_fingerprint:
            self._update_thumbnail()
        else:
            self._set_default_icon()
        self.update_ui_state()
        parent = self.window()
        if hasattr(parent, "show_toast"):
            if is_safe:
                parent.show_toast(self._t(f"✅ {self.file_name} — проверка безопасности пройдена"))
            elif self.scan_status == "detected":
                parent.show_toast(self._t(f"⛔ Обнаружена угроза в {self.file_name}; открытие заблокировано"))
            elif self.scan_status == "blocked":
                parent.show_toast(self._t(f"⛔ Проверка {self.file_name} заблокирована системой; открытие запрещено"))
            else:
                parent.show_toast(self._t(f"⚠️ Не удалось подтвердить безопасность {self.file_name}; открытие заблокировано"))
    def on_open_clicked(self):
        local_path = os.path.join(self.get_download_dir(), self.file_name)
        if not os.path.isfile(local_path):
            self.start_download()
        elif self.is_safe is True and self._scan_fingerprint:
            extension = os.path.splitext(self.file_name)[1].lower()
            if extension in RISKY_FILE_EXTENSIONS and not self._risky_open_confirmed:
                is_english = str(self.language).lower().startswith("en")
                dialog = QMessageBox(self)
                dialog.setIcon(QMessageBox.Warning)
                dialog.setWindowTitle("Potentially executable file" if is_english else "Потенциально исполняемый файл")
                dialog.setText(
                    "This file type can execute code. Open it only if you trust the sender. Continue?"
                    if is_english else
                    "Этот тип файла может выполнять код. Открывайте его, только если доверяете отправителю. Продолжить?"
                )
                proceed = dialog.addButton("Open anyway" if is_english else "Всё равно открыть", QMessageBox.AcceptRole)
                dialog.addButton("Cancel" if is_english else "Отмена", QMessageBox.RejectRole)
                dialog.setDefaultButton(dialog.buttons()[-1])
                dialog.exec_()
                if dialog.clickedButton() is not proceed:
                    return
                self._risky_open_confirmed = True
            self._verify_file_before_open()
        elif not self.scanning:
            self.start_scan()
    def on_folder_clicked(self):
        download_dir = self.get_download_dir()
        local_path = os.path.join(download_dir, self.file_name)
        if not os.path.exists(local_path):
            QMessageBox.information(self, self._t("Файл не найден"), self._t("Сначала загрузите файл."))
            return
        try:
            subprocess.Popen(['explorer', '/select,', os.path.normpath(local_path)])
        except Exception as e:
            QMessageBox.warning(self, self._t("Ошибка"), self._t(f"Не удалось открыть папку:\n{safe_error_text(e)}"))
