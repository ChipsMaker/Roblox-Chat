import json
import threading
import time
import asyncio
import websockets
from PyQt5.QtCore import QTimer, pyqtSlot, Qt, QMetaObject, Q_ARG, QUrl
from PyQt5.QtWidgets import QMessageBox, QPushButton, QLabel, QHBoxLayout
from PyQt5.QtMultimedia import QSoundEffect
from .safe_errors import safe_error_text

from .call_manager import CallManager
from .call_window import CallWindow
from .ringtone_player import RingtonePlayer

try:
    import sounds_rc
except ImportError:
    sounds_rc = None


class ChatAppCallMixin:
    def init_call_system(self):
        self.call_manager = None
        self.call_window = None
        self.incoming_call_data = None
        self.ringtone_player = None
        self.call_wait_timer = QTimer(self)
        self.call_wait_timer.setSingleShot(True)
        self.call_wait_timer.setInterval(45_000)
        self.call_wait_timer.timeout.connect(self._on_call_wait_timeout)
        self.incoming_call_signal.connect(self.show_incoming_call)
        self.call_rejected_signal.connect(self.on_call_rejected)
        self.call_joined_signal.connect(self.on_call_joined)
        self.call_left_signal.connect(self.on_call_left)
        self.remote_call_end_signal.connect(self.on_remote_call_end)

    def _on_call_wait_timeout(self):
        if self.call_manager and self.call_manager.is_initiator and not self.call_manager.call_active:
            self.add_system_message("⌛ На звонок никто не ответил", "#999999")
            self.end_call()

    def on_call_rejected(self, rejected_uuid):
        rejected_name = self._get_user_name(rejected_uuid) if rejected_uuid else "Участник"
        self.add_system_message(f"📵 {rejected_name} отклонил звонок", "#888")
        if self.call_manager and self.call_manager.is_initiator:
            self.end_call()

    def on_call_joined(self, peer_uuid):
        if not self.call_manager or not self.call_manager.is_initiator:
            return
        if self.call_wait_timer:
            self.call_wait_timer.stop()
        self.call_manager.participants.add(peer_uuid)
        self.call_manager.participant_joined.emit(peer_uuid)
        self.call_manager.start_call(peer_uuid)

    def on_call_left(self, peer_uuid):
        if not self.call_manager:
            return
        self.call_manager.participants.discard(peer_uuid)
        self.call_manager.participant_left.emit(peer_uuid)
        self.call_manager.end_call(notify_server=False)

    def on_remote_call_end(self):
        if self.call_manager:
            self.call_manager.end_call(notify_server=False)

    def _is_ws_open(self):
        if self.ws is None:
            return False
        try:
            return not self.ws.closed
        except AttributeError:
            from websockets import State
            return self.ws.state == State.OPEN

    def on_call_button_clicked(self):
        if not self.room_code:
            QMessageBox.information(self, self._t("Инфо"), self._t("Вы не в комнате"))
            return
        if self.call_manager:
            if self.call_window:
                self.call_window.show()
                self.call_window.raise_()
                self._animate_widget_in(self.call_window, 190)
            return
        self.start_new_call()

    def start_new_call(self):
        if self.ws is None:
            QMessageBox.warning(self, self._t("Ошибка"), self._t("Подключение к серверу ещё не установлено. Попробуйте через несколько секунд."))
            return

        try:
            if self.ws.closed:
                QMessageBox.warning(self, self._t("Ошибка"), self._t("Соединение с сервером разорвано."))
                return
        except AttributeError:
            from websockets import State
            if self.ws.state != State.OPEN:
                QMessageBox.warning(self, self._t("Ошибка"), self._t("Соединение не активно."))
                return

        self.call_manager = CallManager(
            self.room_code,
            self.user_uuid,
            self.ws,
            self.loop,
            self,
            audio_input_device=self.settings.get("audio_input_device", "default"),
            audio_output_device=self.settings.get("audio_output_device", "default")
        )
        self.call_manager.incoming_call.connect(self.on_incoming_call)
        self.call_manager.call_accepted.connect(self.on_call_accepted)
        self.call_manager.call_ended.connect(self.on_call_ended)
        self.call_manager.participant_joined.connect(self.on_participant_joined)
        self.call_manager.participant_left.connect(self.on_participant_left)
        self.call_manager.error_occurred.connect(lambda message: self.add_system_message(message, "#ff5c5c"))
        self.call_manager.is_initiator = True
        self.call_manager._run_coro(self.call_manager._send_signal({"type": "call_start"}))
        self.call_wait_timer.start()

        self.call_window = CallWindow(self.settings.get("name", "Вы"), self.is_creator, self)
        self.call_window.close_signal.connect(self.end_call)
        self.call_window.show()
        self._animate_widget_in(self.call_window, 210)
        self.call_window.participants.append({"name": self.settings.get("name", "Вы"), "uuid": self.user_uuid})
        self.call_window.refresh_participants()

    def end_call(self):
        if getattr(self, "call_wait_timer", None):
            self.call_wait_timer.stop()
        if self.ringtone_player:
            self.ringtone_player.stop()
        if self.call_manager:
            self.call_manager.end_call()
        if self.call_window:
            self.call_window.close()
            self.call_window = None
        self.call_manager = None

    def _on_call_timeout(self):
        if self.call_ringtone:
            self._fade_out_volume(0.5, 0.0, 3000)
        QTimer.singleShot(3000, self.end_call)

    def _fade_out_volume(self, start_vol, end_vol, duration_ms):
        steps = 20
        step_time = duration_ms // steps
        step_vol = (end_vol - start_vol) / steps
        current_vol = start_vol
        def step():
            nonlocal current_vol
            if not self.call_ringtone:
                return
            current_vol += step_vol
            if current_vol <= end_vol:
                current_vol = end_vol
                self.call_ringtone.setVolume(current_vol)
                self.call_ringtone.stop()
                self.call_ringtone = None
                return
            self.call_ringtone.setVolume(current_vol)
            QTimer.singleShot(step_time, step)
        QTimer.singleShot(step_time, step)

    def show_incoming_call(self, initiator_uuid):
        self._incoming_call_initiator = initiator_uuid
        initiator_name = "Неизвестный"
        if self.cached_room_users:
            for u in self.cached_room_users[0]:
                if u['uuid'] == initiator_uuid:
                    initiator_name = u['name']
                    break

        if not self.ringtone_player:
            self.ringtone_player = RingtonePlayer("qrc:/sounds/ringtone.wav", pause_ms=2000)
        self.ringtone_player.start()

        self.show_notification(self._t("Входящий звонок"), f"{initiator_name} {self._t('звонит вам!')}")

        msg = QMessageBox(self)
        msg.setWindowTitle(self._t("📞 Входящий звонок"))
        msg.setText(self._t(f"{initiator_name} звонит вам!"))
        msg.addButton(self._t("Принять"), QMessageBox.AcceptRole)
        msg.addButton(self._t("Отклонить"), QMessageBox.RejectRole)
        self.call_dialog = msg
        msg.finished.connect(
            lambda _result, dialog=msg, initiator=initiator_uuid:
                self._on_incoming_dialog_finished(dialog, initiator)
        )
        msg.open()

    def _on_incoming_dialog_finished(self, dialog, initiator_uuid):
        accepted = dialog.clickedButton() is not None and dialog.buttonRole(dialog.clickedButton()) == QMessageBox.AcceptRole
        if self.call_dialog is dialog:
            self.call_dialog = None
        if self.ringtone_player:
            self.ringtone_player.stop()
        if accepted:
            self.accept_incoming_call(initiator_uuid)
        else:
            self.reject_incoming_call()
        dialog.deleteLater()

    def accept_incoming_call(self, initiator_uuid=None):
        initiator_uuid = initiator_uuid or self._incoming_call_initiator
        self._incoming_call_initiator = None
        self.call_manager = CallManager(
            self.room_code,
            self.user_uuid,
            self.ws,
            self.loop,
            self,
            audio_input_device=self.settings.get("audio_input_device", "default"),
            audio_output_device=self.settings.get("audio_output_device", "default")
        )
        self.call_manager.call_accepted.connect(self.on_call_accepted)
        self.call_manager.call_ended.connect(self.on_call_ended)
        self.call_manager.participant_joined.connect(self.on_participant_joined)
        self.call_manager.participant_left.connect(self.on_participant_left)
        self.call_manager.error_occurred.connect(lambda message: self.add_system_message(message, "#ff5c5c"))
        self.call_manager.participants.add(initiator_uuid)
        self.call_manager.participant_joined.emit(initiator_uuid)
        self.call_manager.join_call(initiator_uuid)
        self.call_window = CallWindow(self.settings.get("name", "Вы"), self.is_creator, self)
        self.call_window.close_signal.connect(self.end_call)
        self.call_window.show()
        self._animate_widget_in(self.call_window, 210)
        self.call_window.participants.append({"name": self.settings.get("name", "Вы"), "uuid": self.user_uuid})
        self.call_window.participants.append({"name": self._get_user_name(initiator_uuid), "uuid": initiator_uuid})
        self.call_window.refresh_participants()

    def reject_incoming_call(self):
        initiator = getattr(self, "_incoming_call_initiator", None)
        self._incoming_call_initiator = None
        if not initiator or self.ws is None or self.loop is None or self.loop.is_closed():
            return
        try:
            payload = json.dumps({"type": "call_reject", "target": initiator})
            asyncio.run_coroutine_threadsafe(self.ws.send(payload), self.loop)
        except Exception as e:
            print(f"Не удалось отправить отказ от звонка: {safe_error_text(e)}")

    def start_video(self):
        if not self.call_manager or not self.call_manager.call_active:
            QMessageBox.warning(self, self._t("Звонок ещё подключается"), self._t("Дождитесь установки голосового соединения."))
            return
        self.call_manager.add_video_track()

    def start_screen_share(self):
        if not self.call_manager or not self.call_manager.call_active:
            QMessageBox.warning(self, self._t("Звонок ещё подключается"), self._t("Дождитесь установки голосового соединения."))
            return
        self.call_manager.add_screen_track()

    def on_incoming_call(self, initiator_uuid):
        self.show_incoming_call(initiator_uuid)

    def on_call_accepted(self):
        if self.call_wait_timer:
            self.call_wait_timer.stop()
        self.add_system_message("✅ Звонок установлен", "#4CAF50")
        if self.call_window:
            self.call_window.set_connected(True)

    def on_call_ended(self):
        self.add_system_message("🔴 Звонок завершён", "#ff5c5c")
        self.end_call()

    def on_participant_joined(self, uuid):
        name = self._get_user_name(uuid)
        if self.call_window:
            self.call_window.participants.append({"name": name, "uuid": uuid})
            self.call_window.refresh_participants()
        self.add_system_message(f"👤 {name} присоединился к звонку", "#E2D189")

        if self.ringtone_player:
            self.ringtone_player.stop()
            self.ringtone_player = None
        call_timer = getattr(self, "call_timer", None)
        if call_timer:
            call_timer.stop()

    def on_participant_left(self, uuid):
        name = self._get_user_name(uuid)
        if self.call_window:
            self.call_window.participants = [p for p in self.call_window.participants if p['uuid'] != uuid]
            self.call_window.refresh_participants()
        self.add_system_message(f"👤 {name} покинул звонок", "#888")

    def _get_user_name(self, uuid):
        if self.cached_room_users:
            for u in self.cached_room_users[0]:
                if u['uuid'] == uuid:
                    return u['name']
        return "Неизвестный"

    def mute_participant(self, target_uuid, mute):
        if self.ws is None:
            return
        try:
            if self.ws.closed:
                return
        except AttributeError:
            from websockets import State
            if self.ws.state != State.OPEN:
                return
        asyncio.run_coroutine_threadsafe(
            self.ws.send(json.dumps({
                "type": "call_control",
                "target": target_uuid,
                "action": "mute" if mute else "unmute"
            })),
            self.loop
        )
