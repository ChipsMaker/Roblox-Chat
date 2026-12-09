import asyncio
import time
import threading
from PyQt5.QtWidgets import *
from PyQt5.QtCore import *
from PyQt5.QtGui import *
from .safe_errors import safe_error_text


class ChatAppUIRoomMixin:
    def show_admin_menu(self):
        if not self.room_code:
            QMessageBox.information(self, self._t("Инфо"), self._t("Вы не в комнате"))
            return

        now = time.time()
        need_fetch = False

        if self.cached_room_users is None:
            try:
                resp = self.session.get(f"{self.active_server}/room_users",
                                    params={"room_code": self.room_code, "user_uuid": self.user_uuid},
                                    timeout=2).json()
                users = resp.get("users", [])
                creator_uuid = resp.get("creator_uuid")
                self.cached_room_users = (users, creator_uuid)
                self.last_room_users_fetch = now
            except Exception as e:
                self._open_users_menu([], None, error="Не удалось загрузить список")
                return
        else:
            if now - self.last_room_users_fetch >= 5 and not self.is_fetching_room_users:
                need_fetch = True

        if need_fetch:
            self.is_fetching_room_users = True
            def fetch_thread():
                try:
                    resp = self.session.get(f"{self.active_server}/room_users",
                                        params={"room_code": self.room_code, "user_uuid": self.user_uuid},
                                        timeout=3).json()
                    users = resp.get("users", [])
                    creator_uuid = resp.get("creator_uuid")
                    self.cached_room_users = (users, creator_uuid)
                    self.last_room_users_fetch = time.time()
                except Exception as e:
                    print(f"Фоновое обновление участников не удалось: {safe_error_text(e)}")
                finally:
                    self.is_fetching_room_users = False
            threading.Thread(target=fetch_thread, daemon=True).start()

        users, creator_uuid = self.cached_room_users
        self._open_users_menu(users, creator_uuid)

    def _open_users_menu(self, users, creator_uuid, error=None):
        menu = QMenu(self)
        menu.setStyleSheet("background: #111; color: white; border: 1px solid #E2D189;")

        if error:
            title = menu.addAction(self._t(error))
            title.setEnabled(False)
        else:
            title = menu.addAction(self._t(f"👥 Участники ({len(users)})"))
            title.setEnabled(False)

        menu.addSeparator()

        for u in users:
            if u["name"].lower() == "host":
                continue
            name = u["name"]
            uid = u["uuid"]
            action = menu.addAction(f"  {name}")
            action.triggered.connect(lambda checked, n=name: self.handle_nick_click(n))
            if creator_uuid and self.user_uuid == creator_uuid and uid != self.user_uuid:
                submenu = QMenu(f"  {name}", menu)
                submenu.setStyleSheet("background: #222; color: white;")
                kick_action = submenu.addAction(self._t("🚫 Кикнуть"))
                kick_action.triggered.connect(lambda checked, u=uid: self.admin_action(u, "kick"))
                ban_action = submenu.addAction(self._t("⛔ Забанить"))
                ban_action.triggered.connect(lambda checked, u=uid: self.admin_action(u, "ban"))
                menu.addMenu(submenu)
            else:
                action = menu.addAction(f"  {name}")
                action.setEnabled(False)

        menu.addSeparator()

        if creator_uuid == self.user_uuid:
            id_action = menu.addAction(self._t(f"🔑 ID комнаты: {self.room_code[:10]}..."))
            id_action.setEnabled(False)

        exit_action = menu.addAction(self._t("🚪 Покинуть чат"))
        exit_action.triggered.connect(self.leave_room)

        menu.exec_(QCursor.pos())

    def admin_action(self, target_uuid, action):
        try:
            resp = self.session.post(f"{self.active_server}/admin_action",
                        params={"room_code": self.room_code,
                                "admin_uuid": self.user_uuid,
                                "target_uuid": target_uuid,
                                "action": action},
                        timeout=3)
            resp.raise_for_status()
            if action == "kick":
                msg = "Пользователь кикнут из комнаты."
            elif action == "ban":
                msg = "Пользователь забанен в комнате."
            else:
                msg = f"Действие '{action}' выполнено."
            QMessageBox.information(self, self._t("Администратор"), self._t(msg))
            self.cached_room_users = None
        except Exception as e:
            QMessageBox.warning(self, self._t("Ошибка"), self._t(f"Не удалось выполнить действие: {safe_error_text(e)}"))

    def leave_room(self):
        try:
            resp = self.session.post(f"{self.active_server}/leave_room",
                        params={"room_code": self.room_code, "user_uuid": self.user_uuid},
                        timeout=3)
            if resp.status_code == 409:
                QMessageBox.warning(self, self._t("Выход из комнаты"), self._t("Сначала удалите участников или завершите комнату: создатель не может покинуть её, пока в ней остаются другие участники."))
                return
            if resp.status_code in (401, 403):
                QMessageBox.information(self, self._t("Обновление защиты"), self._t("Эта комната создана до обновления системы авторизации. Её нужно пересоздать, а участников пригласить заново."))
            else:
                resp.raise_for_status()
        except Exception as e:
            QMessageBox.warning(self, self._t("Ошибка"), self._t(f"Не удалось покинуть комнату: {safe_error_text(e)}"))
            return

        self.room_code = None
        self.room_key = None
        self.is_in_chat = False
        self._room_creation_in_progress = False
        self.crypto = None
        self.cached_room_users = None
        self.last_room_users_fetch = 0

        self.input_field.clear()
        self.input_field.setPlaceholderText(self._t("Нажмите для ввода..."))
        while self.chat_layout.count():
            child = self.chat_layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()
        self.pending_tasks.clear()

        if hasattr(self, 'websocket_running'):
            self.websocket_running = False
            old_ws = getattr(self, 'ws', None)
            old_loop = getattr(self, 'loop', None)
            if old_ws is not None and old_loop is not None and old_loop.is_running():
                try:
                    asyncio.run_coroutine_threadsafe(old_ws.close(), old_loop)
                except Exception:
                    pass
            self.ws = None

        self.restore_focus()

        self.main_menu()

    def reset_dm_mode(self):
        self.current_dm_target = None
        self.input_field.setPlaceholderText(self._t("Нажмите для ввода..."))
