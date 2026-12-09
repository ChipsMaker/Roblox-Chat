import json, os, threading, requests, time, sip
from PyQt5.QtCore import QTimer, pyqtSlot, Q_ARG, Qt, QMetaObject, QThread
from .uploader import AcerumSmartUploader, UploadCancelled
from .file_widget import FileWidget
from .task_widget import UploadTaskWidget
from .config import MESSAGE_MAX_CHARACTERS, MESSAGE_MAX_ENCRYPTED_CHARS, MAX_FILE_BYTES
from .safe_errors import safe_error_text


class ChatAppEventsMixin:
    def on_new_messages(self, messages):
        for m in messages:
            if m.get('sender_uuid') == self.user_uuid:
                self.last_sync = max(self.last_sync, m.get('time', 0))
                continue

            user_name = self.crypto.dec(m.get('user'))
            if not user_name:
                continue

            if m.get('is_file'):
                try:
                    file_data = self.crypto.dec(m.get('data'))
                    if file_data:
                        info = json.loads(file_data)
                        file_id = m.get('file_id')
                        if file_id:
                            file_url = self.active_server

                            file_size = m.get('file_size')
                            if type(file_size) is not int or not 0 <= file_size <= 1024 ** 3:
                                file_size = -1
                            args = (user_name, info.get('fn', 'file'), file_id, '', self.crypto, file_url, file_size)
                            if QThread.currentThread() == self.thread():
                                self._add_file_widget_slot(*args)
                            else:
                                QMetaObject.invokeMethod(
                                    self, "_add_file_widget_slot", Qt.QueuedConnection,
                                    Q_ARG(str, args[0]), Q_ARG(str, args[1]), Q_ARG(str, args[2]),
                                    Q_ARG(str, args[3]), Q_ARG(object, args[4]), Q_ARG(str, args[5]),
                                    Q_ARG(int, args[6]),
                                )
                        else:
                            self.add_system_message(f"🔗 {user_name} отправил файл без ID: {info.get('fn', 'file')}", "#E2D189")
                    else:
                        self.add_system_message(f"🔗 {user_name} отправил зашифрованный файл", "#E2D189")
                except Exception as e:
                    print(f"Ошибка при обработке файла: {safe_error_text(e)}")
            else:
                text = self.crypto.dec(m.get('data'))
                if text:
                    self.add_chat_message(user_name, text, m['sender_uuid'])
                    if not getattr(self, "_history_loading", False):
                        if m['sender_uuid'] != self.user_uuid and not m.get('target_uuid'):
                            threading.Thread(target=self.send_delivery_ack, args=(m.get('time'),), daemon=True).start()
                        if not self.isVisible():
                            self.show_notification(user_name, text)

            self.last_sync = max(self.last_sync, m.get('time', 0))

    @pyqtSlot(str, str, str, str, object, str, int)
    def _add_file_widget_slot(self, user_name, filename, file_id, text, crypto, file_url, file_size_bytes=-1):
        widget = FileWidget(
            user_name, filename, file_id, text, crypto, file_url,
            room_code=self.room_code, user_uuid=self.user_uuid, device_token=self.device_token,
            file_size_bytes=file_size_bytes if type(file_size_bytes) is int and file_size_bytes >= 0 else None,
        )
        self.chat_layout.addWidget(widget)
        if not getattr(self, "_history_loading", False):
            self._animate_widget_in(widget, 220)
            self.scroll_chat_to_bottom()

    def add_pending_file_task(self, path):
        filename = os.path.basename(path)
        task = UploadTaskWidget(filename, path)
        task.cancel_callback = lambda t: self.pending_tasks.remove(t) if t in self.pending_tasks else None
        self.pending_tasks.append(task)
        self.chat_layout.addWidget(task)
        self._animate_widget_in(task, 180)
        self.scroll_chat_to_bottom()

    def send_msg(self):
        text = self.input_field.toPlainText().strip()
        if len(text) > MESSAGE_MAX_CHARACTERS:
            self.add_system_message(
                f"Сообщение превышает лимит в {MESSAGE_MAX_CHARACTERS} символов.",
                "#ffb74d",
            )
            return
        my_name = self.settings.get("name", "Я")
        target = self.current_dm_target if hasattr(self, 'current_dm_target') else None

        tasks_to_process = [t for t in self.pending_tasks if not t.cancelled and not t.is_uploading]
        self.pending_tasks.clear()

        def do_send_text():
            if not text:
                return
            self.add_chat_message(my_name, text, self.user_uuid)
            threading.Thread(target=self.network_send_text, args=(text, target), daemon=True).start()

        if tasks_to_process:
            self.input_field.clear()
            total_files = len(tasks_to_process)
            state = {'done': 0, 'text_sent': False}

            def on_file_done():
                state['done'] += 1
                if state['done'] >= total_files:
                    if text and not state['text_sent']:
                        state['text_sent'] = True
                        do_send_text()
                    QTimer.singleShot(100, self.restore_focus)

            for task in tasks_to_process:
                task.completion_callback = on_file_done
                task.set_uploading()
                threading.Thread(target=self._upload_file, args=(task,), daemon=True).start()

        elif text:
            do_send_text()
            self.input_field.clear()
            QTimer.singleShot(100, self.restore_focus)
        else:
            QTimer.singleShot(100, self.restore_focus)

        if target:
            self.reset_dm_mode()

    @pyqtSlot(object, object)
    def _handle_upload_success(self, task, result):
        if not sip.isdeleted(task) and not task.cancelled and not task.cancel_event.is_set():
            self._on_upload_success(task, result)

    @pyqtSlot(object, str)
    def _handle_upload_error(self, task, error_str):
        if not sip.isdeleted(task) and not task.cancelled and not task.cancel_event.is_set():
            self._on_upload_error(task, error_str)

    @pyqtSlot(object)
    def _handle_upload_worker_finished(self, task):
        if sip.isdeleted(task):
            return
        if task.cancelled or task.cancel_event.is_set():
            task.finish_cancelled()
        else:
            task.is_uploading = False
        callback = getattr(task, "completion_callback", None)
        task.completion_callback = None
        task.abort_callback = None
        if callback:
            callback()

    @pyqtSlot(object, int, float)
    def _handle_upload_progress(self, task, percent, speed):
        if not sip.isdeleted(task):
            task.set_progress(percent, speed)

    def _upload_file(self, task):
        try:
            if os.path.getsize(task.file_path) > MAX_FILE_BYTES:
                raise ValueError("Файл слишком большой (максимум 1 ГБ).")

            last_bytes = 0
            last_time = time.monotonic()
            smoothed_speed = 0.0
            last_ui_time = 0.0
            last_ui_percent = -1

            def stage_callback(stage):
                nonlocal last_bytes, last_time, smoothed_speed, last_ui_time, last_ui_percent
                if stage == "Отправка на сервер":
                    last_bytes = 0
                    last_time = time.monotonic()
                    smoothed_speed = 0.0
                    last_ui_time = 0.0
                    last_ui_percent = -1
                task.set_stage(stage)

            uploader = AcerumSmartUploader(
                self.active_server, task.file_path, self.crypto,
                room_code=self.room_code, user_uuid=self.user_uuid, device_token=self.device_token,
                cancel_event=task.cancel_event, stage_callback=stage_callback,
            )
            task.abort_callback = uploader.abort
            if task.cancel_event.is_set():
                uploader.abort()

            def progress_callback(monitor):
                nonlocal last_bytes, last_time, smoothed_speed, last_ui_time, last_ui_percent
                if task.cancel_event.is_set():
                    raise UploadCancelled("Upload cancelled by user")
                now = time.monotonic()
                current_bytes = int(monitor.bytes_read)
                if now - last_time >= 0.25:
                    delta_bytes = max(0, current_bytes - last_bytes)
                    delta_time = max(0.001, now - last_time)
                    if delta_bytes:
                        instant_speed = delta_bytes / delta_time
                        smoothed_speed = instant_speed if smoothed_speed <= 0 else smoothed_speed * 0.35 + instant_speed * 0.65
                    last_bytes, last_time = current_bytes, now
                percent = int(current_bytes / max(1, monitor.len) * 100)
                if current_bytes >= monitor.len:
                    task.set_stage("Ожидание подтверждения сервера")
                if now - last_ui_time >= 0.15 or percent != last_ui_percent or current_bytes >= monitor.len:
                    QMetaObject.invokeMethod(
                        self, "_handle_upload_progress", Qt.QueuedConnection,
                        Q_ARG(object, task), Q_ARG(int, percent), Q_ARG(float, smoothed_speed)
                    )
                    last_ui_time, last_ui_percent = now, percent

            result = uploader.upload(progress_callback=progress_callback)
            if task.cancel_event.is_set():
                raise UploadCancelled("Upload cancelled by user")
            QMetaObject.invokeMethod(
                self, "_handle_upload_success", Qt.QueuedConnection,
                Q_ARG(object, task), Q_ARG(object, result)
            )
        except UploadCancelled:
            task.cancelled = True
            task.cancel_event.set()
        except requests.exceptions.Timeout:
            QMetaObject.invokeMethod(
                self, "_handle_upload_error", Qt.QueuedConnection,
                Q_ARG(object, task), Q_ARG(str, "Таймаут загрузки")
            )
        except requests.exceptions.ConnectionError:
            QMetaObject.invokeMethod(
                self, "_handle_upload_error", Qt.QueuedConnection,
                Q_ARG(object, task), Q_ARG(str, "Ошибка соединения")
            )
        except Exception as e:
            QMetaObject.invokeMethod(
                self, "_handle_upload_error", Qt.QueuedConnection,
                Q_ARG(object, task), Q_ARG(str, safe_error_text(e))
            )
        finally:
            QMetaObject.invokeMethod(
                self, "_handle_upload_worker_finished", Qt.QueuedConnection,
                Q_ARG(object, task)
            )

    def _on_upload_success(self, task, result):
        if task.cancelled or task.cancel_event.is_set():
            return
        task.set_finished()
        if not sip.isdeleted(task):
            QTimer.singleShot(500, task.deleteLater)
        filename = os.path.basename(task.file_path)
        self.network_send_file(result, filename)
        file_id = (
            result.get("file_id")
            if isinstance(result, dict)
            else result
        )
        server_url = self.active_server
        try:
            original_file_size = os.path.getsize(task.file_path)
        except OSError:
            original_file_size = result.get("original_size") if isinstance(result, dict) else None
        widget = FileWidget(
            self.settings["name"], filename, file_id, "", self.crypto, server_url,
            room_code=self.room_code, user_uuid=self.user_uuid, device_token=self.device_token,
            file_size_bytes=original_file_size if type(original_file_size) is int else None,
        )
        self.chat_layout.addWidget(widget)
        self._animate_widget_in(widget, 220)
        self.scroll_chat_to_bottom()

    def _on_upload_error(self, task, error_str):
        safe_error = safe_error_text(error_str, fallback="Не удалось загрузить файл.")
        lower_error = safe_error.lower()
        if "413" in safe_error or "слишком большой" in lower_error or "превышает допустимый размер" in lower_error:
            msg = "Файл слишком большой (максимум 1 ГБ)."
        elif "404" in safe_error:
            msg = "Сервер не поддерживает загрузку."
        elif "соединение" in lower_error or "timeout" in lower_error:
            msg = "Ошибка соединения с сервером."
        else:
            msg = safe_error
        task.set_error(msg)

    def network_send_text(self, text, target_uuid=None):
        try:
            if len(str(text)) > MESSAGE_MAX_CHARACTERS:
                self.add_system_message(
                    f"Сообщение превышает лимит в {MESSAGE_MAX_CHARACTERS} символов.",
                    "#ffb74d",
                )
                return
            enc_text = self.crypto.enc(text)
            enc_name = self.crypto.enc(self.settings.get("name", "User"))
            payload = {
                "room_code": self.room_code,
                "user_uuid": self.user_uuid,
                "username": enc_name,
                "encrypted_payload": enc_text
            }
            if target_uuid:
                payload["target_uuid"] = target_uuid
            if len(enc_text) > MESSAGE_MAX_ENCRYPTED_CHARS:
                self.add_system_message(
                    "Сообщение слишком длинное для отправки. Сократите его и попробуйте снова.",
                    "#ffb74d",
                )
                return

            response = self.session.post(f"{self.active_server}/send", json=payload, timeout=6)
            response.raise_for_status()
        except requests.exceptions.HTTPError as e:
            response = e.response
            status = getattr(response, "status_code", "?")
            try:
                body = response.json() if response is not None else {}
                details = body.get("detail", body)
                if isinstance(details, list):
                    details = "; ".join(
                        f"{'.'.join(str(part) for part in item.get('loc', []))}: {item.get('msg', 'validation error')}"
                        for item in details if isinstance(item, dict)
                    ) or "validation error"
                detail_text = safe_error_text(details, fallback="Ошибка сервера при отправке сообщения.", limit=240)
            except Exception:
                detail_text = safe_error_text(e, fallback="Ошибка сервера при отправке сообщения.")
            print(f"Ошибка отправки текста: HTTP {status}: {detail_text}")
        except Exception as e:
            print(f"Ошибка отправки текста: {safe_error_text(e)}")

    def network_send_file(self, file_info, filename, comment=""):
        try:
            file_meta = json.dumps({'fn': filename})
            enc_meta = self.crypto.enc(file_meta)
            enc_name = self.crypto.enc(self.settings.get("name", "User"))
            fid = (
                file_info.get("file_id")
                if isinstance(file_info, dict)
                else file_info
            )
            response = self.session.post(f"{self.active_server}/send", json={
                "room_code": self.room_code,
                "user_uuid": self.user_uuid,
                "username": enc_name,
                "encrypted_payload": enc_meta,
                "is_file": True,
                "file_id": fid
            }, timeout=6)
            response.raise_for_status()
        except requests.exceptions.HTTPError as e:
            response = e.response
            status = getattr(response, "status_code", "?")
            try:
                body = response.json() if response is not None else {}
                details = body.get("detail", body)
                if isinstance(details, list):
                    details = "; ".join(
                        f"{'.'.join(str(part) for part in item.get('loc', []))}: {item.get('msg', 'validation error')}"
                        for item in details if isinstance(item, dict)
                    ) or "validation error"
                detail_text = safe_error_text(details, fallback="Ошибка сервера при отправке сообщения.", limit=240)
            except Exception:
                detail_text = safe_error_text(e, fallback="Ошибка сервера при отправке файла.")
            print(f"Ошибка отправки файла в чат: HTTP {status}: {detail_text}")
        except Exception as e:
            print(f"Ошибка отправки файла в чат: {safe_error_text(e)}")