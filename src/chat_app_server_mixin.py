import time
import requests
from PyQt5.QtCore import pyqtSignal, pyqtSlot
from .config import MAIN_SERVER_URL, BACKUP_SERVER_URL
from .safe_errors import safe_error_text

class ChatAppServerMixin:
    def server_monitor_loop(self):
        while True:
            route = self.active_server
            try:
                response = self.http_session.get(f"{route}/ping", timeout=5)
                self.server_status[route] = response.status_code == 200
                self.server_pings[route] = f"{int(response.elapsed.total_seconds() * 1000)}ms" if response.ok else "ERR"
                if hasattr(self, "ping_updated_signal"):
                    self.ping_updated_signal.emit()
            except Exception:
                self.server_status[route] = False
                self.server_pings[route] = "OFF"
            time.sleep(30)

    def find_best_server(self):
        self.active_server = self.active_server

    @pyqtSlot(str)
    def reconnect_to_room_on_new_server(self, _new_server_url):
        self.find_best_server()

    def load_history(self):
        try:
            resp = self.session.get(f"{self.active_server}/history", params={
                "room_code": self.room_code, "user_uuid": self.user_uuid,
                "after_time": self.last_sync
            }, timeout=10)
            if resp.status_code == 200:
                for message in resp.json().get("messages", []):
                    self.on_new_messages([message])
        except Exception as exc:
            print(f"Ошибка загрузки истории: {safe_error_text(exc)}")

    def refresh_server_statuses(self):
        route = self.active_server
        try:
            response = self.http_session.get(f"{route}/ping", timeout=5)
            self.server_status[route] = response.status_code == 200
            self.server_pings[route] = f"{int(response.elapsed.total_seconds() * 1000)}ms" if response.ok else "ERR"
        except Exception:
            self.server_status[route] = False
            self.server_pings[route] = "OFF"
        if hasattr(self, "ping_updated_signal"):
            self.ping_updated_signal.emit()

    def actual_ui_ping_update(self):
        return

