import os, json, time, threading, sys, requests, hmac, hashlib, winreg, ctypes, ctypes.wintypes, base64, asyncio
from PyQt5.QtWidgets import *
from PyQt5.QtCore import QStandardPaths, QTimer, Qt
from .config import GITHUB_REPO, version_key, MAIN_SERVER_URL, BACKUP_SERVER_URL
from pathlib import Path
from .download_window import DownloadWindow, normalize_release_digest
from .release_updates import get_update_candidate
from .safe_errors import safe_error_text

class ChatAppSettingsMixin:
    def load_settings(self):
        default_settings = {
            "name": "",
            "last_changed": 0,
            "auto_update": True,
            "slash_activation": True,
            "download_path": None,
            "audio_input_device": "default",
            "audio_output_device": "default",
            "user_uuid": None,
            "device_token_dpapi": None,
            "reserve_route_grant_dpapi": None,
            "use_reserve_route": False,
            "language": "ru",
            "language_selected": False
        }
        if os.path.exists(self.settings_path):
            with open(self.settings_path, 'r', encoding='utf-8') as f:
                try:
                    self.settings = json.load(f)
                except:
                    self.settings = default_settings
                    return

            signature = self.settings.pop("signature", None)
            expected_sig = self._compute_signature(self.settings)

            if not signature or not hmac.compare_digest(signature, expected_sig):
                self.settings["name"] = ""
                self.settings["last_changed"] = 0
                self.settings["device_token"] = None
                self.settings["device_token_dpapi"] = None
                self.settings["user_uuid"] = None
                self.settings["reserve_route_grant_dpapi"] = None
                self.settings.pop("reserve_route_unlocked", None)
                self.settings["use_reserve_route"] = False
                self.settings.setdefault("language", "ru")
                self.settings["language_selected"] = False
                self.save_settings()
                return

            if "reserve_route_grant_dpapi" not in self.settings:
                self.settings["reserve_route_grant_dpapi"] = None
                self.settings["use_reserve_route"] = False
            self.settings.pop("reserve_route_unlocked", None)

            had_language_marker = "language_selected" in self.settings
            for k, v in default_settings.items():
                if k not in self.settings:
                    self.settings[k] = True if k == "language_selected" and not had_language_marker else v
            if self.settings.get("language") not in ("ru", "en"):
                self.settings["language"] = "ru"
            self.settings.pop("manual_server", None)
        else:
            self.settings = default_settings.copy()

    def save_settings(self):
        self.settings["signature"] = self._compute_signature(self.settings)
        with open(self.settings_path, 'w', encoding='utf-8') as f:
            json.dump(self.settings, f, indent=2)

    def can_change_name(self):
        last_changed = self.settings.get("last_changed", 0)
        now = time.time()
        cooldown_period = 604800
        if now - last_changed > cooldown_period:
            return True, 0
        remaining_sec = cooldown_period - (now - last_changed)
        days_left = int(remaining_sec // 86400) + 1
        return False, days_left

    def change_save_path(self):
        path = QFileDialog.getExistingDirectory(self, self._t("Выберите папку для скачивания"))
        if path:
            self.settings["download_path"] = path
            self.path_display.setText(path)

    def _get_or_create_signing_key(self):
        reg_path = r"Software\Red65\Chat"
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_READ)
            signing_key = winreg.QueryValueEx(key, "SigningKey")[0]
            winreg.CloseKey(key)
            return signing_key.encode() if isinstance(signing_key, str) else signing_key
        except FileNotFoundError:
            key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, reg_path)
            new_key = os.urandom(32)
            winreg.SetValueEx(key, "SigningKey", 0, winreg.REG_BINARY, new_key)
            winreg.CloseKey(key)
            return new_key

    def _dpapi_transform(self, payload: bytes, protect: bool, entropy: bytes | None = None,
                         description: str = "Roblox Chat device token") -> bytes:
        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", ctypes.wintypes.DWORD),
                        ("pbData", ctypes.POINTER(ctypes.c_byte))]

        blob_buffer = ctypes.create_string_buffer(payload)
        input_blob = DATA_BLOB(len(payload), ctypes.cast(blob_buffer, ctypes.POINTER(ctypes.c_byte)))
        entropy_buffer = ctypes.create_string_buffer(entropy) if entropy else None
        entropy_blob = DATA_BLOB(
            len(entropy), ctypes.cast(entropy_buffer, ctypes.POINTER(ctypes.c_byte))
        ) if entropy else None
        entropy_ptr = ctypes.byref(entropy_blob) if entropy_blob is not None else None
        output_blob = DATA_BLOB()
        pointer = ctypes.POINTER(DATA_BLOB)
        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        crypt32.CryptProtectData.argtypes = [pointer, ctypes.wintypes.LPCWSTR, pointer,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.wintypes.DWORD, pointer]
        crypt32.CryptProtectData.restype = ctypes.wintypes.BOOL
        crypt32.CryptUnprotectData.argtypes = [pointer, ctypes.c_void_p, pointer,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.wintypes.DWORD, pointer]
        crypt32.CryptUnprotectData.restype = ctypes.wintypes.BOOL
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        if protect:
            ok = crypt32.CryptProtectData(ctypes.byref(input_blob), description,
                entropy_ptr, None, None, 0x1, ctypes.byref(output_blob))
        else:
            ok = crypt32.CryptUnprotectData(ctypes.byref(input_blob), None, entropy_ptr, None, None,
                0x1, ctypes.byref(output_blob))
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return ctypes.string_at(output_blob.pbData, output_blob.cbData)
        finally:
            kernel32.LocalFree(output_blob.pbData)

    def _protect_device_token(self, token: str) -> str:
        encrypted = self._dpapi_transform(token.encode("utf-8"), True)
        return base64.b64encode(encrypted).decode("ascii")

    def _unprotect_device_token(self, encoded: str | None) -> str | None:
        if not encoded:
            return None
        try:
            encrypted = base64.b64decode(encoded, validate=True)
            return self._dpapi_transform(encrypted, False).decode("utf-8")
        except Exception as exc:
            print(f"Не удалось расшифровать локальный токен устройства: {safe_error_text(exc)}")
            return None

    _RESERVE_ROUTE_GRANT = b"RBXCHAT|RESERVE_ROUTE|v1|UNLOCKED"
    _RESERVE_ROUTE_ENTROPY = b"Red65.RobloxChat.ReserveRoute.Permission.v1"

    def _protect_reserve_route_grant(self) -> str:
        encrypted = self._dpapi_transform(
            self._RESERVE_ROUTE_GRANT, True,
            entropy=self._RESERVE_ROUTE_ENTROPY,
            description="Roblox Chat reserve route permission",
        )
        return base64.b64encode(encrypted).decode("ascii")

    def _has_reserve_route_permission(self) -> bool:
        encoded = self.settings.get("reserve_route_grant_dpapi") if hasattr(self, "settings") else None
        if not isinstance(encoded, str) or not encoded:
            return False
        try:
            encrypted = base64.b64decode(encoded, validate=True)
            clear = self._dpapi_transform(
                encrypted, False, entropy=self._RESERVE_ROUTE_ENTROPY
            )
            return hmac.compare_digest(clear, self._RESERVE_ROUTE_GRANT)
        except Exception:
            return False

    def _unlock_reserve_route(self) -> bool:
        try:
            marker = self._protect_reserve_route_grant()
            self.settings["reserve_route_grant_dpapi"] = marker
            self.settings.pop("reserve_route_unlocked", None)
            self.settings["use_reserve_route"] = True
            self.save_settings()
            return self._has_reserve_route_permission()
        except Exception as exc:
            print(f"Не удалось активировать резервный маршрут через DPAPI: {safe_error_text(exc)}")
            self.settings["use_reserve_route"] = False
            return False

    def _compute_signature(self, settings_dict):
        protected = {
            "name": settings_dict.get("name", ""),
            "last_changed": settings_dict.get("last_changed", 0)
        }
        if "device_token_dpapi" in settings_dict:
            protected["device_token_dpapi"] = settings_dict.get("device_token_dpapi")
            protected["user_uuid"] = settings_dict.get("user_uuid")
        elif "device_token" in settings_dict:
            protected["device_token"] = settings_dict.get("device_token")
            protected["user_uuid"] = settings_dict.get("user_uuid")
        if "reserve_route_grant_dpapi" in settings_dict:
            protected["reserve_route_grant_dpapi"] = settings_dict.get("reserve_route_grant_dpapi")
            protected["use_reserve_route"] = bool(settings_dict.get("use_reserve_route", False))
        elif "reserve_route_unlocked" in settings_dict or "use_reserve_route" in settings_dict:
            protected["reserve_route_unlocked"] = bool(settings_dict.get("reserve_route_unlocked", False))
            protected["use_reserve_route"] = bool(settings_dict.get("use_reserve_route", False))
        data = json.dumps(protected, sort_keys=True).encode()
        signing_key = self._get_or_create_signing_key()
        sig = hmac.new(signing_key, data, hashlib.sha256).hexdigest()
        return sig

    def show_settings_dialog(self):
        return self.open_settings()

    def check_updates(self):
        if not self.settings.get("auto_update", True):
            return

        try:
            route = str(getattr(self, "active_server", MAIN_SERVER_URL)).rstrip("/")
            session = getattr(self, "http_session", None)
            if session is None:
                session = requests.Session()
                token = getattr(self, "device_token", None)
                if token:
                    session.headers.update({"X-Device-Token": token})
                session.headers.update({
                    "X-Client-Version": str(self.VERSION),
                    "User-Agent": f"RobloxChat/{self.VERSION}",
                })

            candidate = get_update_candidate(str(self.VERSION), route, session)
            if candidate is None:
                return
            latest_ver = str(candidate["version"])
            download_url = str(candidate["url"])
            digest = str(candidate["digest"])
            is_critical = bool(candidate["is_critical"])

            m = QMessageBox(self)
            if is_critical:
                m.setWindowTitle(self._t("⚠️ Критическое обновление"))
                m.setText(self._t(f"Доступна обязательная версия: v{latest_ver}\n\nОбновление необходимо установить для продолжения работы."))
            else:
                m.setWindowTitle(self._t("Доступно обновление"))
                m.setText(self._t(f"Доступна новая версия: v{latest_ver}\nХотите обновиться?"))
            b_down = m.addButton(self._t("Скачать"), QMessageBox.AcceptRole)
            if is_critical:
                m.addButton(self._t("Выход"), QMessageBox.RejectRole)
            else:
                m.addButton(self._t("Пропустить"), QMessageBox.RejectRole)
            m.exec_()

            if m.clickedButton() == b_down:
                self.updater = DownloadWindow(
                    download_url, latest_ver, sys.argv[0],
                    expected_sha256=digest,
                    language=self.settings.get("language", "ru"),
                )
        except Exception as exc:
            print(f"Ошибка проверки обновлений: {safe_error_text(exc)}")

    def _populate_audio_device_combos(self):
        if not hasattr(self, "audio_input_combo") or not hasattr(self, "audio_output_combo"):
            return
        try:
            saved_in = self.audio_input_combo.currentData() if self.audio_input_combo.count() else self.settings.get("audio_input_device", "default")
            saved_out = self.audio_output_combo.currentData() if self.audio_output_combo.count() else self.settings.get("audio_output_device", "default")
        except RuntimeError:
            return
        input_items = [(self._t("Системное устройство по умолчанию"), "default")]
        output_items = [(self._t("Системное устройство по умолчанию"), "default")]
        try:
            import sounddevice as sd
            devices = sd.query_devices()
            hostapis = sd.query_hostapis()
            seen = {}
            for dev in devices:
                name = str(dev.get("name", "Устройство")).strip()
                host_index = int(dev.get("hostapi", -1))
                host_name = str(hostapis[host_index].get("name", "Audio")) if 0 <= host_index < len(hostapis) else "Audio"
                base_key = f"pa:{host_index}:{name}"
                duplicate = seen.get(base_key, 0)
                seen[base_key] = duplicate + 1
                key = f"{base_key}:{duplicate}"
                label = f"{name} ({host_name})" + (f" · {duplicate + 1}" if duplicate else "")
                if int(dev.get("max_input_channels", 0)) > 0:
                    input_items.append((label, key))
                if int(dev.get("max_output_channels", 0)) > 0:
                    output_items.append((label, key))
        except Exception as exc:
            print(f"Не удалось получить список аудиоустройств: {safe_error_text(exc)}")
        current_input = [(self.audio_input_combo.itemText(i), self.audio_input_combo.itemData(i)) for i in range(self.audio_input_combo.count())]
        current_output = [(self.audio_output_combo.itemText(i), self.audio_output_combo.itemData(i)) for i in range(self.audio_output_combo.count())]
        if current_input == input_items and current_output == output_items:
            return
        self.audio_input_combo.clear()
        self.audio_output_combo.clear()
        for label, key in input_items:
            self.audio_input_combo.addItem(label, key)
        for label, key in output_items:
            self.audio_output_combo.addItem(label, key)
        for combo, saved in ((self.audio_input_combo, saved_in), (self.audio_output_combo, saved_out)):
            idx = combo.findData(saved)
            if idx < 0 and saved not in (None, "default"):
                old_name = str(saved).casefold()
                for i in range(1, combo.count()):
                    if old_name in combo.itemText(i).casefold():
                        idx = i
                        break
            combo.setCurrentIndex(max(0, idx))

    def open_settings(self):
        if not hasattr(self, '_dialog_is_active'):
            self._dialog_is_active = False
        if self._dialog_is_active:
            return
        self._dialog_is_active = True

        can_change, days_left = self.can_change_name()
        dialog = QDialog(self)
        dialog.setWindowTitle(self._t("Настройки Red65 Chat"))
        dialog.setFixedWidth(380)
        dialog.setStyleSheet("background-color: #f0f0f0; color: black;")
        d_layout = QVBoxLayout(dialog)

        language_row = QHBoxLayout()
        language_row.addWidget(QLabel(self._t("Язык интерфейса:")))
        language_combo = QComboBox()
        language_combo.addItem("Русский", "ru")
        language_combo.addItem("English", "en")
        language_combo.setCurrentIndex(max(0, language_combo.findData(self.settings.get("language", "ru"))))
        language_row.addWidget(language_combo, 1)
        d_layout.addLayout(language_row)

        nick_info_label = QLabel(self._t(f"Ваш ник: {self.settings['name']}"))
        nick_info_label.setStyleSheet("font-size: 13px; color: black; font-weight: bold;")
        d_layout.addWidget(nick_info_label)

        new_name_input = QLineEdit()
        new_name_input.setPlaceholderText(self._t("Введите новый ник..."))
        new_name_input.setMinimumHeight(36)
        new_name_input.setStyleSheet("""
            QLineEdit {
                background: #ffffff; color: #202020;
                border: 1px solid #c9c9c9; border-radius: 9px;
                padding: 7px 10px; selection-background-color: #e2d189;
            }
            QLineEdit:hover { border: 1px solid #b49d4d; }
            QLineEdit:focus { border: 1px solid #c4a94f; }
            QLineEdit:disabled {
                background: #eeeeee; color: #888888;
                border: 1px solid #d5d5d5;
            }
        """)
        if not can_change:
            new_name_input.setDisabled(True)
            time_lbl = QLabel(self._t(f"⏳ Смена ника доступна через: {days_left} дн."))
            time_lbl.setStyleSheet("color: gray; font-size: 11px;")
            d_layout.addWidget(new_name_input)
            d_layout.addWidget(time_lbl)
        else:
            d_layout.addWidget(new_name_input)

        d_layout.addSpacing(10)

        d_layout.addWidget(QLabel(self._t("<b>🎤 Микрофон (ввод):</b>")))
        self.audio_input_combo = QComboBox()
        self.audio_input_combo.setObjectName("audioInputCombo")
        self.audio_input_combo.setEditable(False)
        self.audio_input_combo.setMinimumHeight(36)
        self.audio_input_combo.setStyleSheet("""
            QComboBox {
                background: #ffffff; color: #202020;
                border: 1px solid #c9c9c9; border-radius: 9px;
                padding: 7px 34px 7px 10px; min-height: 20px;
            }
            QComboBox:hover { border: 1px solid #b49d4d; }
            QComboBox:focus { border: 1px solid #c4a94f; }
            QComboBox::drop-down {
                subcontrol-origin: padding; subcontrol-position: top right;
                width: 28px; border: none; border-top-right-radius: 9px;
                border-bottom-right-radius: 9px;
            }
            QComboBox QAbstractItemView {
                background: #ffffff; color: #202020;
                border: 1px solid #c9c9c9; border-radius: 8px;
                selection-background-color: #e2d189; selection-color: #202020;
                outline: 0; padding: 4px;
            }
        """)
        d_layout.addWidget(self.audio_input_combo)

        d_layout.addWidget(QLabel(self._t("<b>🔊 Динамики (вывод):</b>")))
        self.audio_output_combo = QComboBox()
        self.audio_output_combo.setObjectName("audioOutputCombo")
        self.audio_output_combo.setEditable(False)
        self.audio_output_combo.setMinimumHeight(36)
        self.audio_output_combo.setStyleSheet(self.audio_input_combo.styleSheet())
        d_layout.addWidget(self.audio_output_combo)

        refresh_audio_btn = QPushButton(self._t("⟳ Обновить список устройств"))
        refresh_audio_btn.setObjectName("refreshAudioDevicesButton")
        refresh_audio_btn.setMinimumHeight(34)
        refresh_audio_btn.setCursor(Qt.PointingHandCursor)
        refresh_audio_btn.setStyleSheet("""
            QPushButton {
                background: #e7e7e7; color: #252525;
                border: 1px solid #c8c8c8; border-radius: 9px;
                padding: 7px 12px; font-weight: 600;
            }
            QPushButton:hover { background: #dedede; border-color: #b49d4d; }
            QPushButton:pressed { background: #d2d2d2; }
            QPushButton:disabled { color: #888888; background: #eeeeee; }
        """)
        refresh_audio_btn.clicked.connect(self._populate_audio_device_combos)
        d_layout.addWidget(refresh_audio_btn)
        self._populate_audio_device_combos()

        auto_upd_cb = QCheckBox(self._t("Включить автообновление"))
        auto_upd_cb.setChecked(self.settings.get("auto_update", True))
        d_layout.addWidget(auto_upd_cb)

        slash_cb = QCheckBox(self._t("Активация через slash (/)"))
        slash_cb.setChecked(self.settings.get("slash_activation", True))
        d_layout.addWidget(slash_cb)

        reserve_route_unlocked = self._has_reserve_route_permission()
        reserve_route_cb = QCheckBox(self._t("Использовать резервный маршрут соединения"))
        reserve_route_cb.setChecked(
            bool(self.settings.get("use_reserve_route", False)) if reserve_route_unlocked else False
        )
        reserve_route_cb.setEnabled(reserve_route_unlocked)
        d_layout.addWidget(reserve_route_cb)
        reserve_route_info = QLabel(
            self._t("Резервный маршрут доступен только после выбора соответствующей кнопки "
            "в окне ошибки подключения. Это ограничение помогает сохранять общий лимит "
            "резервного соединения.")
            if not reserve_route_unlocked else
            self._t("Резервный маршрут уже разрешён после ошибки подключения. Теперь его можно "
            "включать и отключать здесь.")
        )
        reserve_route_info.setWordWrap(True)
        reserve_route_info.setStyleSheet("color: #666666; font-size: 10px; padding-left: 2px;")
        d_layout.addWidget(reserve_route_info)

        d_layout.addWidget(QLabel(self._t("<b>📁 Папка для скачивания:</b>")))
        path_box = QHBoxLayout()

        current_p = self.settings.get("download_path")
        if not current_p:
            current_p = QStandardPaths.writableLocation(QStandardPaths.DownloadLocation)
        self.path_display = QLabel(current_p)
        self.path_display.setStyleSheet("font-size: 10px; color: #555;")
        btn_sel = QPushButton(self._t("Изменить"))
        btn_sel.setFixedWidth(82)
        btn_sel.setMinimumHeight(34)
        btn_sel.setCursor(Qt.PointingHandCursor)
        btn_sel.setStyleSheet("""
            QPushButton {
                background: #e7e7e7; color: #252525;
                border: 1px solid #c8c8c8; border-radius: 9px;
                padding: 6px 10px; font-weight: 600;
            }
            QPushButton:hover { background: #dedede; border-color: #b49d4d; }
            QPushButton:pressed { background: #d2d2d2; }
            QPushButton:disabled { color: #888888; background: #eeeeee; }
        """)
        btn_sel.clicked.connect(self.change_save_path)
        path_box.addWidget(self.path_display)
        path_box.addWidget(btn_sel)
        d_layout.addLayout(path_box)

        save_btn = QPushButton(self._t("Сохранить"))
        save_btn.setStyleSheet("height: 30px; background: #e2d189; color: black; font-weight: bold; border-radius: 5px;")
        d_layout.addWidget(save_btn)

        def handle_save():
            previous_language = self.settings.get("language", "ru")
            selected_language = language_combo.currentData() or "ru"
            self.settings["language"] = selected_language
            self.settings["language_selected"] = True
            self.settings["audio_input_device"] = self.audio_input_combo.currentData() or "default"
            self.settings["audio_output_device"] = self.audio_output_combo.currentData() or "default"

            self.settings["auto_update"] = auto_upd_cb.isChecked()
            self.settings["slash_activation"] = slash_cb.isChecked()

            previous_server = getattr(self, "active_server", MAIN_SERVER_URL)
            route_unlocked = self._has_reserve_route_permission()
            self.settings["use_reserve_route"] = bool(
                route_unlocked and reserve_route_cb.isChecked()
            )
            self.active_server = (
                BACKUP_SERVER_URL if self.settings["use_reserve_route"] else MAIN_SERVER_URL
            )
            if previous_server != self.active_server:
                active_ws = getattr(self, "ws", None)
                active_loop = getattr(self, "loop", None)
                if active_ws is not None and active_loop is not None and active_loop.is_running():
                    try:
                        asyncio.run_coroutine_threadsafe(active_ws.close(), active_loop)
                    except Exception as exc:
                        print(f"Не удалось перезапустить WebSocket после смены маршрута: {safe_error_text(exc)}")
                try:
                    for index in range(self.chat_layout.count()):
                        widget = self.chat_layout.itemAt(index).widget()
                        if widget is not None and hasattr(widget, "active_server"):
                            widget.active_server = self.active_server
                except Exception as exc:
                    print(f"Не удалось обновить маршруты существующих файлов: {safe_error_text(exc)}")

            name = new_name_input.text().strip()
            if name and can_change:
                self.settings["name"] = name.replace('@', '')
                self.settings["last_changed"] = time.time()

            self.save_settings()
            dialog.accept()
            if selected_language != previous_language:
                QTimer.singleShot(0, lambda lang=selected_language: self.apply_language(lang))

        save_btn.clicked.connect(handle_save)
        audio_refresh_timer = QTimer(dialog)
        audio_refresh_timer.setInterval(6000)
        audio_refresh_timer.timeout.connect(self._populate_audio_device_combos)
        audio_refresh_timer.start()
        dialog.finished.connect(audio_refresh_timer.stop)
        dialog.finished.connect(lambda: setattr(self, '_dialog_is_active', False))
        self._animate_widget_in(dialog, 190)
        dialog.exec_()
