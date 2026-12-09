import unicodedata
from PyQt5.QtWidgets import *
from PyQt5.QtCore import *
from PyQt5.QtGui import *

def _split_emoji_clusters(text):
    clusters = []
    current = ""
    join_next = False

    def _flush():
        nonlocal current
        if current:
            clusters.append(current)
            current = ""

    for char in text:
        cp = ord(char)
        is_variation = cp in (0xFE0E, 0xFE0F)
        is_modifier = 0x1F3FB <= cp <= 0x1F3FF
        is_tag = 0xE0020 <= cp <= 0xE007F
        is_combining = unicodedata.combining(char) != 0 or cp == 0x20E3

        if not current:
            current = char
        elif cp == 0x200D:
            current += char
            join_next = True
        elif join_next:
            current += char
            join_next = False
        elif is_variation or is_modifier or is_tag or is_combining:
            current += char
        elif 0x1F1E6 <= cp <= 0x1F1FF:
            regional_count = sum(0x1F1E6 <= ord(part) <= 0x1F1FF for part in current)
            if regional_count == 1 and regional_count == len(current):
                current += char
            else:
                _flush()
                current = char
        else:
            _flush()
            current = char

    _flush()
    return clusters


class _OutlinedEmojiButton(QPushButton):

    _pixmap_cache = {}
    _cache_limit = 512

    def __init__(self, emoji, parent=None):
        super().__init__("", parent)
        self._emoji = emoji
        self._emoji_pixmap = self._get_emoji_pixmap(emoji, self.devicePixelRatioF())
        self.setFixedSize(35, 35)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setMouseTracking(True)
        self.setToolTip(emoji)
        self.setAccessibleName(emoji)
        self.setAttribute(Qt.WA_Hover, True)

    @classmethod
    def _get_emoji_pixmap(cls, emoji, device_ratio=1.0):
        ratio = max(1.0, min(3.0, float(device_ratio or 1.0)))
        key = (emoji, round(ratio, 2))
        cached = cls._pixmap_cache.get(key)
        if cached is not None:
            return cached

        side = max(32, int(round(32 * ratio)))
        image = QImage(side, side, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)

        painter = QPainter(image)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        font = QFont("Segoe UI Emoji")
        font.setPixelSize(max(18, int(round(25 * ratio))))
        font.setStyleStrategy(QFont.PreferAntialias)
        painter.setFont(font)
        painter.setPen(QColor(255, 255, 255))
        painter.drawText(image.rect().adjusted(1, 0, -1, 0), Qt.AlignCenter, emoji)
        painter.end()

        outline = QImage(side, side, QImage.Format_ARGB32_Premultiplied)
        outline.fill(Qt.transparent)
        outline_painter = QPainter(outline)
        radius = max(1, int(round(0.9 * ratio)))
        for dy in range(-radius, radius + 1):
            for dx in range(-radius, radius + 1):
                if dx == 0 and dy == 0:
                    continue
                if dx * dx + dy * dy <= radius * radius + 1:
                    outline_painter.drawImage(dx, dy, image)
        outline_painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
        outline_painter.fillRect(outline.rect(), QColor(0, 0, 0, 255))
        outline_painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        outline_painter.drawImage(0, 0, image)
        outline_painter.end()

        pixmap = QPixmap.fromImage(outline)
        if len(cls._pixmap_cache) >= cls._cache_limit:
            cls._pixmap_cache.clear()
        cls._pixmap_cache[key] = pixmap
        return pixmap

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        if self.isDown():
            background = QColor(226, 209, 137, 88)
            border = QColor(226, 209, 137, 155)
        elif self.underMouse():
            background = QColor(226, 209, 137, 45)
            border = QColor(226, 209, 137, 100)
        else:
            background = QColor(0, 0, 0, 0)
            border = QColor(0, 0, 0, 0)

        if background.alpha() or border.alpha():
            painter.setPen(QPen(border, 1))
            painter.setBrush(background)
            painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 7, 7)

        pixmap = self._emoji_pixmap
        if not pixmap.isNull():
            side = min(28.0, float(self.width() - 6), float(self.height() - 6))
            target = QRectF((self.width() - side) / 2.0,
                            (self.height() - side) / 2.0, side, side)
            painter.drawPixmap(target, pixmap, QRectF(pixmap.rect()))
        painter.end()


class SmoothChatScrollBar(QScrollBar):

    def __init__(self, orientation, scroll_area):
        super().__init__(orientation, scroll_area)
        self._scroll_area = scroll_area
        self._smooth_animation = None
        self._smooth_target = self.value()

        self._opacity_effect = QGraphicsOpacityEffect(self)
        self._opacity_effect.setOpacity(0.72)
        self.setGraphicsEffect(self._opacity_effect)
        self._opacity_animation = None

        self.sliderPressed.connect(self.stop_smooth_scroll)

    def pending_value(self):
        animation = self._smooth_animation
        if animation is not None and animation.state() == QAbstractAnimation.Running:
            return int(round(animation.endValue()))
        return self.value()

    def smooth_to(self, target, duration=190):
        target = max(self.minimum(), min(self.maximum(), int(round(target))))
        start = self.value()
        previous = self._smooth_animation
        if previous is not None:
            previous.stop()
            previous.deleteLater()
            self._smooth_animation = None

        self._smooth_target = target
        if target == start:
            return

        animation = QPropertyAnimation(self, b"value", self)
        animation.setDuration(max(90, int(duration)))
        animation.setStartValue(start)
        animation.setEndValue(target)
        animation.setEasingCurve(QEasingCurve.OutCubic)
        animation.finished.connect(lambda current=animation: self._smooth_finished(current))
        self._smooth_animation = animation
        animation.start()

    def _smooth_finished(self, animation):
        if self._smooth_animation is animation:
            self._smooth_target = self.value()
            self._smooth_animation = None

    def stop_smooth_scroll(self):
        animation = self._smooth_animation
        if animation is not None:
            animation.stop()
            animation.deleteLater()
        self._smooth_animation = None
        self._smooth_target = self.value()

    def _animate_opacity(self, target):
        previous = self._opacity_animation
        if previous is not None:
            previous.stop()
            previous.deleteLater()
        animation = QPropertyAnimation(self._opacity_effect, b"opacity", self)
        animation.setDuration(150)
        animation.setStartValue(self._opacity_effect.opacity())
        animation.setEndValue(float(target))
        animation.setEasingCurve(QEasingCurve.OutCubic)
        self._opacity_animation = animation
        animation.start()

    def enterEvent(self, event):
        self._animate_opacity(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._animate_opacity(0.72)
        super().leaveEvent(event)

    def wheelEvent(self, event):
        if self._scroll_area._animate_wheel_event(event):
            return
        super().wheelEvent(event)


class SmoothChatScrollArea(QScrollArea):

    def __init__(self, parent=None):
        super().__init__(parent)
        self._chat_bar = SmoothChatScrollBar(Qt.Vertical, self)
        self.setVerticalScrollBar(self._chat_bar)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._chat_bar.setSingleStep(42)

    def _animate_wheel_event(self, event):
        bar = self.verticalScrollBar()
        pixel_delta = event.pixelDelta().y()
        angle_delta = event.angleDelta().y()

        if pixel_delta:
            movement = -pixel_delta
            duration = 125
        elif angle_delta:
            movement = -(angle_delta / 120.0) * bar.singleStep() * 3
            duration = 185
        else:
            return False

        target = bar.pending_value() + movement
        target = max(bar.minimum(), min(bar.maximum(), int(round(target))))
        bar.smooth_to(target, duration)
        event.accept()
        return True

    def wheelEvent(self, event):
        if not self._animate_wheel_event(event):
            super().wheelEvent(event)


class _StartupUpdateSpinner(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._angle = 0
        self.setFixedSize(42, 42)
        self._timer = QTimer(self)
        self._timer.setInterval(24)
        self._timer.timeout.connect(self._advance)
        self._timer.start()

    def _advance(self):
        self._angle = (self._angle + 8) % 360
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(5, 5, self.width() - 10, self.height() - 10)
        background_pen = QPen(QColor(226, 209, 137, 38), 3.5, Qt.SolidLine, Qt.RoundCap)
        painter.setPen(background_pen)
        painter.drawArc(rect, 0, 360 * 16)
        active_pen = QPen(QColor(226, 209, 137, 245), 3.5, Qt.SolidLine, Qt.RoundCap)
        painter.setPen(active_pen)
        painter.drawArc(rect, int(-self._angle * 16), int(-250 * 16))
