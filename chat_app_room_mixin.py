import sys, time, threading, requests, subprocess, os, traceback, asyncio
from PyQt5.QtWidgets import (QMessageBox, QInputDialog, QDialog, QLabel,
                             QPushButton, QVBoxLayout, QHBoxLayout, QApplication)
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtCore import QTimer, QMetaObject, Qt, Q_ARG, QUrl, pyqtSlot
from .config import generate_room_key, room_code_from_key, is_valid_room_key, BACKUP_SERVER_URL

CLIENT_RELEASES_LATEST_URL = "https://github.com/ChipsMaker/Roblox-Chat/releases/latest"
from .crypto import Crypto
from .safe_errors import safe_error_text

class ChatAppRoomMixin:
    def start_flow(self):
        if not self.settings.get("language_selected", True):
            self.ask_language()
        if not self.settings.get("name"):
            if not self.ask_name():
                return
        if not getattr(self, "_device_token_persisted", True) and not getattr(self, "_dpapi_warning_shown", False):
            self._dpapi_warning_shown = True
            self.add_system_message(
                "Windows не удалось защитить токен устройства через DPAPI. Токен будет храниться только до закрытия приложения; после перезапуска может потребоваться повторно присоединиться к комнатам.",
                "#ffaa00",
            )
        self.main_menu()

    def ask_language(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Roblox Chat — Language")
        dialog.setWindowModality(Qt.ApplicationModal)
        dialog.setWindowFlags(dialog.windowFlags() | Qt.WindowStaysOnTopHint)
        dialog.setFixedWidth(340)
        dialog.setStyleSheet("""
            QDialog { background: #111319; color: #f4f4f4; border: 1px solid #8f8050; border-radius: 13px; }
            QLabel { color: #f4e7b0; background: transparent; border: none; font-size: 14px; font-weight: 600; }
            QPushButton { background: rgba(226,209,137,20); color: #f4e7b0; border: 1px solid rgba(226,209,137,120); border-radius: 8px; padding: 9px 18px; font-weight: 600; }
            QPushButton:hover { background: rgba(226,209,137,45); border-color: #e2d189; }
            QPushButton:pressed { background: rgba(226,209,137,75); }
        """)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(22, 22, 22, 20)
        layout.setSpacing(16)
        title = QLabel("Выберите язык интерфейса / Choose your interface language")
        title.setWordWrap(True)
        title.setAlignment(Qt.AlignCenter)
        layout.addWidget(title)

        buttons = QHBoxLayout()
        russian = QPushButton("Русский")
        english = QPushButton("English")
        buttons.addWidget(russian)
        buttons.addWidget(english)
        layout.addLayout(buttons)
        dialog.selected_language = None

        def choose(language):
            dialog.selected_language = language
            dialog.accept()

        russian.clicked.connect(lambda: choose("ru"))
        english.clicked.connect(lambda: choose("en"))
        dialog.raise_()
        dialog.activateWindow()
        dialog.exec_()

        language = dialog.selected_language or "ru"
        self.settings["language"] = language
        self.settings["language_selected"] = True
        self.save_settings()
        self.apply_language(language)
        return language

    def ask_name(self):
        dialog = QInputDialog(self)
        dialog.setInputMode(QInputDialog.TextInput)
        dialog.setWindowTitle(self._t("Roblox Chat"))
        dialog.setLabelText(self._t("Ваш ник Roblox (@):"))
        dialog.setWindowModality(Qt.ApplicationModal)
        dialog.setWindowFlags(dialog.windowFlags() | Qt.WindowStaysOnTopHint)
        dialog.setMinimumWidth(340)
        dialog.raise_()
        dialog.activateWindow()
        if dialog.exec_() == QDialog.Accepted:
            name = dialog.textValue().strip()
            if name:
                self.settings["name"] = name.replace('@', '')
                self.settings["last_changed"] = time.time()
                self.save_settings()
                return True
        QApplication.quit()
        return False

    def main_menu(self):
        m = QMessageBox(self)
        m.setWindowTitle(self._t("Roblox Chat"))
        m.setWindowModality(Qt.ApplicationModal)
        m.setWindowFlags(m.windowFlags() | Qt.WindowStaysOnTopHint)
        m.setText(self._t(f"Аккаунт: {self.settings['name']}\nВыберите действие:"))
        b_create = m.addButton(self._t("Создать чат"), QMessageBox.AcceptRole)
        b_join = m.addButton(self._t("Войти в чат"), QMessageBox.AcceptRole)
        m.setDefaultButton(b_create)
        m.raise_()
        m.activateWindow()
        m.exec_()
        if m.clickedButton() == b_create:
            self.create_room()
        elif m.clickedButton() == b_join:
            self.join_room_dialog()
        else:
            QApplication.quit()

    def create_room(self, room_key=None, room_code=None):
        if getattr(self, "_room_creation_in_progress", False) or getattr(self, "is_in_chat", False):
            return
        self._room_creation_in_progress = True

        room_key = room_key or generate_room_key()
        room_code = room_code or room_code_from_key(room_key)
        self._seen_join_requests.clear()
        self._pending_join_requests.clear()
        self._join_dialog_active = False

        status_msg = self.add_system_message(
            "🔄 Подключение к серверу и создание комнаты... "
            "Это может занять до 2 минут, пожалуйста, подождите.",
            "#E2D189"
        )

        def _queue_failure(message, retry_dialog=False):
            self._failed_room_credentials = (room_key, room_code)
            QMetaObject.invokeMethod(
                self, "_room_creation_failed", Qt.QueuedConnection,
                Q_ARG(object, status_msg), Q_ARG(str, message), Q_ARG(bool, retry_dialog)
            )

        def _queue_notice(message):
            QMetaObject.invokeMethod(
                self, "add_system_message", Qt.QueuedConnection,
                Q_ARG(str, message), Q_ARG(str, "#ffaa00")
            )

        def _do_create(attempt=1, delay=5):
            try:
                resp = self.session.post(
                    f"{self.active_server}/create_room",
                    params={"room_code": room_code, "creator_uuid": self.user_uuid},
                    timeout=120
                )
                resp.raise_for_status()
                QMetaObject.invokeMethod(
                    self, "_complete_room_creation", Qt.QueuedConnection,
                    Q_ARG(str, room_key), Q_ARG(str, room_code), Q_ARG(object, status_msg)
                )
            except requests.exceptions.HTTPError as exc:
                status_code = getattr(getattr(exc, "response", None), "status_code", 0)
                if status_code == 426:
                    minimum_version = "1.1.0"
                    update_url = CLIENT_RELEASES_LATEST_URL
                    try:
                        payload = exc.response.json() if exc.response is not None else {}
                        candidate_version = str(payload.get("minimum_version") or minimum_version)
                        if re.fullmatch(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)", candidate_version):
                            minimum_version = candidate_version
                        candidate_url = payload.get("manual_update_url")
                        if candidate_url == CLIENT_RELEASES_LATEST_URL:
                            update_url = candidate_url
                    except Exception:
                        pass
                    message = (
                        self._t("⚠️ Ваша версия Roblox Chat устарела. Вышла новая критическая версия.\n")
                        + self._t("Требуется версия ") + minimum_version + self._t(" или новее.\n\n")
                        + self._t("Перейдите на страницу последних релизов и скачайте последнюю версию:\n")
                        + update_url
                    )
                    self._failed_room_credentials = None
                    QMetaObject.invokeMethod(
                        self, "_room_creation_update_required", Qt.QueuedConnection,
                        Q_ARG(object, status_msg), Q_ARG(str, message), Q_ARG(str, update_url)
                    )
                elif status_code == 429 and attempt < 3:
                    wait = 60
                    _queue_notice(f"⚠️ Сервер перегружен (429). Повтор через {wait} сек...")
                    threading.Timer(wait, lambda: _do_create(attempt + 1, 5)).start()
                elif status_code != 429 and attempt < 5:
                    next_delay = min(max(delay * 2, 5), 40)
                    _queue_notice(f"⚠️ Ошибка {status_code or 'HTTP'}. Повтор через {next_delay} сек...")
                    threading.Timer(next_delay, lambda: _do_create(attempt + 1, next_delay)).start()
                else:
                    _queue_failure(
                        f"❌ Ошибка создания комнаты: {safe_error_text(exc)}",
                        retry_dialog=(status_code == 429)
                    )
            except requests.exceptions.RequestException as exc:
                print(f"[CREATE] Network failure ({type(exc).__name__}): {safe_error_text(exc)}")
                if attempt < 5:
                    next_delay = min(max(delay * 2, 5), 40)
                    _queue_notice(f"⚠️ Ошибка соединения ({type(exc).__name__}). Повтор через {next_delay} сек...")
                    threading.Timer(next_delay, lambda: _do_create(attempt + 1, next_delay)).start()
                else:
                    _queue_failure(f"❌ Ошибка сети ({type(exc).__name__}): {safe_error_text(exc)}")
            except Exception as exc:
                print(safe_error_text(traceback.format_exc(), fallback="Внутренняя ошибка создания комнаты."))
                if attempt < 5:
                    next_delay = min(max(delay * 2, 5), 40)
                    _queue_notice(f"⚠️ Внутренняя ошибка. Повтор через {next_delay} сек...")
                    threading.Timer(next_delay, lambda: _do_create(attempt + 1, next_delay)).start()
                else:
                    _queue_failure(f"❌ Внутренняя ошибка: {safe_error_text(exc)}")

        QTimer.singleShot(0, lambda: threading.Thread(target=_do_create, daemon=True).start())

    @pyqtSlot(str, str, object)
    def _complete_room_creation(self, room_key, room_code, status_msg):
        self.room_key = room_key
        self.room_code = room_code
        self.crypto = Crypto(room_key)
        self.is_creator = True
        self.is_in_chat = True
        self._update_status_message(status_msg, f"✅ Комната создана. Код: {room_key}", "#4CAF50")
        self._room_creation_in_progress = False
        self._failed_room_credentials = None
        if not getattr(self, "websocket_running", False):
            self.websocket_running = True
            self.loop = asyncio.new_event_loop()
            threading.Thread(target=self._run_websocket, daemon=True, name="RobloxChat-WebSocket").start()

    @pyqtSlot(object, str, str)
    def _room_creation_update_required(self, status_msg, message, update_url):
        self._room_creation_in_progress = False
        self._failed_room_credentials = None
        self._update_status_message(status_msg, message, "#ffb84d")

        safe_url = update_url if update_url == CLIENT_RELEASES_LATEST_URL else CLIENT_RELEASES_LATEST_URL
        dialog = QMessageBox(self)
        dialog.setWindowTitle(self._t("Требуется критическое обновление"))
        dialog.setIcon(QMessageBox.Warning)
        dialog.setText(message)
        dialog.setInformativeText(self._t("Продолжить работу с этой версией нельзя. После скачивания установите обновление и запустите Roblox Chat снова."))
        open_button = dialog.addButton(self._t("Открыть страницу релизов и выйти"), QMessageBox.AcceptRole)
        exit_button = dialog.addButton(self._t("Выход"), QMessageBox.RejectRole)
        dialog.setDefaultButton(open_button)
        dialog.setWindowModality(Qt.ApplicationModal)
        dialog.exec_()
        if dialog.clickedButton() == open_button:
            QDesktopServices.openUrl(QUrl(safe_url))
        self.quit_app()

    @pyqtSlot(object, str, bool)
    def _room_creation_failed(self, status_msg, message, retry_dialog=False):
        self._room_creation_in_progress = False
        self._update_status_message(status_msg, message, "#ff5c5c")
        if retry_dialog:
            QTimer.singleShot(0, self._show_retry_dialog)
        else:
            QTimer.singleShot(0, self._show_restart_dialog)

    @pyqtSlot(object, str, str)
    def _update_status_message(self, label, new_text, color):
        if label and not label.isHidden():
            label._rbx_i18n_source = new_text
            label.setText(self._t(new_text))
            label.setStyleSheet(f"color: {color}; font-style: italic; font-size: 12px;")

    @pyqtSlot()
    def _show_restart_dialog(self):
        msg = QMessageBox(self)
        msg.setWindowTitle(self._t("Не удалось создать комнату"))
        msg.setText(self._t(
            "Не удалось установить соединение после нескольких попыток.\n"
            "Можно повторить попытку или включить резервный маршрут соединения."
        ))
        retry_btn = msg.addButton(self._t("Повторить"), QMessageBox.AcceptRole)
        reserve_btn = None
        if self.active_server != BACKUP_SERVER_URL:
            reserve_btn = msg.addButton(self._t("Включить резервный маршрут"), QMessageBox.ActionRole)
        close_btn = msg.addButton(self._t("Закрыть"), QMessageBox.RejectRole)
        msg.setDefaultButton(retry_btn)
        msg.exec_()
        clicked = msg.clickedButton()
        credentials = getattr(self, "_failed_room_credentials", None)
        if clicked == retry_btn:
            self.create_room(*(credentials or (None, None)))
        elif reserve_btn is not None and clicked == reserve_btn:
            if self._unlock_reserve_route():
                self.active_server = BACKUP_SERVER_URL
                self.create_room(*(credentials or (None, None)))
            else:
                QMessageBox.warning(
                    self,
                    self._t("Резервный маршрут недоступен"),
                    self._t("Windows не удалось создать защищённое разрешение DPAPI. "
                    "Резервный маршрут оставлен заблокированным."),
                )
        elif clicked == close_btn or clicked is None:
            self.quit_app()

    @pyqtSlot()
    def _show_retry_dialog(self):
        msg = QMessageBox(self)
        msg.setWindowTitle(self._t("Ошибка создания комнаты"))
        msg.setText(self._t("Не удалось создать комнату: сервер временно недоступен.\nПопробуйте повторить подключение."))
        retry_btn = msg.addButton(self._t("Повторить"), QMessageBox.AcceptRole)
        msg.addButton(self._t("Выход"), QMessageBox.RejectRole)
        msg.exec_()
        if msg.clickedButton() == retry_btn:
            credentials = getattr(self, "_failed_room_credentials", None)
            self.create_room(*(credentials or (None, None)))
        else:
            self.quit_app()

    def clear_chat(self):
        while self.chat_layout.count():
            item = self.chat_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()

    
    def join_room_dialog(self):
        while True:
            code, ok = QInputDialog.getText(self, self._t("Вход в чат"), self._t("Введите код комнаты:"))
            if not ok:
                self.main_menu()
                return

            raw_key = "".join(str(code or "").split())
            if not is_valid_room_key(raw_key):
                QMessageBox.warning(
                    self, self._t("Ошибка"),
                    self._t("Неверный формат кода комнаты. Допустимо 12 или 22 символа.")
                )
                continue
            break

        room_code = room_code_from_key(raw_key)
        self._start_join_request(raw_key, room_code, attempt=1)

    def _start_join_request(self, raw_key, room_code, attempt=1):

        def run():
            try:
                response = self.session.post(
                    f"{self.active_server}/join_request",
                    params={
                        "room_code": room_code,
                        "user_uuid": self.user_uuid,
                        "username": self.settings["name"],
                    },
                    timeout=60,
                )

                status = response.status_code

                if status == 429:
                    QMetaObject.invokeMethod(
                        self,
                        "_join_room_request_error",
                        Qt.QueuedConnection,
                        Q_ARG(str, "Сервер ограничил частоту запросов (429). Попробуйте позже."),
                    )
                    return

                if status == 200:
                    QMetaObject.invokeMethod(
                        self,
                        "_join_room_request_succeeded",
                        Qt.QueuedConnection,
                        Q_ARG(str, raw_key),
                        Q_ARG(str, room_code),
                    )
                    return

                if status >= 500:
                    if attempt < 5:
                        delay = (2, 4, 8, 12)[attempt - 1]
                        threading.Timer(
                            delay,
                            lambda: self._start_join_request(
                                raw_key, room_code, attempt + 1
                            ),
                        ).start()
                    else:
                        QMetaObject.invokeMethod(
                            self,
                            "_join_room_connection_failed",
                            Qt.QueuedConnection,
                            Q_ARG(str, raw_key),
                            Q_ARG(str, room_code),
                            Q_ARG(str, f"Сервер вернул HTTP {status} после нескольких попыток."),
                        )
                    return

                QMetaObject.invokeMethod(
                    self,
                    "_join_room_request_error",
                    Qt.QueuedConnection,
                    Q_ARG(str, f"Вход отклонён (код {status})."),
                )

            except requests.exceptions.RequestException as exc:
                if attempt < 5:
                    delay = (2, 4, 8, 12)[attempt - 1]
                    threading.Timer(
                        delay,
                        lambda: self._start_join_request(
                            raw_key, room_code, attempt + 1
                        ),
                    ).start()
                else:
                    QMetaObject.invokeMethod(
                        self,
                        "_join_room_connection_failed",
                        Qt.QueuedConnection,
                        Q_ARG(str, raw_key),
                        Q_ARG(str, room_code),
                        Q_ARG(str, "Не удалось подключиться после нескольких попыток. Проверьте соединение и попробуйте снова."),
                    )

            except Exception as exc:
                QMetaObject.invokeMethod(
                    self,
                    "_join_room_request_error",
                    Qt.QueuedConnection,
                    Q_ARG(str, f"Ошибка входа: {safe_error_text(exc)}"),
                )

        threading.Thread(
            target=run,
            daemon=True,
            name="RobloxChat-Join",
        ).start()

    @pyqtSlot(str, str)
    def _join_room_request_succeeded(self, raw_key, room_code):
        self.room_key = raw_key
        self.room_code = room_code
        self.crypto = Crypto(self.room_key)
        self.is_creator = False
        self.add_system_message(
            "✅ Запрос на вступление отправлен. Ожидайте одобрения создателя."
        )

    @pyqtSlot(str)
    def _join_room_request_error(self, message):
        QMessageBox.warning(self, self._t("Ошибка входа"), self._t(message))

    @pyqtSlot(str, str, str)
    def _join_room_connection_failed(self, raw_key, room_code, error_text):
        msg = QMessageBox(self)
        msg.setWindowTitle(self._t("Не удалось подключиться"))
        msg.setText(self._t(
            error_text
            + "\n\nМожно повторить попытку или включить резервный маршрут соединения."
        ))

        retry_btn = msg.addButton(self._t("Повторить"), QMessageBox.AcceptRole)
        reserve_btn = None

        if self.active_server != BACKUP_SERVER_URL:
            reserve_btn = msg.addButton(
                self._t("Включить резервный маршрут"),
                QMessageBox.ActionRole,
            )

        close_btn = msg.addButton(self._t("Закрыть"), QMessageBox.RejectRole)
        msg.setDefaultButton(retry_btn)
        msg.exec_()

        clicked = msg.clickedButton()

        if clicked == retry_btn:
            self._start_join_request(raw_key, room_code, attempt=1)

        elif reserve_btn is not None and clicked == reserve_btn:
            if self._unlock_reserve_route():
                self.active_server = BACKUP_SERVER_URL
                self._start_join_request(raw_key, room_code, attempt=1)
            else:
                QMessageBox.warning(
                    self,
                    self._t("Резервный маршрут недоступен"),
                    self._t("Windows не удалось создать защищённое разрешение DPAPI. "
                    "Резервный маршрут оставлен заблокированным."),
                )

        elif clicked == close_btn or clicked is None:
            self.main_menu()


    def on_join_request(self, uid, name):
        if not self.is_creator:
            return
        if uid in self._seen_join_requests:
            return
        self._seen_join_requests.add(uid)

        if self._join_dialog_active:
            self._pending_join_requests.append((uid, name))
            return

        self._show_join_request_dialog(uid, name)

    def _show_join_request_dialog(self, uid, name):
        self._join_dialog_active = True
        msg = QMessageBox(self)
        msg.setWindowTitle(self._t("Запрос на вступление"))
        msg.setText(self._t(f"Пользователь '{name}' хочет присоединиться к комнате."))
        accept_btn = msg.addButton(self._t("Принять"), QMessageBox.AcceptRole)
        reject_btn = msg.addButton(self._t("Отклонить"), QMessageBox.RejectRole)
        msg.exec_()

        if msg.clickedButton() == accept_btn:
            try:
                resp = self.session.post(f"{self.active_server}/approve_user",
                            params={"room_code": self.room_code, "user_uuid": uid, "admin_uuid": self.user_uuid},
                            timeout=3)
                resp.raise_for_status()
                QMessageBox.information(self, self._t("Готово"), self._t(f"Пользователь {name} принят."))
            except Exception as e:
                QMessageBox.warning(self, self._t("Ошибка"), self._t(f"Не удалось одобрить: {safe_error_text(e)}"))
        else:
            try:
                resp = self.session.post(f"{self.active_server}/reject_user",
                            params={"room_code": self.room_code, "user_uuid": uid, "admin_uuid": self.user_uuid},
                            timeout=3)
                resp.raise_for_status()
            except Exception as e:
                print(f"Не удалось отклонить запрос: {safe_error_text(e)}")

        self._join_dialog_active = False
        if self._pending_join_requests:
            next_uid, next_name = self._pending_join_requests.pop(0)
            self._show_join_request_dialog(next_uid, next_name)

    def on_access_approved(self):
        if not self.is_in_chat:
            self.is_in_chat = True
            self.add_system_message("Доступ подтвержден!", color="#4CAF50")
            threading.Thread(target=self.load_history, daemon=True).start()
            if not getattr(self, 'websocket_running', False):
                self.websocket_running = True
                self.loop = asyncio.new_event_loop()
                threading.Thread(target=self._run_websocket, daemon=True, name="RobloxChat-WebSocket").start()

    def load_history(self):
        try:
            response = self.session.get(
                f"{self.active_server}/history",
                params={"room_code": self.room_code, "user_uuid": self.user_uuid, "after_time": 0.0},
                timeout=10,
            )
            response.raise_for_status()
            history = response.json().get("messages", [])
            if not isinstance(history, list):
                history = []
            QMetaObject.invokeMethod(
                self, "_apply_history_batch", Qt.QueuedConnection,
                Q_ARG(object, history),
            )
        except Exception as exc:
            print(f"Ошибка загрузки истории: {safe_error_text(exc)}")
            QMetaObject.invokeMethod(
                self, "add_system_message", Qt.QueuedConnection,
                Q_ARG(str, "⚠️ Не удалось загрузить историю сообщений"),
                Q_ARG(str, "#ffaa00"),
            )

    @pyqtSlot(object)
    def _apply_history_batch(self, messages):
        if not messages:
            return
        self._history_batch_messages = messages
        self._history_batch_index = 0
        self._history_loading = True
        self._process_history_chunk()

    def _process_history_chunk(self):
        messages = getattr(self, "_history_batch_messages", None)
        if not messages:
            self._history_loading = False
            return
        start = self._history_batch_index
        end = min(start + 60, len(messages))
        self._history_batch_index = end
        try:
            self.on_new_messages(messages[start:end])
        except Exception as exc:
            print(f"Ошибка отображения истории: {safe_error_text(exc)}")
        if end < len(messages):
            QTimer.singleShot(0, self._process_history_chunk)
        else:
            self._history_loading = False
            self._history_batch_messages = None
            self.scroll_chat_to_bottom()

