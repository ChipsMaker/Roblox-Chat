
import os
import re
import tempfile
import threading
import time

import zstandard as zstd
from PyQt5.QtCore import QEasingCurve, QPropertyAnimation, QTimer, pyqtSlot
from PyQt5.QtWidgets import QMessageBox

from .config import VERSION, MAX_FILE_BYTES, MAX_UPLOAD_PAYLOAD_BYTES
from .uploader import optimal_io_chunk_size
from .safe_errors import safe_error_text
from .secure_http import SameOriginSession
from .file_widget_utils import _copy_stream_limited, human_readable_size, sanitize_filename


class FileWidgetDownloadMixin:

    def _animate_progress_visibility(self, visible, duration=170):
        try:
            bar = self.progress_bar
            previous = self._progress_height_animation
            if previous is not None:
                previous.stop()
                previous.deleteLater()
            if visible:
                bar.setVisible(True)
                start_value, end_value = bar.maximumHeight(), 4
            else:
                start_value, end_value = bar.maximumHeight(), 0
            animation = QPropertyAnimation(bar, b"maximumHeight", self)
            animation.setDuration(duration)
            animation.setStartValue(start_value)
            animation.setEndValue(end_value)
            animation.setEasingCurve(QEasingCurve.OutCubic if visible else QEasingCurve.InCubic)
            if not visible:
                animation.finished.connect(lambda b=bar: b.setVisible(False))
            self._progress_height_animation = animation
            animation.start()
        except RuntimeError:
            self.progress_bar.setVisible(bool(visible))
    def _animate_progress_value(self, value):
        try:
            previous = self._progress_value_animation
            if previous is not None:
                previous.stop()
                previous.deleteLater()
            animation = QPropertyAnimation(self.progress_bar, b"value", self)
            animation.setDuration(95)
            animation.setStartValue(self.progress_bar.value())
            animation.setEndValue(max(0, min(100, int(value))))
            animation.setEasingCurve(QEasingCurve.OutCubic)
            self._progress_value_animation = animation
            animation.start()
        except RuntimeError:
            self.progress_bar.setValue(int(value))
    def start_download(self):
        download_dir = self.get_download_dir()
        filename = sanitize_filename(self.file_name)
        output_path = os.path.join(download_dir, filename)

        self.progress_bar.setValue(0)
        self._animate_progress_visibility(True, 180)
        self.open_btn.setEnabled(False)
        self.folder_btn.setEnabled(False)
        self._download_stage_source = "Подготовка соединения"
        self._set_status(self._download_stage_source)

        url = f"{self.active_server}/acerum/download/{self.file_id}"
        print("[Download] Начинаю загрузку файла")

        def run():
            response = None
            download_session = None
            try:
                start_time = time.monotonic()
                chunk_size = optimal_io_chunk_size()
                self._emit_download_stage("Подготовка соединения")
                if not re.match(r'^[a-f0-9\-]{36}$', self.file_id):
                    raise ValueError("Invalid file ID")
                if not self.room_code or not self.user_uuid:
                    raise RuntimeError("Не удалось подтвердить доступ к комнате для скачивания")

                download_session = SameOriginSession()
                response = download_session.get(
                    url,
                    params={"room_code": self.room_code, "user_uuid": self.user_uuid},
                    headers={"X-Device-Token": self.device_token or "", "X-Client-Version": str(VERSION), "User-Agent": f"RobloxChat/{VERSION}"},
                    stream=True,
                    timeout=(15, 120),
                    allow_redirects=False,
                )
                if 300 <= response.status_code < 400:
                    response.close()
                    raise RuntimeError("Download redirect refused to protect device credentials")
                response.raise_for_status()
                total_length = response.headers.get("Content-Length")
                total_size = int(total_length) if total_length else 0
                if total_size > MAX_UPLOAD_PAYLOAD_BYTES:
                    raise ValueError("Файл превышает максимальный размер передачи (1 ГБ).")

                downloaded = 0
                last_bytes = 0
                last_time = time.monotonic()
                smoothed_speed = 0.0
                self._emit_download_stage("Получение данных и запись на диск")
                os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
                with tempfile.TemporaryDirectory(prefix="robloxchat-download-", dir=os.path.dirname(os.path.abspath(output_path))) as temp_dir:
                    encrypted_path = os.path.join(temp_dir, "encrypted.bin")
                    decrypted_path = os.path.join(temp_dir, "decrypted.bin")
                    completed_path = os.path.join(temp_dir, "completed.bin")

                    with open(encrypted_path, "wb", buffering=chunk_size) as encrypted_file:
                        for chunk in response.iter_content(chunk_size=chunk_size):
                            if not chunk:
                                continue
                            downloaded += len(chunk)
                            if downloaded > MAX_UPLOAD_PAYLOAD_BYTES:
                                raise ValueError("Файл превышает максимальный размер передачи (1 ГБ).")
                            encrypted_file.write(chunk)
                            now = time.monotonic()
                            if now - last_time >= 0.25:
                                delta_bytes = downloaded - last_bytes
                                delta_time = max(0.001, now - last_time)
                                if delta_bytes:
                                    instant_speed = delta_bytes / delta_time
                                    smoothed_speed = instant_speed if smoothed_speed <= 0 else smoothed_speed * 0.35 + instant_speed * 0.65
                                last_bytes, last_time = downloaded, now
                            self.download_progress.emit(downloaded, total_size, smoothed_speed)
                    response.close()
                    download_session.close()
                    response = None
                    download_session = None

                    encrypted_size = os.path.getsize(encrypted_path)
                    self._emit_download_stage("Расшифровка")
                    if encrypted_size < 28:
                        raise ValueError("Повреждённый или слишком короткий зашифрованный файл")
                    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
                    with open(encrypted_path, "rb", buffering=chunk_size) as encrypted_file:
                        nonce = encrypted_file.read(12)
                        encrypted_file.seek(-16, os.SEEK_END)
                        tag = encrypted_file.read(16)
                        encrypted_file.seek(12)
                        remaining = encrypted_size - 28
                        decryptor = Cipher(algorithms.AES(self.crypto.key), modes.GCM(nonce, tag)).decryptor()
                        with open(decrypted_path, "wb", buffering=chunk_size) as decrypted_file:
                            while remaining > 0:
                                chunk = encrypted_file.read(min(chunk_size, remaining))
                                if not chunk:
                                    raise ValueError("Файл неожиданно оборвался во время расшифровки")
                                remaining -= len(chunk)
                                plain = decryptor.update(chunk)
                                if plain:
                                    decrypted_file.write(plain)
                            tail = decryptor.finalize()
                            if tail:
                                decrypted_file.write(tail)
                    os.remove(encrypted_path)

                    self._emit_download_stage("Распаковка")
                    with open(decrypted_path, "rb") as probe:
                        is_zstd = probe.read(4) == b"\x28\xb5\x2f\xfd"
                    with open(completed_path, "wb", buffering=chunk_size) as output_file:
                        if is_zstd:
                            try:
                                with open(decrypted_path, "rb", buffering=chunk_size) as compressed_file:
                                    with zstd.ZstdDecompressor().stream_reader(compressed_file, read_size=chunk_size) as reader:
                                        _copy_stream_limited(reader, output_file, MAX_FILE_BYTES, chunk_size=chunk_size)
                            except zstd.ZstdError:
                                output_file.seek(0)
                                output_file.truncate(0)
                                with open(decrypted_path, "rb", buffering=chunk_size) as source_file:
                                    _copy_stream_limited(source_file, output_file, MAX_FILE_BYTES, chunk_size=chunk_size)
                        else:
                            with open(decrypted_path, "rb", buffering=chunk_size) as source_file:
                                _copy_stream_limited(source_file, output_file, MAX_FILE_BYTES, chunk_size=chunk_size)
                        output_file.flush()
                        os.fsync(output_file.fileno())
                    self._emit_download_stage("Сохранение файла")
                    os.replace(completed_path, output_path)

                final_size = os.path.getsize(output_path)
                if final_size > MAX_FILE_BYTES:
                    try:
                        os.remove(output_path)
                    except OSError:
                        pass
                    raise ValueError("Файл превышает максимальный размер 1 ГБ.")
                print(f"[Download] Файл сохранён, размер {final_size} байт; длительность {time.monotonic() - start_time:.1f} с")
                self.download_complete.emit(final_size)

            except Exception as e:
                try:
                    if response is not None:
                        response.close()
                except Exception:
                    pass
                try:
                    if download_session is not None:
                        download_session.close()
                except Exception:
                    pass
                safe_message = safe_error_text(e, fallback="Не удалось загрузить файл.")
                print(f"[Download] {safe_message}")
                self._pending_download_error = f"Ошибка загрузки: {safe_message}"
                self.download_complete.emit(-1)

        threading.Thread(target=run, daemon=True, name="RobloxChat-FileDownload").start()

    def _emit_download_stage(self, stage):
        stage_codes = {
            "Подготовка соединения": 1,
            "Получение данных и запись на диск": 2,
            "Расшифровка": 3,
            "Распаковка": 4,
            "Сохранение файла": 5,
        }
        self.download_progress.emit(-1, stage_codes.get(str(stage), 1), 0.0)

    def _on_download_stage(self, stage):
        self._download_stage_source = str(stage)
        self._set_status(self._download_stage_source)

    @pyqtSlot(int, int, float)
    def _on_download_progress(self, done, total, speed):
        if done < 0:
            stage_names = {
                1: "Подготовка соединения",
                2: "Получение данных и запись на диск",
                3: "Расшифровка",
                4: "Распаковка",
                5: "Сохранение файла",
            }
            self._on_download_stage(stage_names.get(int(total), "Получение данных"))
            return
        self._update_download_progress(done, total, speed)
    def _update_download_progress(self, done, total, speed):
        stage = getattr(self, "_download_stage_source", "Получение данных")
        stage_text = self._t(stage)
        speed_str = human_readable_size(speed) + "/s" if speed else ""
        if total > 0:
            percent = int(done / total * 100)
            self._animate_progress_value(percent)
            self._set_status(f"{stage_text}: {human_readable_size(done)} / {human_readable_size(total)}  {speed_str}".rstrip())
        else:
            self._set_status(f"{stage_text}: {human_readable_size(done)}  {speed_str}".rstrip())
    def _on_download_complete(self, size):
        if size < 0:
            error = getattr(self, "_pending_download_error", "Ошибка загрузки: Не удалось загрузить файл.")
            self._pending_download_error = None
            self._on_download_error(error)
            return
        self._animate_progress_value(100)
        QTimer.singleShot(180, lambda: self._animate_progress_visibility(False, 150))
        self._downloaded_size_bytes = int(size)
        if hasattr(self, "_update_size_label"):
            self._update_size_label(int(size))
        self._set_status(f"Загружен: {human_readable_size(size)}; проверка безопасности...")
        self._set_default_icon()
        self.is_safe = None
        self.scan_status = "not_scanned"
        self._scan_fingerprint = None
        self._file_verified_for_open = False
        self.start_scan()
        self.update_ui_state()
    def _on_download_error(self, error_msg):
        safe_message = safe_error_text(error_msg, fallback="Не удалось загрузить файл.")
        print(f"[UI] Ошибка загрузки: {safe_message}")
        QMessageBox.critical(self, self._t("Ошибка загрузки"), self._t(safe_message))
        self._animate_progress_visibility(False, 130)
        self._set_status(safe_message)
        self.open_btn.setEnabled(True)
        self.folder_btn.setEnabled(False)
        self.update_ui_state()
