import os
import time
import threading
import subprocess
import requests
import hashlib
import hmac
import re
from urllib.parse import urlparse, urljoin
from PyQt5.QtWidgets import *
from PyQt5.QtCore import *
from PyQt5.QtGui import *
from .localization import translate_text
from .safe_errors import safe_error_text
from .config import GITHUB_REPO


def normalize_release_digest(value):
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"sha256:([0-9a-fA-F]{64})", value.strip())
    return match.group(1).lower() if match else None


def is_trusted_release_url(url, expected_version=None):
    parsed = urlparse(str(url or ""))
    repo_parts = str(GITHUB_REPO or "").strip("/").split("/", 1)
    if len(repo_parts) != 2 or not all(repo_parts):
        return False
    try:
        port = parsed.port
    except ValueError:
        return False
    segments = [segment for segment in parsed.path.split("/") if segment]
    if len(segments) != 6 or parsed.path != "/" + "/".join(segments):
        return False
    owner, repo, releases, download, tag, asset = segments
    if (owner != repo_parts[0] or repo != repo_parts[1]
            or releases != "releases" or download != "download"
            or asset.casefold() != "robloxchat.exe"):
        return False
    tag_match = re.fullmatch(r"v?((?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*))(?:_critical)?", tag, re.IGNORECASE)
    if not tag_match:
        return False
    if expected_version is not None and tag_match.group(1) != str(expected_version).removeprefix("v"):
        return False
    return (parsed.scheme.lower() == "https" and (parsed.hostname or "").lower() == "github.com"
            and not parsed.username and not parsed.password and port in (None, 443)
            and not parsed.query and not parsed.fragment)


def _is_trusted_release_url(url):
    return is_trusted_release_url(url)


def _is_trusted_download_redirect(url):
    parsed = urlparse(str(url or ""))
    host = (parsed.hostname or "").lower()
    if host == "github.com":
        return is_trusted_release_url(url)
    try:
        port = parsed.port
    except ValueError:
        return False
    return (parsed.scheme.lower() == "https" and host in {
        "release-assets.githubusercontent.com", "objects.githubusercontent.com"
    } and not parsed.username and not parsed.password and port in (None, 443)
            and not parsed.fragment)


def _get_release_asset_response(url, *, timeout=(5, 30), max_redirects=5):
    current_url = url
    for redirect_count in range(max_redirects + 1):
        if not _is_trusted_download_redirect(current_url):
            raise ValueError("Загрузка перенаправлена через недоверенный домен")
        response = requests.get(
            current_url, stream=True, timeout=timeout, allow_redirects=False
        )
        if response.status_code not in (301, 302, 303, 307, 308):
            return response
        location = response.headers.get("Location")
        response.close()
        if not location:
            raise ValueError("GitHub вернул redirect без Location")
        if redirect_count >= max_redirects:
            raise ValueError("Превышено число перенаправлений GitHub Release")
        current_url = urljoin(current_url, location)
        if not _is_trusted_download_redirect(current_url):
            raise ValueError("Заблокировано перенаправление на недоверенный домен")
    raise ValueError("Не удалось получить файл GitHub Release")


class DownloadWindow(QWidget):
    progress_signal = pyqtSignal(int, str)
    finished_signal = pyqtSignal(str)
    error_signal = pyqtSignal(str)

    def __init__(self, download_url, new_version, current_exe, expected_sha256=None, language="ru"):
        super().__init__()
        normalized_digest = normalize_release_digest(expected_sha256) if isinstance(expected_sha256, str) and expected_sha256.startswith("sha256:") else (expected_sha256.lower() if isinstance(expected_sha256, str) and re.fullmatch(r"[0-9a-fA-F]{64}", expected_sha256) else None)
        if not is_trusted_release_url(download_url, expected_version=str(new_version)):
            raise ValueError("Недоверенный URL обновления: разрешён только RobloxChat.exe из настроенного GitHub Release")
        if not normalized_digest:
            raise ValueError("Нельзя установить обновление без корректного SHA-256 из GitHub Release")
        self.expected_sha256 = normalized_digest
        self.download_url = download_url
        self.language = language or "ru"
        self.new_version = new_version
        self.current_exe = current_exe
        self.new_exe = self.current_exe + ".new"
        self.is_paused = False
        self.is_stopped = False
        self.oldPos = QPoint()

        self.progress_signal.connect(self._update_ui)
        self.finished_signal.connect(self._finalize)
        self.error_signal.connect(self._show_error)

        self.init_ui()
        self.setWindowOpacity(0.0)
        self.show()
        self._window_fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._window_fade.setDuration(220)
        self._window_fade.setStartValue(0.0)
        self._window_fade.setEndValue(1.0)
        self._window_fade.setEasingCurve(QEasingCurve.OutCubic)
        self._window_fade.start()
        self._progress_animation = None
        threading.Thread(target=self._download_thread, daemon=True).start()

    def _t(self, text):
        return translate_text(text, self.language)

    def set_language(self, language):
        self.language = "en" if str(language).lower().startswith("en") else "ru"
        self.title_lbl.setText(self._t(f"Обновление до v{self.new_version}"))
        self.pause_btn.setToolTip(self._t("Приостановить / продолжить загрузку"))
        self.close_btn.setToolTip(self._t("Отменить загрузку"))
        current_status = getattr(self, "_last_status_source", "Загрузка приостановлена" if self.is_paused else "Подключение...")
        self.lbl.setText(self._t(current_status))

    def init_ui(self):
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.resize(350, 130)
        screen = QApplication.primaryScreen().geometry()
        self.move((screen.width() - self.width()) // 2, (screen.height() - self.height()) // 2)

        self.frame = QFrame(self)
        self.frame.setGeometry(0, 0, 350, 130)
        self.frame.setStyleSheet("background: rgba(12, 12, 12, 240); border-radius: 12px; border: 1px solid rgba(226, 209, 137, 60);")

        layout = QVBoxLayout(self.frame)

        header = QHBoxLayout()
        self.title_lbl = QLabel(self._t(f"Обновление до v{self.new_version}"))
        self.title_lbl.setStyleSheet("color: white; font-weight: bold; font-family: 'Segoe UI';")
        self.pause_btn = QPushButton("❚❚")
        self.pause_btn.setFixedSize(24, 24)
        self.pause_btn.setCursor(Qt.PointingHandCursor)
        self.pause_btn.setToolTip(self._t("Приостановить / продолжить загрузку"))
        self.pause_btn.setStyleSheet("QPushButton{color:#E2D189;background:transparent;border:1px solid transparent;border-radius:7px;font-size:14px;} QPushButton:hover{background:rgba(226,209,137,35);border-color:rgba(226,209,137,90);} QPushButton:pressed{background:rgba(226,209,137,85);}")
        self.pause_btn.clicked.connect(self.toggle_pause)
        self.close_btn = QPushButton("✕")
        self.close_btn.setFixedSize(24, 24)
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.setToolTip(self._t("Отменить загрузку"))
        self.close_btn.setStyleSheet("QPushButton{color:#ff8a80;background:transparent;border:1px solid transparent;border-radius:7px;font-size:16px;} QPushButton:hover{background:rgba(255,92,92,35);border-color:rgba(255,92,92,100);} QPushButton:pressed{background:rgba(255,92,92,85);}")
        self.close_btn.clicked.connect(self.stop_download)
        header.addWidget(self.title_lbl)
        header.addStretch()
        header.addWidget(self.pause_btn)
        header.addWidget(self.close_btn)
        layout.addLayout(header)

        self.lbl = QLabel(self._t("Подключение..."))
        self.lbl.setStyleSheet("color: rgba(255,255,255,180); font-family: 'Segoe UI'; font-size: 11px;")
        layout.addWidget(self.lbl)

        self.pbar = QProgressBar()
        self.pbar.setStyleSheet("""
            QProgressBar { background: rgba(255,255,255,10); border-radius: 5px; text-align: center; color: transparent; height: 12px; }
            QProgressBar::chunk { background: #E2D189; border-radius: 5px; }
        """)
        layout.addWidget(self.pbar)

    def format_speed(self, bytes_per_sec):
        if bytes_per_sec < 1024: return f"{bytes_per_sec:.1f} B/s"
        if bytes_per_sec < 1024**2: return f"{bytes_per_sec/1024:.1f} KB/s"
        if bytes_per_sec < 1024**3: return f"{bytes_per_sec/(1024**2):.1f} MB/s"
        return f"{bytes_per_sec/(1024**3):.1f} GB/s"

    def toggle_pause(self):
        self.is_paused = not self.is_paused
        self.pause_btn.setText("▶" if self.is_paused else "❚❚")
        if self.is_paused:
            self.lbl.setText(self._t("Загрузка приостановлена"))

    def stop_download(self):
        self.is_stopped = True
        self.close()
        if os.path.exists(self.new_exe):
            try:
                os.remove(self.new_exe)
            except:
                pass

    def _download_thread(self):
        try:
            digest = hashlib.sha256()
            r = _get_release_asset_response(self.download_url, timeout=(5, 30))
            try:
                r.raise_for_status()
                if not _is_trusted_download_redirect(r.url):
                    raise ValueError("Загрузка завершилась на недоверенном домене")
                total = int(r.headers.get('content-length', 0))
                done = 0
                last_done = 0
                start_time = time.time()
                with open(self.new_exe, 'wb') as f:
                    for chunk in r.iter_content(chunk_size=1024 * 256):
                        if self.is_stopped:
                            return
                        while self.is_paused:
                            if self.is_stopped:
                                return
                            time.sleep(0.25)
                        if chunk:
                            f.write(chunk)
                            digest.update(chunk)
                            done += len(chunk)
                            now = time.time()
                            if now - start_time >= 0.5:
                                speed = (done - last_done) / (now - start_time)
                                percent = int(done / total * 100) if total > 0 else 0
                                status = f"Скорость: {self.format_speed(speed)} | Осталось: {(total-done)//1024} KB" if total > 0 else f"Загружено: {done//1024} KB"
                                self.progress_signal.emit(percent, status)
                                last_done = done
                                start_time = now
                    f.flush()
                    os.fsync(f.fileno())
            finally:
                r.close()

            actual = digest.hexdigest()
            if not hmac.compare_digest(actual, self.expected_sha256):
                try:
                    os.remove(self.new_exe)
                except OSError:
                    pass
                raise ValueError("SHA-256 загруженного установщика не совпадает с GitHub Release. Запуск отменён")
            if not self.is_stopped:
                self.progress_signal.emit(100, "SHA-256 проверен. Подготовка установки...")
                self.finished_signal.emit(self.new_exe)
        except Exception as e:
            try:
                if os.path.exists(self.new_exe):
                    os.remove(self.new_exe)
            except OSError:
                pass
            if not self.is_stopped:
                self.error_signal.emit(safe_error_text(e, fallback="Не удалось загрузить обновление."))

    @pyqtSlot(int, str)
    def _update_ui(self, percent, status_text):
        if self._progress_animation is not None:
            self._progress_animation.stop()
        self._progress_animation = QPropertyAnimation(self.pbar, b"value", self)
        self._progress_animation.setDuration(260)
        self._progress_animation.setStartValue(self.pbar.value())
        self._progress_animation.setEndValue(max(0, min(100, int(percent))))
        self._progress_animation.setEasingCurve(QEasingCurve.OutCubic)
        self._progress_animation.start()
        self._last_status_source = status_text
        self.lbl.setText(self._t(status_text))

    @pyqtSlot(str)
    def _show_error(self, err):
        self._last_status_source = f"Ошибка: {safe_error_text(err, fallback='Не удалось выполнить обновление.')[:40]}"
        self.lbl.setText(self._t(self._last_status_source))
        self.pbar.setValue(0)

    @pyqtSlot(str)
    def _finalize(self, new_exe):
        import tempfile, shutil, traceback
        log_file = os.path.join(tempfile.gettempdir(), "updater_debug.log")

        def log(msg):
            with open(log_file, "a", encoding="utf-8") as f:
                f.write(f"{time.time()} - {msg}\n")

        log("=== _finalize START ===")

        self._last_status_source = "Перезапуск приложения..."
        self.lbl.setText(self._t(self._last_status_source))
        self.pause_btn.setEnabled(False)
        self.close_btn.setEnabled(False)
        QApplication.processEvents()

        current = os.path.abspath(self.current_exe)
        new = os.path.abspath(new_exe)
        old = current + ".old"
        log(f"current={current}, new={new}, old={old}")

        try:
            if os.path.exists(old):
                os.remove(old)
                log("Removed old")
            os.rename(current, old)
            log("rename current->old OK")
        except Exception as e:
            log(f"rename error: {safe_error_text(e)}")
            try:
                shutil.move(current, old)
                log("move current->old OK")
            except Exception as e2:
                log(f"move error: {safe_error_text(e2)}")
                self._show_error(f"Не удалось переименовать: {safe_error_text(e)}")
                return

        try:
            os.rename(new, current)
            log("rename new->current OK")
        except Exception as e:
            log(f"rename new error: {safe_error_text(e)}")
            try:
                shutil.move(new, current)
                log("move new->current OK")
            except Exception as e2:
                log(f"move error: {safe_error_text(e2)}")
                try:
                    os.rename(old, current)
                    log("rollback OK")
                except Exception as rb:
                    log(f"rollback error: {safe_error_text(rb)}")
                self._show_error(f"Не удалось переместить файл: {safe_error_text(e)}")
                return

        log("Files renamed successfully")

        clean_env = {}
        allowed_keys = [
            'PATH', 'SYSTEMROOT', 'SYSTEMDRIVE', 'TEMP', 'TMP',
            'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'COMSPEC', 'WINDIR',
            'ProgramFiles', 'ProgramFiles(x86)', 'CommonProgramFiles',
            'HOMEDRIVE', 'HOMEPATH', 'OS', 'PROCESSOR_ARCHITECTURE'
        ]
        for key in allowed_keys:
            if key in os.environ:
                clean_env[key] = os.environ[key]

        for key in list(clean_env.keys()):
            if key.startswith('_PYI_') or key.startswith('PYTHON'):
                del clean_env[key]
        log(f"Clean environment created with keys: {list(clean_env.keys())}")

        bat_fd, bat_path = tempfile.mkstemp(
            prefix="RobloxChat-update-",
            suffix=".bat",
        )
        os.close(bat_fd)

        try:
            with open(bat_path, "w", encoding="utf-8") as f:
                f.write(
                    "@echo off\n"
                    "timeout /t 2 /nobreak > nul\n"
                    f'start "" "{current}"\n'
                    "timeout /t 3 /nobreak > nul\n"
                    f'del "{old}" 2> nul\n'
                    'del "%~f0"\n'
                )
            log(f"Bat script written to {bat_path}")
        except Exception as e:
            log(f"Failed to write bat script: {safe_error_text(e)}")
            try:
                os.remove(bat_path)
            except OSError:
                pass
            self._show_error(f"Не удалось создать скрипт перезапуска: {safe_error_text(e)}")
            return

        log("Launching bat script with clean environment")
        try:
            proc = subprocess.Popen(
                ["cmd.exe", "/c", bat_path],
                env=clean_env,
                creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW
            )
            log(f"Bat script launched, PID={proc.pid}")
            time.sleep(1.5)
        except Exception as e:
            log(f"Exception launching bat: {safe_error_text(e)}")
            log(traceback.format_exc())
            try:
                os.remove(bat_path)
            except OSError:
                pass
            self._show_error(f"Не удалось запустить скрипт перезапуска: {safe_error_text(e)}")
            return

        log("Exiting old app")
        QApplication.quit()
        os._exit(0)

    def mousePressEvent(self, event):
        self.oldPos = event.globalPos()

    def mouseMoveEvent(self, event):
        delta = QPoint(event.globalPos() - self.oldPos)
        self.move(self.x() + delta.x(), self.y() + delta.y())
        self.oldPos = event.globalPos()
