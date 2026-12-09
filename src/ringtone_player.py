from pathlib import Path

from PyQt5.QtCore import QTimer, QUrl
from PyQt5.QtMultimedia import QSoundEffect
from PyQt5.QtCore import QFile


class RingtonePlayer:
    def __init__(self, sound_path, pause_ms=2000):
        self.effect = QSoundEffect()
        resolved_url = QUrl(sound_path)
        if sound_path.startswith("qrc:/"):
            resource_path = ":" + sound_path[4:]
            if not QFile.exists(resource_path):
                local_wav = Path(__file__).resolve().parent.parent / "ringtone.wav"
                if local_wav.is_file():
                    resolved_url = QUrl.fromLocalFile(str(local_wav))
                else:
                    resolved_url = QUrl()
        self.effect.setSource(resolved_url)
        self.effect.setVolume(0.5)
        self.is_playing = False
        self.active = False
        self.available = not resolved_url.isEmpty()
        self.pause_timer = QTimer()
        self.pause_timer.setSingleShot(True)
        self.pause_timer.timeout.connect(self._play)
        self.pause_duration_ms = max(250, int(pause_ms))
        self.effect.playingChanged.connect(self._on_playing_changed)

    def start(self):
        if not self.available:
            return
        self.active = True
        self._play()

    def stop(self):
        self.active = False
        self.effect.stop()
        self.pause_timer.stop()
        self.is_playing = False

    def _play(self):
        if self.active and self.available:
            self.is_playing = True
            self.effect.play()

    def _on_playing_changed(self):
        if not self.effect.isPlaying() and self.is_playing and self.active:
            self.is_playing = False
            self.pause_timer.start(self.pause_duration_ms)

