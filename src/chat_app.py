import sys
import os
import uuid
import threading
import asyncio
import json
import traceback
from PyQt5.QtWidgets import QWidget, QApplication, QSystemTrayIcon, QMenu, QMessageBox, QGraphicsOpacityEffect
from PyQt5.QtCore import QTimer, pyqtSignal, Qt, pyqtSlot, QMetaObject, Q_ARG, QPropertyAnimation, QEasingCurve
from .config import MAIN_SERVER_URL, BACKUP_SERVER_URL, SERVERS_DATA, SERVER_URLS, VERSION, GITHUB_REPO, version_key
from .network_worker import SyncPoller
from .download_window import DownloadWindow, normalize_release_digest
from .release_updates import get_update_candidate
import src.resources_rc
from .localization import translate_text
from .safe_errors import safe_error_text
from .secure_http import SameOriginSession
from .secure_websocket import NoRedirectWebSocketConnect

from .chat_app_ui_mixin import ChatAppUIMixin
from .chat_app_events_mixin import ChatAppEventsMixin
from .chat_app_server_mixin import ChatAppServerMixin
from .chat_app_room_mixin import ChatAppRoomMixin
from .chat_app_settings_mixin import ChatAppSettingsMixin
from .chat_app_helpers_mixin import ChatAppHelpersMixin
from .chat_app_dm_mixin import ChatAppDMMixin
from .chat_app_call_mixin import ChatAppCallMixin


class ChatApp(QWidget,
              ChatAppRoomMixin,
              ChatAppUIMixin,
              ChatAppEventsMixin,
              ChatAppServerMixin,
              ChatAppSettingsMixin,
              ChatAppHelpersMixin,
              ChatAppDMMixin,
              ChatAppCallMixin):

    request_focus_signal = pyqtSignal()
    ping_updated_signal = pyqtSignal()
    incoming_call_signal = pyqtSignal(str)
    call_rejected_signal = pyqtSignal(str)
    call_joined_signal = pyqtSignal(str)
    call_left_signal = pyqtSignal(str)
    remote_call_end_signal = pyqtSignal()
    update_check_finished_signal = pyqtSignal(bool)

    VERSION = VERSION
    SERVER_URLS = SERVER_URLS
    GITHUB_REPO = GITHUB_REPO

    def _t(self, text):
        return translate_text(text, getattr(self, "settings", {}).get("language", "ru"))

    def _localize_standard_dialog_button(self, button):
        try:
            source = button.text().replace("&", "").strip()
            labels = {
                "OK": ("ОК", "OK"), "ОК": ("ОК", "OK"),
                "Cancel": ("Отмена", "Cancel"), "Отмена": ("Отмена", "Cancel"),
                "Yes": ("Да", "Yes"), "Да": ("Да", "Yes"),
                "No": ("Нет", "No"), "Нет": ("Нет", "No"),
                "Close": ("Закрыть", "Close"), "Закрыть": ("Закрыть", "Close"),
                "Open": ("Открыть", "Open"), "Открыть": ("Открыть", "Open"),
                "Save": ("Сохранить", "Save"), "Сохранить": ("Сохранить", "Save"),
                "Apply": ("Применить", "Apply"), "Применить": ("Применить", "Apply"),
                "Retry": ("Повторить", "Retry"), "Повторить": ("Повторить", "Retry"),
                "Discard": ("Не сохранять", "Discard"), "Don't Save": ("Не сохранять", "Don't Save"),
                "Help": ("Справка", "Help"), "Справка": ("Справка", "Help"),
            }
            target = labels.get(source)
            if target:
                language = getattr(self, "settings", {}).get("language", "ru")
                button.setText(target[1] if language == "en" else target[0])
        except RuntimeError:
            pass

    def apply_language(self, language):
        language = "en" if str(language).lower().startswith("en") else "ru"
        self.settings["language"] = language
        self.settings["language_selected"] = True
        self.save_settings()

        for widget, source in (
            (getattr(self, "admin_btn", None), "Участники комнаты"),
            (getattr(self, "call_btn", None), "Звонок"),
            (getattr(self, "sett_btn", None), "Настройки"),
            (getattr(self, "minimize_btn", None), "Свернуть в трей"),
            (getattr(self, "close_btn", None), "Закрыть Roblox Chat"),
            (getattr(self, "attach_btn", None), "Прикрепить файлы"),
            (getattr(self, "emoji_btn", None), "Эмодзи"),
            (getattr(self, "send_btn", None), "Отправить сообщение"),
        ):
            if widget is None:
                continue
            try:
                widget.setToolTip(self._t(source))
            except RuntimeError:
                pass
        try:
            if getattr(self, "current_dm_target", None):
                dm_name = getattr(self, "_dm_user_name", "")
                self.input_field.setPlaceholderText(self._t(f"Личное сообщение для {dm_name}..."))
            else:
                self.input_field.setPlaceholderText(self._t("Нажмите для ввода..."))

            input_field = getattr(self, "input_field", None)
            if input_field is not None:
                input_field.setToolTip(
                    self._t("Shift+Enter — новая строка · Enter — отправить · максимум 2000 символов")
                )
            input_count_label = getattr(self, "input_count_label", None)
            if input_count_label is not None:
                input_count_label.setToolTip(self._t("Количество символов в сообщении"))

            typing_users = getattr(self, "_typing_users", None)
            if typing_users is not None:
                self.update_typing_label(typing_users)
            drag_overlay = getattr(self, "drag_overlay", None)
            if drag_overlay is not None:
                drag_overlay.update()
        except RuntimeError:
            pass

        try:
            for index in range(self.chat_layout.count()):
                widget = self.chat_layout.itemAt(index).widget()
                if widget is None:
                    continue
                source = getattr(widget, "_rbx_i18n_source", None)
                if source is not None:
                    widget.setText(self._t(source))
                setter = getattr(widget, "set_language", None)
                if callable(setter):
                    setter(language)
        except RuntimeError:
            pass

        call_window = getattr(self, "call_window", None)
        if call_window is not None and hasattr(call_window, "set_language"):
            call_window.set_language(language)
        updater = getattr(self, "updater", None)
        if updater is not None and hasattr(updater, "set_language"):
            updater.set_language(language)

        if getattr(self, "tray_icon", None) is not None:
            menu = QMenu()
            show_action = menu.addAction(self._t("Показать"))
            show_action.triggered.connect(self.restore_from_tray)
            quit_action = menu.addAction(self._t("Выход"))
            quit_action.triggered.connect(self.quit_app)
            self.tray_icon.setContextMenu(menu)

    @property
    def active_server(self):
        settings = getattr(self, "settings", {})
        checker = getattr(self, "_has_reserve_route_permission", None)
        if (settings.get("use_reserve_route", False) and callable(checker)
                and checker()):
            return BACKUP_SERVER_URL
        return MAIN_SERVER_URL

    @active_server.setter
    def active_server(self, value):
        self._active_server_hint = value

    def __init__(self):
        super().__init__()
        self.update_check_finished_signal.connect(self._handle_update_check_finished)
        self.session = SameOriginSession()
        self.http_session = SameOriginSession()
        from requests.adapters import HTTPAdapter
        from urllib3.util.retry import Retry
        pool_retry = Retry(
            total=2, connect=2, read=1, status=1, backoff_factor=0.25,
            status_forcelist=(502, 503, 504),
            allowed_methods=frozenset({"GET", "HEAD", "OPTIONS"}),
            respect_retry_after_header=True,
        )
        for client_session in (self.session, self.http_session):
            adapter = HTTPAdapter(pool_connections=4, pool_maxsize=12, max_retries=pool_retry)
            client_session.mount("https://", adapter)
            client_session.headers.update({"Connection": "keep-alive"})
        self.setAcceptDrops(True)
        self.attached_files = []
        self.current_dm_target = None
        self.oldPos = None

        self.cached_room_users = None
        self.last_room_users_fetch = 0
        self.is_fetching_room_users = False

        self.server_pings = {url: "---" for url in SERVER_URLS}
        self.server_status = {url: False for url in SERVER_URLS}

        self.room_key = None
        self.room_code = None
        self.is_in_chat = False

        self.settings_path = os.path.join(os.getenv('APPDATA'), 'RBX_Chat_v2', 'settings.json')
        os.makedirs(os.path.dirname(self.settings_path), exist_ok=True)
        self.load_settings()
        legacy_token = self.settings.pop("device_token", None)
        protected_token = self.settings.get("device_token_dpapi")
        restored_token = self._unprotect_device_token(protected_token) if protected_token else None
        if not isinstance(restored_token, str) or len(restored_token) < 40:
            restored_token = legacy_token if isinstance(legacy_token, str) and len(legacy_token) >= 40 else None
        self._device_identity_restored = restored_token is not None
        if restored_token is not None:
            self.device_token = restored_token
        else:
            import secrets
            self.device_token = secrets.token_urlsafe(32)

        self._device_token_persisted = False
        try:
            self.settings["device_token_dpapi"] = self._protect_device_token(self.device_token)
            self.settings.pop("device_token", None)
            self._device_token_persisted = True
        except Exception as exc:
            print(f"DPAPI unavailable; device token will remain in memory only: {safe_error_text(exc)}")
            self.settings.pop("device_token", None)
            self.settings.pop("device_token_dpapi", None)
        if not self._device_identity_restored:
            self.settings.pop("user_uuid", None)
        self.save_settings()
        self.session.headers.update({"X-Device-Token": self.device_token, "X-Client-Version": str(self.VERSION), "User-Agent": f"RobloxChat/{self.VERSION}"})
        self.http_session.headers.update({"X-Device-Token": self.device_token, "X-Client-Version": str(self.VERSION), "User-Agent": f"RobloxChat/{self.VERSION}"})

        self._dialog_is_active = False

        self.active_server = self.active_server
        self.auto_server_mode = False

        stored_uuid = self.settings.get("user_uuid") if self._device_identity_restored else None
        try:
            self.user_uuid = str(uuid.UUID(stored_uuid)) if stored_uuid else str(uuid.uuid4())
        except (ValueError, TypeError, AttributeError):
            self.user_uuid = str(uuid.uuid4())
        if self._device_token_persisted:
            if self.settings.get("user_uuid") != self.user_uuid:
                self.settings["user_uuid"] = self.user_uuid
                self.save_settings()
        else:
            self.settings.pop("user_uuid", None)
            self.save_settings()
        self.last_sync = 0.0
        self.crypto = None
        self.pending_tasks = []

        self._startup_update_gate_active = True
        self._update_gate_release_pending = False

        self.init_ui()
        self.show()
        self.show_update_check_overlay()

        self.check_updates()

        self.server_search_complete = True
        self.server_search_in_progress = False

        self.poller = SyncPoller(self)
        self.poller.new_messages.connect(self.on_new_messages)
        self.poller.join_request.connect(self.on_join_request)
        self.poller.access_approved.connect(self.on_access_approved)
        self.poller.typing_updated.connect(self.update_typing_label)
        self.poller.access_revoked.connect(self.on_access_revoked)
        self.poller.start()

        self.init_call_system()

        self.is_creator = False
        self._seen_join_requests = set()
        self._pending_join_requests = []
        self._join_dialog_active = False

        self.ping_updated_signal.connect(self.actual_ui_ping_update)

        self.tray_icon = None
        self.create_tray_icon()

        self.call_ringtone = None
        self.call_timer = None

        self.ws = None
        self.loop = asyncio.new_event_loop()

    @pyqtSlot()
    def on_access_revoked(self):
        if not self.room_code:
            return
        if self.is_in_chat:
            self.add_system_message("⛔ Доступ к комнате отозван. Возвращаемся в главное меню.", "#ff5c5c")
        else:
            self.add_system_message("⚠️ Эта комната использует старую авторизацию или больше недоступна. Создайте новую комнату либо запросите новый код.", "#ffb74d")
        self.leave_room()

    @pyqtSlot()
    def on_connection_lost(self):
        self.add_system_message("⚠️ Потеря соединения с сервером. Переподключение...", "#ffaa00")
        threading.Thread(target=self.rejoin_room, daemon=True).start()

    def rejoin_room(self):
        if not self.room_code:
            return
        try:
            resp = self.session.get(f"{self.active_server}/check_access", params={"room_code": self.room_code, "user_uuid": self.user_uuid}, timeout=5)
            if resp.json().get('status') == 'approved':
                self.add_system_message("✅ Переподключено к серверу", "#4CAF50")
                return
        except Exception as exc:
            print(f"Reconnect failed: {exc}")
        self.add_system_message("❌ Не удалось переподключиться. Попробуйте выйти и зайти заново.", "#ff5c5c")

    def reconnect_to_room_on_new_server(self, new_server_url):
        self.active_server = self.active_server

    """ def _start_background_services(self):
        # Запускает фоновые задачи без блокировки главного потока.
        # Запускаем мониторинг серверов в отдельном потоке
        threading.Thread(target=self.server_monitor_loop, daemon=True).start()
        # Выбор лучшего сервера – тоже в потоке, без join
        threading.Thread(target=self._async_find_best_server, daemon=True).start() """

    def _run_websocket(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self._websocket_loop())

    async def _websocket_loop(self):
        while getattr(self, "websocket_running", False) and self.room_code:
            uri = f"{self.active_server.replace('https', 'wss', 1)}/ws/{self.room_code}/{self.user_uuid}"
            current_ws = None
            try:
                import inspect
                header_option = (
                    "additional_headers"
                    if "additional_headers" in inspect.signature(NoRedirectWebSocketConnect).parameters
                    else "extra_headers"
                )
                connect_options = {
                    header_option: {
                        "X-Device-Token": self.device_token,
                        "X-Client-Version": str(self.VERSION),
                        "User-Agent": f"RobloxChat/{self.VERSION}",
                    }
                }
                async with NoRedirectWebSocketConnect(
                    uri, ping_interval=20, ping_timeout=20, close_timeout=5,
                    **connect_options,
                ) as ws:
                    current_ws = ws
                    self.ws = ws
                    async for msg in ws:
                        await self._handle_ws_message(json.loads(msg))
            except asyncio.CancelledError:
                raise
            except Exception as e:
                if getattr(self, "websocket_running", False) and self.room_code:
                    print(f"WebSocket error: {e}")
            finally:
                if self.ws is current_ws:
                    self.ws = None
            if getattr(self, "websocket_running", False) and self.room_code:
                await asyncio.sleep(3)

    async def _handle_ws_message(self, data):
        msg_type = data.get("type")
        if msg_type == "call_start":
            initiator = data.get("initiator")
            if initiator and initiator != self.user_uuid and not self.call_manager:
                self.incoming_call_signal.emit(initiator)
        elif msg_type == "call_offer":
            if self.call_manager and data.get("sdp"):
                await self.call_manager.handle_offer(data["sdp"], data.get("from"))
        elif msg_type == "call_answer":
            if self.call_manager:
                await self.call_manager.handle_answer(data["sdp"])
        elif msg_type == "call_rejected":
            self.call_rejected_signal.emit(data.get("user") or "")
        elif msg_type == "call_joined":
            peer_uuid = data.get("user")
            if peer_uuid:
                self.call_joined_signal.emit(peer_uuid)
        elif msg_type == "call_left":
            peer_uuid = data.get("user")
            if peer_uuid:
                self.call_left_signal.emit(peer_uuid)
        elif msg_type == "call_end":
            self.remote_call_end_signal.emit()
        elif msg_type == "call_mute" or msg_type == "call_unmute":
            user = data.get("user")
            muted = (msg_type == "call_mute")
            if self.call_manager:
                self.call_manager.mute_state_changed.emit(user, muted)
        elif msg_type == "call_control":
            target = data.get("target")
            action = data.get("action")
            if target == self.user_uuid and self.call_manager:
                if action == "mute":
                    self.call_manager.set_mute(True)
                elif action == "unmute":
                    self.call_manager.set_mute(False)

    def send_delivery_ack(self, msg_time):
        try:
            self.session.post(f"{self.active_server}/delivery_ack", params={
                "room_code": self.room_code,
                "user_uuid": self.user_uuid,
                "message_time": msg_time
            }, timeout=5)
        except:
            pass

    def _async_find_best_server(self):
        try:
            self.find_best_server()
        except Exception as e:
            print(f"Ошибка поиска сервера: {e}")
        finally:
            self.server_search_complete = True
            self.server_search_in_progress = False

    def create_tray_icon(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        from PyQt5.QtGui import QIcon
        icon = QIcon(':/forBuild/new_icon.png')
        self.tray_icon = QSystemTrayIcon(icon, self)
        self.tray_icon.setToolTip("Red65 Chat")
        self.tray_icon.activated.connect(self.on_tray_icon_activated)

        menu = QMenu()
        show_action = menu.addAction(self._t("Показать"))
        show_action.triggered.connect(self.restore_from_tray)
        quit_action = menu.addAction(self._t("Выход"))
        quit_action.triggered.connect(self.quit_app)
        self.tray_icon.setContextMenu(menu)

    def on_tray_icon_activated(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self.restore_from_tray()

    def minimize_to_tray(self):
        if self.tray_icon:
            self.tray_icon.show()
        self.hide()

    def restore_from_tray(self):
        self.show()
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized | Qt.WindowActive)
        self.raise_()
        self.activateWindow()
        QTimer.singleShot(100, self.input_field.setFocus)

    def show_notification(self, title, message):
        try:
            from windows_toasts import Toast, WindowsToaster
            toaster = WindowsToaster('Red65 Chat')
            new_toast = Toast()
            new_toast.text_fields = [f"{title}: {message}"]
            toaster.show_toast(new_toast)
        except Exception as e:
            print(f"Toast error: {e}")

    def on_join_request(self, uid, name):
        return ChatAppRoomMixin.on_join_request(self, uid, name)

    def on_access_approved(self):
        return ChatAppRoomMixin.on_access_approved(self)

    def on_new_messages(self, messages):
        return ChatAppEventsMixin.on_new_messages(self, messages)

    def update_typing_label(self, users):
        return ChatAppHelpersMixin.update_typing_label(self, users)


    def closeEvent(self, event):
        if getattr(self, "_startup_update_gate_active", False):
            event.ignore()
            return
        QWidget.closeEvent(self, event)

    def check_updates(self):
        if getattr(self, "_update_dialog_active", False):
            return
        self._update_dialog_active = True
        if not getattr(self, "_startup_update_gate_active", False):
            self._startup_update_gate_active = True
            self.show_update_check_overlay()

        def async_check():
            try:
                route = str(getattr(self, "active_server", MAIN_SERVER_URL)).rstrip("/")
                session = getattr(self, "http_session", None)
                if session is None:
                    session = SameOriginSession()
                    token = getattr(self, "device_token", None)
                    if token:
                        session.headers.update({"X-Device-Token": token})
                    session.headers.update({
                        "X-Client-Version": str(self.VERSION),
                        "User-Agent": f"RobloxChat/{self.VERSION}",
                    })

                candidate = get_update_candidate(str(self.VERSION), route, session)
                if candidate is None:
                    self._finish_update_check_and_start_flow(False)
                    return

                QMetaObject.invokeMethod(
                    self, "show_update_dialog", Qt.QueuedConnection,
                    Q_ARG(str, str(candidate["version"])),
                    Q_ARG(str, str(candidate["url"])),
                    Q_ARG(bool, bool(candidate["is_critical"])),
                    Q_ARG(str, str(candidate["digest"])),
                )
            except Exception as exc:
                print(f"Ошибка проверки обновлений: {safe_error_text(exc)}")
                self._finish_update_check_and_start_flow(True)

        threading.Thread(target=async_check, name="RobloxChat-UpdateCheck", daemon=True).start()

    def _finish_update_check_and_start_flow(self, check_failed=False):
        self.update_check_finished_signal.emit(bool(check_failed))

    @pyqtSlot(bool)
    def _handle_update_check_finished(self, check_failed=False):
        self._update_dialog_active = False
        if check_failed and getattr(self, "_update_check_subtitle", None) is not None:
            self._update_check_subtitle.setText(self._t("Не удалось проверить обновления. Продолжаем запуск."))
            QTimer.singleShot(700, self._release_update_gate_and_start_flow)
        else:
            self._release_update_gate_and_start_flow()

    @pyqtSlot()
    def _release_update_gate_and_start_flow(self):
        if getattr(self, "_update_gate_release_pending", False):
            return
        self._update_gate_release_pending = True
        overlay = getattr(self, "_update_check_overlay", None)
        if overlay is None or not overlay.isVisible():
            self._complete_update_gate_release()
            return
        effect = overlay.graphicsEffect()
        if not isinstance(effect, QGraphicsOpacityEffect):
            effect = QGraphicsOpacityEffect(overlay)
            overlay.setGraphicsEffect(effect)
        animation = QPropertyAnimation(effect, b"opacity", overlay)
        animation.setDuration(190)
        animation.setStartValue(effect.opacity())
        animation.setEndValue(0.0)
        animation.setEasingCurve(QEasingCurve.InCubic)
        animation.finished.connect(self._complete_update_gate_release)
        self._update_check_overlay_animation = animation
        animation.start()

    @pyqtSlot()
    def _complete_update_gate_release(self):
        overlay = getattr(self, "_update_check_overlay", None)
        if overlay is not None:
            overlay.hide()
        self._startup_update_gate_active = False
        self._update_gate_release_pending = False
        if hasattr(self, "main_frame"):
            self.main_frame.setEnabled(True)
        QTimer.singleShot(80, self._start_flow_safe)

    @pyqtSlot()
    def _start_flow_safe(self):
        if getattr(self, "_startup_update_gate_active", False):
            return
        if getattr(self, "_startup_flow_started", False):
            return
        self._startup_flow_started = True
        try:
            self.show()
            self.raise_()
            self.activateWindow()
            self.start_flow()
        except SystemExit:
            QApplication.quit()
        except Exception as exc:
            self._startup_flow_started = False
            details = traceback.format_exc()
            print("Startup flow failed:\n" + details)
            QMessageBox.critical(
                self,
                self._t("Ошибка запуска"),
                self._t(f"Не удалось открыть начальное меню: {exc}"),
            )
            QApplication.quit()

    @pyqtSlot(str, str, bool, str)
    def show_update_dialog(self, latest_ver, download_url, is_critical, expected_sha256):
        m = QMessageBox(self)
        if is_critical:
            m.setWindowTitle(self._t("⚠️ Критическое обновление"))
            m.setText(self._t(f"Доступна новая версия: v{latest_ver}\n\n"
                      f"Это обязательное обновление. Вы не сможете продолжать работу без него.\n"
                      f"Нажмите «Скачать», чтобы скачать и установить, или «Выход», чтобы закрыть приложение."))
        else:
            m.setWindowTitle(self._t("Доступно обновление"))
            m.setText(self._t(f"Доступна новая версия: v{latest_ver}\n\nРекомендуется обновиться."))

        btn_download = m.addButton(self._t("Скачать"), QMessageBox.AcceptRole)
        if is_critical:
            btn_exit = m.addButton(self._t("Выход"), QMessageBox.RejectRole)
        else:
            btn_skip = m.addButton(self._t("Пропустить"), QMessageBox.RejectRole)

        m.exec_()
        clicked = m.clickedButton()

        if clicked == btn_download:
            if getattr(self, "updater", None):
                try:
                    self.updater.close()
                except Exception:
                    pass
            self.updater = DownloadWindow(
                download_url, latest_ver, sys.argv[0],
                expected_sha256=expected_sha256,
                language=self.settings.get("language", "ru"),
            )
            if is_critical:
                self.updater.finished_signal.connect(lambda: QApplication.quit())
                self._update_dialog_active = False
                return
            self._finish_update_check_and_start_flow(False)
        elif is_critical:
            QApplication.quit()
        else:
            self._finish_update_check_and_start_flow(False)

    def show_admin_menu(self):
        return ChatAppUIMixin.show_admin_menu(self)

    def handle_nick_click(self, url):
        return ChatAppDMMixin.handle_nick_click(self, url)

    def toggle_emoji_menu(self):
        return ChatAppUIMixin.toggle_emoji_menu(self)

    def show_settings(self):
        self.open_settings()

    def quit_app(self):
        if hasattr(self, 'tray_icon') and self.tray_icon:
            self.tray_icon.hide()
            self.tray_icon = None
        if hasattr(self, 'poller'):
            self.poller.running = False
            self.poller.quit()
            self.poller.wait(2000)
        QApplication.quit()
