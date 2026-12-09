import time
import requests
from PyQt5.QtCore import QThread, pyqtSignal, QMetaObject, Qt
from requests.adapters import HTTPAdapter
from .secure_http import SameOriginSession
from urllib3.util.retry import Retry

class SyncPoller(QThread):
    new_messages = pyqtSignal(list)
    join_request = pyqtSignal(str, str)
    access_approved = pyqtSignal()
    typing_updated = pyqtSignal(list)
    access_revoked = pyqtSignal()

    def __init__(self, parent):
        super().__init__()
        self.p = parent
        self.running = True
        self.session = SameOriginSession()
        client_version = str(getattr(parent, "VERSION", "1.1.0"))
        self.session.headers.update({"X-Device-Token": parent.device_token, "X-Client-Version": client_version, "User-Agent": f"RobloxChat/{client_version}"})
        retry_strategy = Retry(
            total=3, connect=3, read=2, status=2,
            backoff_factor=0.25,
            status_forcelist=[502, 503, 504],
            allowed_methods=frozenset({"GET", "HEAD", "OPTIONS"}),
            respect_retry_after_header=True,
            raise_on_status=False
        )

        adapter = HTTPAdapter(pool_connections=4, pool_maxsize=8, max_retries=retry_strategy)
        self.session.mount("https://", adapter)
        self.poll_interval = 0.5
        self._revoked_notified = False

    def run(self):
        consecutive_errors = 0
        last_requests_check = 0
        last_typing_check = 0
        last_access_check = 0

        while self.running:
            if not getattr(self.p, 'room_code', None):
                time.sleep(0.5)
                continue

            now = time.monotonic()
            try:
                if not self.p.is_in_chat:
                    if now - last_access_check >= 1.0:
                        last_access_check = now
                        check_response = self.session.get(
                            f"{self.p.active_server}/check_access",
                            params={"room_code": self.p.room_code, "user_uuid": self.p.user_uuid},
                            timeout=4,
                        )
                        if check_response.status_code in (401, 403, 404):
                            if not self._revoked_notified:
                                self._revoked_notified = True
                                self.access_revoked.emit()
                        else:
                            check_response.raise_for_status()
                            check = check_response.json()
                            self._revoked_notified = False
                            if check.get('status') == 'approved':
                                self.access_approved.emit()
                    time.sleep(0.15)
                    continue

                res = self.session.get(
                    f"{self.p.active_server}/sync",
                    params={
                        "room_code": self.p.room_code,
                        "last_time": self.p.last_sync,
                        "user_uuid": self.p.user_uuid
                    },
                    headers={"Connection": "keep-alive"},
                    timeout=5
                )
                if self.p.is_in_chat and res.status_code in (401, 403, 404):
                    if not self._revoked_notified:
                        self._revoked_notified = True
                        self.access_revoked.emit()
                    time.sleep(1)
                    continue
                res.raise_for_status() if res.status_code >= 500 else None
                res = res.json()
                if res.get('messages'):
                    self.new_messages.emit(res['messages'])

                self._revoked_notified = False

                if self.p.is_creator and (now - last_requests_check > 6.5):
                    last_requests_check = now
                    reqs = self.session.get(
                        f"{self.p.active_server}/get_requests",
                        params={"room_code": self.p.room_code, "user_uuid": self.p.user_uuid},
                        headers={"Connection": "keep-alive"},
                        timeout=5
                    ).json()
                    for uid, name in reqs.items():
                        self.join_request.emit(uid, name)

                if now - last_typing_check > 1.0:
                    last_typing_check = now
                    t_res = self.session.get(
                        f"{self.p.active_server}/get_typing",
                        params={"room_code": self.p.room_code, "exclude_uuid": self.p.user_uuid},
                        headers={"Connection": "keep-alive"},
                        timeout=5
                    ).json()
                    self.typing_updated.emit(t_res.get('active', []))

                consecutive_errors = 0  

            except Exception as e:
                consecutive_errors += 1
                if consecutive_errors >= 5:
                    try:
                        QMetaObject.invokeMethod(self.p, "on_connection_lost", Qt.QueuedConnection)
                    except Exception as invoke_err:
                        pass
                    time.sleep(5)
                    consecutive_errors = 0
                else:
                    time.sleep(1)
                    
            time.sleep(self.poll_interval)
