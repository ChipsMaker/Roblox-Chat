import os
from .config import MAX_FILE_BYTES
from .safe_errors import safe_error_text
from PyQt5.QtWidgets import *
from PyQt5.QtCore import *
from PyQt5.QtGui import *


class ChatAppUIFileMixin:
    @staticmethod
    def _style_icon_button(button, font_size=14, danger=False):
        normal = "rgba(255,255,255,175)"
        hover = "#FF8A80" if danger else "#FFF0B0"
        pressed = "#FF5252" if danger else "#E2D189"
        button.setCursor(Qt.PointingHandCursor)
        button.setStyleSheet(f"""
            QPushButton {{ color: {normal}; background: transparent; border: 1px solid transparent;
                border-radius: 7px; font-size: {font_size}px; font-weight: bold; }}
            QPushButton:hover {{ color: {hover}; background: rgba(226,209,137,28);
                border-color: rgba(226,209,137,65); }}
            QPushButton:pressed {{ color: {pressed}; background: rgba(226,209,137,65);
                border-color: rgba(226,209,137,110); padding-top: 2px; }}
            QPushButton:disabled {{ color: rgba(255,255,255,65); background: transparent; }}
        """)

    @staticmethod
    def _style_action_button(button, font_size=20):
        button.setCursor(Qt.PointingHandCursor)
        button.setStyleSheet(f"""
            QPushButton {{ color: #E2D189; background: transparent; border: 1px solid transparent;
                border-radius: 9px; font-size: {font_size}px; }}
            QPushButton:hover {{ color: #FFF0B0; background: rgba(226,209,137,32);
                border-color: rgba(226,209,137,80); }}
            QPushButton:pressed {{ color: #FFFFFF; background: rgba(226,209,137,78);
                border-color: rgba(226,209,137,150); padding-top: 2px; }}
            QPushButton:disabled {{ color: #E2D189; background: rgba(226,209,137,24);
                border: 1px solid rgba(226,209,137,80); }}
        """)

    def _restore_attach_button(self):
        timer = getattr(self, "_file_picker_dots_timer", None)
        if timer is not None:
            timer.stop()
        self._file_picker_phase = 0
        self.attach_btn.setText("🔗")
        self.attach_btn.setEnabled(True)
        self.attach_btn.setCursor(Qt.PointingHandCursor)
        self.attach_btn.setToolTip(self._t("Прикрепить файлы"))
        self._file_dialog = None
        self._animate_button_feedback(self.attach_btn, 1.0)

    def _animate_file_picker_dots(self):
        if getattr(self, "_file_dialog", None) is None:
            timer = getattr(self, "_file_picker_dots_timer", None)
            if timer is not None:
                timer.stop()
            return
        self._file_picker_phase = (getattr(self, "_file_picker_phase", 0) % 3) + 1
        self.attach_btn.setText("·" * self._file_picker_phase)
        self._animate_button_feedback(self.attach_btn, 0.82 if self._file_picker_phase == 2 else 0.96)

    def _accept_selected_files(self, paths):
        self._restore_attach_button()
        for file_path in paths:
            try:
                if not os.path.isfile(file_path):
                    continue
                if os.path.getsize(file_path) > MAX_FILE_BYTES:
                    QMessageBox.warning(self, "Acerum", self._t(f"Файл слишком большой (макс. 1 ГБ):\n{os.path.basename(file_path)}"))
                    continue
                self.add_pending_file_task(file_path)
            except OSError as exc:
                QMessageBox.warning(self, "Acerum", self._t(f"Не удалось прочитать файл: {safe_error_text(exc)}"))

    def select_file(self):
        if getattr(self, "_file_dialog", None) is not None:
            return

        self.attach_btn.setEnabled(False)
        self.attach_btn.setCursor(Qt.WaitCursor)
        self.attach_btn.setText("·")
        self.attach_btn.setToolTip(self._t("Открываем выбор файлов…"))
        self._file_picker_phase = 0
        timer = getattr(self, "_file_picker_dots_timer", None)
        if timer is None:
            timer = QTimer(self)
            timer.setInterval(240)
            timer.timeout.connect(self._animate_file_picker_dots)
            self._file_picker_dots_timer = timer
        timer.start()
        self.attach_btn.repaint()
        QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)

        dialog = QFileDialog(self, self._t("Выберите файлы для отправки"))
        dialog.setFileMode(QFileDialog.ExistingFiles)
        dialog.setAcceptMode(QFileDialog.AcceptOpen)
        dialog.setOption(QFileDialog.ReadOnly, True)
        dialog.filesSelected.connect(self._accept_selected_files)
        dialog.rejected.connect(self._restore_attach_button)
        self._file_dialog = dialog
        dialog.open()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self.drag_overlay.show()
            self._animate_widget_in(self.drag_overlay, 130)

    def dragLeaveEvent(self, event):
        self._animate_widget_out(self.drag_overlay, 110)

    def dropEvent(self, event):
        self._animate_widget_out(self.drag_overlay, 110)
        files = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        for path in files:
            try:
                if not os.path.isfile(path):
                    continue
                if os.path.getsize(path) > MAX_FILE_BYTES:
                    QMessageBox.warning(self, "Acerum", self._t("Файл слишком большой (макс. 1 ГБ)"))
                    continue
                self.add_pending_file_task(path)
            except OSError as exc:
                QMessageBox.warning(self, "Acerum", self._t(f"Не удалось прочитать файл: {safe_error_text(exc)}"))
