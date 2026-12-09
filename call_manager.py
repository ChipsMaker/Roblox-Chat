import asyncio
import json
import threading
import time
import sys
import os
import av
from fractions import Fraction
from typing import Dict, Optional, Set
from .safe_errors import safe_error_text

from aiortc import RTCPeerConnection, RTCSessionDescription, RTCConfiguration, RTCIceServer, AudioStreamTrack
from aiortc.contrib.media import MediaPlayer, MediaRelay
from PyQt5.QtCore import QObject, pyqtSignal

import sounddevice as sd
import numpy as np


class MicrophoneAudioTrack(AudioStreamTrack):
    kind = "audio"

    def __init__(self, device_name="default", sample_rate=48000, channels=1, loop=None):
        super().__init__()
        self.device_name = device_name
        self.sample_rate = sample_rate
        self.channels = channels
        self._loop = loop or asyncio.get_running_loop()
        self._queue = asyncio.Queue(maxsize=12)
        self._active = True
        self.muted = False
        self._sample_count = 0
        self._stream = None

        self._stream = sd.InputStream(
            device=self._get_device_id(device_name),
            samplerate=sample_rate,
            channels=channels,
            dtype='int16',
            blocksize=int(sample_rate * 0.02),
            callback=self._audio_callback
        )
        self._stream.start()
        print(f"[MicrophoneTrack] Started capture on device '{device_name}'")

    def _get_device_id(self, name):
        try:
            devices = sd.query_devices()
            if not name or str(name).lower() == "default":
                return sd.default.device[0]
            if str(name).startswith("pa:"):
                parts = str(name).split(":")
                if len(parts) >= 4:
                    host_index, wanted_name, occurrence = int(parts[1]), ":".join(parts[2:-1]), int(parts[-1])
                    matches = [i for i, dev in enumerate(devices) if int(dev.get("hostapi", -1)) == host_index and dev.get("name") == wanted_name]
                    if 0 <= occurrence < len(matches) and int(devices[matches[occurrence]].get("max_input_channels", 0)) > 0:
                        return matches[occurrence]
            for i, dev in enumerate(devices):
                if str(name).casefold() in str(dev.get("name", "")).casefold() and int(dev.get("max_input_channels", 0)) > 0:
                    return i
            return sd.default.device[0]
        except Exception as e:
            print(f"[MicrophoneTrack] Error finding device: {safe_error_text(e)}, using default")
            return sd.default.device[0]

    def _audio_callback(self, indata, frames, time_info, status):
        if not self._active:
            return
        if status:
            print(f"[MicrophoneTrack] Audio status: {status}")
        packet = (np.zeros_like(indata) if self.muted else indata).tobytes()
        try:
            self._loop.call_soon_threadsafe(self._enqueue_packet, packet)
        except RuntimeError:
            self._active = False

    def _enqueue_packet(self, packet):
        if not self._active:
            return
        if self._queue.full():
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            self._queue.put_nowait(packet)
        except asyncio.QueueFull:
            pass

    async def recv(self):
        if not self._active:
            raise asyncio.CancelledError
        data = await self._queue.get()
        samples = np.frombuffer(data, dtype=np.int16)
        frame = av.AudioFrame.from_ndarray(
            samples.reshape(1, -1),
            format="s16",
            layout="stereo" if self.channels == 2 else "mono",
        )
        frame.sample_rate = self.sample_rate
        frame.pts = self._sample_count
        frame.time_base = Fraction(1, self.sample_rate)
        self._sample_count += len(samples) // self.channels
        return frame

    def stop(self):
        if not self._active and self._stream is None:
            return
        self._active = False
        stream, self._stream = self._stream, None
        if stream:
            try:
                stream.stop()
            finally:
                stream.close()
        super().stop()

class CallManager(QObject):
    incoming_call = pyqtSignal(str)
    call_accepted = pyqtSignal()
    call_ended = pyqtSignal()
    participant_joined = pyqtSignal(str)
    participant_left = pyqtSignal(str)
    mute_state_changed = pyqtSignal(str, bool)
    error_occurred = pyqtSignal(str)

    def __init__(self, room_code: str, user_uuid: str, ws, loop, parent=None,
                 audio_input_device="default", audio_output_device="default"):
        super().__init__(parent)
        self.room_code = room_code
        self.user_uuid = user_uuid
        self.ws = ws
        self.loop = loop
        self.pc = None
        self.local_stream = None
        self.remote_tracks = {}
        self.is_initiator = False
        self.is_muted = False
        self.is_deafened = False
        self.participants = set()
        self.call_active = False
        self.relay = MediaRelay()
        self.audio_input_device = audio_input_device
        self.audio_output_device = audio_output_device
        self.mic_track = None
        self.output_stream = None
        self.output_task = None
        self._ending = False
        self.peer_uuid = None
        self._last_connection_state = None
        self.media_players = []
        self._disconnect_task = None

    def _run_coro(self, coro):
        if self.loop is None or self.loop.is_closed():
            if hasattr(coro, "close"):
                coro.close()
            print("[CallManager] Event loop is unavailable")
            return None
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    async def _send_signal(self, payload):
        if self.ws is None:
            return
        try:
            await self.ws.send(json.dumps(payload))
        except Exception as exc:
            self.error_occurred.emit(f"Не удалось отправить сигнал звонка: {safe_error_text(exc)}")

    def start_call(self, peer_uuid):
        if self._ending or not peer_uuid:
            return
        self.is_initiator = True
        self.peer_uuid = peer_uuid
        self._run_coro(self._create_offer(peer_uuid))

    def join_call(self, peer_uuid):
        self.is_initiator = False
        self.peer_uuid = peer_uuid
        self._run_coro(self._send_signal({"type": "call_join"}))

    def end_call(self, notify_server=True):
        if self._ending:
            return
        self._ending = True
        self.call_active = False
        if self.mic_track:
            self.mic_track.stop()
            self.mic_track = None
        if self.output_task and not self.output_task.done() and self.loop and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self.output_task.cancel)
        if self.output_stream:
            try:
                self.output_stream.stop()
                self.output_stream.close()
            except Exception:
                pass
            self.output_stream = None
        if self._disconnect_task and not self._disconnect_task.done() and self.loop and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self._disconnect_task.cancel)
        self._disconnect_task = None
        if self.pc:
            pc, self.pc = self.pc, None
            self._run_coro(pc.close())
        for player in self.media_players:
            for track in (getattr(player, "audio", None), getattr(player, "video", None)):
                if track:
                    try:
                        track.stop()
                    except Exception:
                        pass
        self.media_players.clear()
        if notify_server:
            self._run_coro(self._send_signal({"type": "call_end"}))
        self.call_ended.emit()

    def set_mute(self, muted: bool):
        self.is_muted = bool(muted)
        if self.mic_track:
            self.mic_track.muted = self.is_muted
        msg_type = "call_mute" if self.is_muted else "call_unmute"
        self._run_coro(self._send_signal({"type": msg_type}))

    def set_deafened(self, deafened: bool):
        self.is_deafened = bool(deafened)

    async def _play_audio_track(self, track):
        if not self.audio_output_device:
            print("[CallManager] No output device specified, skipping playback")
            return

        try:
            devices = sd.query_devices()
            device_id = sd.default.device[1]
            selected = str(self.audio_output_device or "default")
            if selected.lower() != "default":
                if selected.startswith("pa:"):
                    parts = selected.split(":")
                    if len(parts) >= 4:
                        host_index, wanted_name, occurrence = int(parts[1]), ":".join(parts[2:-1]), int(parts[-1])
                        matches = [i for i, dev in enumerate(devices) if int(dev.get("hostapi", -1)) == host_index and dev.get("name") == wanted_name]
                        if 0 <= occurrence < len(matches) and int(devices[matches[occurrence]].get("max_output_channels", 0)) > 0:
                            device_id = matches[occurrence]
                else:
                    for i, dev in enumerate(devices):
                        if selected.casefold() in str(dev.get("name", "")).casefold() and int(dev.get("max_output_channels", 0)) > 0:
                            device_id = i
                            break
            print(f"[CallManager] Using output device: {devices[device_id]['name']}")
        except Exception as e:
            print(f"[CallManager] Error querying audio devices: {safe_error_text(e)}")
            device_id = sd.default.device[1]

        sample_rate = 48000
        channels = 1
        dtype = 'int16'

        try:
            self.output_stream = sd.OutputStream(
                samplerate=sample_rate,
                channels=channels,
                dtype=dtype,
                device=device_id,
                blocksize=960,
                latency='low'
            )
            self.output_stream.start()
            print("[CallManager] Audio output stream started")
        except Exception as e:
            print(f"[CallManager] Failed to start output stream: {safe_error_text(e)}")
            return

        try:
            while True:
                frame = await track.recv()
                if frame is None:
                    break
                if self.is_deafened:
                    audio_data = np.zeros(frame.samples * max(1, len(frame.layout.channels)), dtype=np.int16)
                else:
                    audio_data = frame.to_ndarray().reshape(-1)
                if self.output_stream and self.output_stream.active:
                    await asyncio.to_thread(self.output_stream.write, audio_data)
                else:
                    break
        except asyncio.CancelledError:
            print("[CallManager] Audio playback task cancelled")
        except Exception as e:
            print(f"[CallManager] Error during audio playback: {safe_error_text(e)}")
        finally:
            if self.output_stream:
                self.output_stream.stop()
                self.output_stream.close()
                self.output_stream = None
            print("[CallManager] Audio output stream closed")

    async def handle_offer(self, sdp: str, sender_uuid: str):
        if self._ending or not sender_uuid:
            return
        self.peer_uuid = sender_uuid
        if not self.pc:
            await self._create_peer_connection()
        await self.pc.setRemoteDescription(RTCSessionDescription(sdp, "offer"))
        answer = await self.pc.createAnswer()
        await self.pc.setLocalDescription(answer)
        await self._send_signal({
            "type": "call_answer",
            "target": sender_uuid,
            "sdp": self.pc.localDescription.sdp,
            "type_sdp": self.pc.localDescription.type,
        })

    async def handle_answer(self, sdp: str):
        if self.pc and not self._ending:
            await self.pc.setRemoteDescription(RTCSessionDescription(sdp, "answer"))

    async def _create_peer_connection(self):
        ice_servers = [RTCIceServer(urls="stun:stun.l.google.com:19302")]
        turn_urls = [u.strip() for u in os.getenv("ROBLOX_CHAT_TURN_URL", "").split(",") if u.strip()]
        if turn_urls:
            ice_servers.append(RTCIceServer(
                urls=turn_urls,
                username=os.getenv("ROBLOX_CHAT_TURN_USERNAME") or None,
                credential=os.getenv("ROBLOX_CHAT_TURN_PASSWORD") or None,
            ))
        self.pc = RTCPeerConnection(configuration=RTCConfiguration(iceServers=ice_servers))

        self.mic_track = None
        if self.audio_input_device:
            try:
                self.mic_track = MicrophoneAudioTrack(self.audio_input_device, loop=asyncio.get_running_loop())
                self.mic_track.muted = self.is_muted
                self.pc.addTrack(self.mic_track)
                print(f"[CallManager] Microphone started on device: {self.audio_input_device}")
            except Exception as e:
                print(f"[CallManager] Failed to start microphone: {safe_error_text(e)}")
                self.mic_track = None
        else:
            print("[CallManager] No input device specified, audio will be silent")

        @self.pc.on("track")
        def on_track(track):
            self.remote_tracks[track.id] = track
            print(f"[CallManager] Track received: {track.kind}")
            if track.kind == "audio" and self.audio_output_device:
                self.output_task = asyncio.create_task(self._play_audio_track(track))

        @self.pc.on("connectionstatechange")
        def on_connectionstatechange():
            state = self.pc.connectionState
            previous = self._last_connection_state
            self._last_connection_state = state
            print(f"[CallManager] Connection state: {state}")
            if state == "connected":
                if self._disconnect_task and not self._disconnect_task.done():
                    self._disconnect_task.cancel()
                self._disconnect_task = None
                self.call_active = True
                if previous != "connected":
                    self.call_accepted.emit()
            elif state == "disconnected":
                self.call_active = False
                if self._disconnect_task is None or self._disconnect_task.done():
                    self._disconnect_task = asyncio.create_task(self._confirm_disconnect())
            elif state in {"failed", "closed"}:
                self.call_active = False
                if self._disconnect_task and not self._disconnect_task.done():
                    self._disconnect_task.cancel()
                self._disconnect_task = None
                if not self._ending:
                    self.call_ended.emit()

    async def _confirm_disconnect(self):
        try:
            await asyncio.sleep(8)
            if self.pc and self.pc.connectionState == "disconnected" and not self._ending:
                self.call_ended.emit()
        except asyncio.CancelledError:
            pass

    async def _create_offer(self, target_uuid):
        await self._create_peer_connection()
        offer = await self.pc.createOffer()
        await self.pc.setLocalDescription(offer)
        await self._send_signal({
            "type": "call_offer",
            "target": target_uuid,
            "sdp": self.pc.localDescription.sdp,
            "type_sdp": self.pc.localDescription.type,
        })

    async def _create_answer(self):
        return

    def add_video_track(self):
        if self._ending:
            return

        def open_camera():
            candidates = ["video=Integrated Camera", "video=USB Camera", "default"]
            for device in candidates:
                try:
                    player = MediaPlayer(
                        device,
                        format="dshow" if sys.platform.startswith("win") else "v4l2",
                        options={"framerate": "30", "video_size": "1280x720"},
                    )
                    if player.video:
                        self.media_players.append(player)
                        self._run_coro(self._add_media_track(player.video))
                        return
                except Exception as exc:
                    print(f"[CallManager] Camera {device} unavailable: {safe_error_text(exc)}")
            self.error_occurred.emit("Не удалось открыть камеру")

        threading.Thread(target=open_camera, name="CallCameraInit", daemon=True).start()

    def add_screen_track(self):
        if self._ending:
            return

        def open_desktop():
            try:
                if sys.platform.startswith("win"):
                    player = MediaPlayer("desktop", format="gdigrab", options={"framerate": "15"})
                else:
                    player = MediaPlayer("default", format="x11grab", options={"framerate": "15"})
                if player.video:
                    self.media_players.append(player)
                    self._run_coro(self._add_media_track(player.video))
                else:
                    self.error_occurred.emit("Не удалось получить видеопоток экрана")
            except Exception as exc:
                self.error_occurred.emit(f"Ошибка демонстрации экрана: {safe_error_text(exc)}")

        threading.Thread(target=open_desktop, name="CallScreenInit", daemon=True).start()

    async def _add_media_track(self, track):
        if not self.pc or self._ending:
            return
        self.pc.addTrack(track)
        await self._renegotiate()

    async def _renegotiate(self):
        if not self.pc or self.pc.connectionState != "connected":
            print("[CallManager] Cannot renegotiate: not connected")
            return
        offer = await self.pc.createOffer()
        await self.pc.setLocalDescription(offer)
        try:
            data = json.dumps({
                "type": "call_offer",
                "target": self.peer_uuid,
                "sdp": self.pc.localDescription.sdp,
                "type_sdp": offer.type
            })
        except Exception as e:
            print(f"JSON serialization error in _renegotiate: {safe_error_text(e)}")
            return
        self._run_coro(self.ws.send(data))
