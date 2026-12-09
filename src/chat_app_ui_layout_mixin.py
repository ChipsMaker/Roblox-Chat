from PyQt5.QtWidgets import *
from PyQt5.QtCore import *
from PyQt5.QtGui import *
from .drag_overlay import DragOverlay
from .chat_app_ui_components import SmoothChatScrollArea, SmoothChatScrollBar, _StartupUpdateSpinner
from .config import MESSAGE_MAX_CHARACTERS


class GrowingChatInput(QPlainTextEdit):

    sendRequested = pyqtSignal()
    heightChanged = pyqtSignal(int)

    MIN_EDITOR_HEIGHT = 28
    MAX_EDITOR_HEIGHT = 112
    MAX_VISIBLE_LINES = 6
    HEIGHT_PADDING = 8

    def __init__(self, parent=None):
        super().__init__(parent)
        self._height_update_pending = False
        self._last_reported_height = None
        self._placeholder_text = ""
        self._vertical_viewport_margin = None
        self.setObjectName("chatMessageInput")
        self.setFrameShape(QFrame.NoFrame)
        self.setContentsMargins(0, 0, 0, 0)

        self._placeholder_label = QLabel(self.viewport())
        self._placeholder_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self._placeholder_label.setContentsMargins(4, 0, 4, 0)
        self._placeholder_label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._placeholder_label.setStyleSheet(
            "QLabel { color: rgba(255,255,255,132); background: transparent; "
            "border: none; font-size: 13px; }"
        )
        self._placeholder_label.setGeometry(self.viewport().rect())
        self.viewport().installEventFilter(self)

        self.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setTabChangesFocus(True)
        self.setMinimumHeight(self.MIN_EDITOR_HEIGHT)
        self.setMaximumHeight(self.MAX_EDITOR_HEIGHT)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.document().setDocumentMargin(0)

        self._height_update_timer = QTimer(self)
        self._height_update_timer.setSingleShot(True)
        self._height_update_timer.setInterval(12)
        self._height_update_timer.timeout.connect(self._update_editor_height)

        try:
            self.document().documentLayout().documentSizeChanged.connect(
                self._on_document_size_changed
            )
        except (AttributeError, TypeError):
            pass
        self.verticalScrollBar().rangeChanged.connect(self._on_scroll_range_changed)

        self.textChanged.connect(self._enforce_limit_and_schedule_resize)
        self.textChanged.connect(self._sync_placeholder_visibility)
        self._sync_placeholder_visibility()
        self._schedule_height_update()

    def setPlaceholderText(self, text):
        self._placeholder_text = str(text or "")
        self._placeholder_label.setText(self._placeholder_text)
        self._sync_placeholder_visibility()

    def placeholderText(self):
        return self._placeholder_text

    def _sync_placeholder_visibility(self):
        if not hasattr(self, "_placeholder_label"):
            return
        self._placeholder_label.setGeometry(self.viewport().rect())
        self._placeholder_label.setVisible(
            self.document().isEmpty() and bool(self._placeholder_text)
        )
        if self._placeholder_label.isVisible():
            self._placeholder_label.raise_()

    def eventFilter(self, watched, event):
        if watched is self.viewport() and event.type() == QEvent.Resize:
            self._placeholder_label.setGeometry(self.viewport().rect())
            self._schedule_height_update()
        return super().eventFilter(watched, event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if (event.type() in (QEvent.FontChange, QEvent.StyleChange)
                and hasattr(self, "_height_update_timer")):
            self._schedule_height_update()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if event.modifiers() & Qt.ShiftModifier:
                super().keyPressEvent(event)
            else:
                self.sendRequested.emit()
                event.accept()
            return
        super().keyPressEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._schedule_height_update()

    def _on_document_size_changed(self, *_args):
        self._schedule_height_update()

    def _on_scroll_range_changed(self, *_args):
        self._schedule_height_update()

    def _enforce_limit_and_schedule_resize(self):
        text = self.toPlainText()
        if len(text) > MESSAGE_MAX_CHARACTERS:
            self.blockSignals(True)
            self.setPlainText(text[:MESSAGE_MAX_CHARACTERS])
            cursor = self.textCursor()
            cursor.movePosition(QTextCursor.End)
            self.setTextCursor(cursor)
            self.blockSignals(False)
        self._sync_placeholder_visibility()
        self._schedule_height_update()

    def _schedule_height_update(self):
        if not hasattr(self, "_height_update_timer"):
            return
        self._height_update_timer.start()

    def _visual_line_count(self):
        total = 0
        block = self.document().begin()
        while block.isValid():
            layout = block.layout()
            count = layout.lineCount() if layout is not None else 0
            total += max(1, int(count))
            block = block.next()

        line_height = max(1.0, float(self.fontMetrics().lineSpacing()))
        laid_out_height = float(self.document().documentLayout().documentSize().height())
        if laid_out_height > 0:
            total = max(total, int((laid_out_height + line_height * 0.35) / line_height))
        return max(1, total)

    def _set_vertical_text_centering(self, line_count, line_height):
        if line_count <= 1:
            margin = max(0, int((self.height() - line_height) / 2.0))
        else:
            margin = 0
        if margin == self._vertical_viewport_margin:
            return
        self._vertical_viewport_margin = margin
        self.setViewportMargins(0, margin, 0, margin)

    def _update_editor_height(self):
        try:
            line_height = max(1.0, float(self.fontMetrics().lineSpacing()))
            visual_lines = self._visual_line_count()

            desired_scroll_policy = (
                Qt.ScrollBarAsNeeded
                if visual_lines > self.MAX_VISIBLE_LINES
                else Qt.ScrollBarAlwaysOff
            )
            if self.verticalScrollBarPolicy() != desired_scroll_policy:
                self.setVerticalScrollBarPolicy(desired_scroll_policy)
            visible_lines = min(visual_lines, self.MAX_VISIBLE_LINES)
            max_height = min(
                self.MAX_EDITOR_HEIGHT,
                max(self.MIN_EDITOR_HEIGHT,
                    int(line_height * self.MAX_VISIBLE_LINES + self.HEIGHT_PADDING + 0.5)),
            )
            desired = int(line_height * visible_lines + self.HEIGHT_PADDING + 0.5)
            desired = max(self.MIN_EDITOR_HEIGHT, min(max_height, desired))

            if desired != self.height():
                self.setFixedHeight(desired)
            self._set_vertical_text_centering(visual_lines, line_height)

            if desired != self._last_reported_height:
                self._last_reported_height = desired
                self.heightChanged.emit(desired)
        except (RuntimeError, TypeError, ValueError):
            pass


class ChatAppUILayoutMixin:
    def show_update_check_overlay(self):
        self._startup_update_gate_active = True
        self._update_gate_release_pending = False
        if hasattr(self, "main_frame"):
            self.main_frame.setEnabled(False)

        overlay = getattr(self, "_update_check_overlay", None)
        if overlay is None:
            overlay = QFrame(self)
            overlay.setObjectName("StartupUpdateOverlay")
            overlay.setAttribute(Qt.WA_StyledBackground, True)
            overlay.setStyleSheet("""
                QFrame#StartupUpdateOverlay {
                    background-color: rgba(7, 9, 13, 235);
                    border: 1px solid rgba(226, 209, 137, 55);
                    border-radius: 14px;
                }
                QFrame#StartupUpdateCard {
                    background-color: rgba(18, 19, 23, 248);
                    border: 1px solid rgba(226, 209, 137, 95);
                    border-radius: 16px;
                }
                QLabel#StartupUpdateTitle {
                    color: #F5E6AA; font-size: 15px; font-weight: 600;
                    background: transparent; border: none;
                }
                QLabel#StartupUpdateSubtitle {
                    color: rgba(255,255,255,170); font-size: 11px;
                    background: transparent; border: none;
                }
                QProgressBar#StartupUpdateProgress {
                    border: none; border-radius: 2px; background: rgba(255,255,255,20);
                    max-height: 4px; min-height: 4px; text-align: center;
                }
                QProgressBar#StartupUpdateProgress::chunk {
                    border-radius: 2px; background: #E2D189;
                }
            """)
            overlay.setCursor(Qt.WaitCursor)
            overlay.setFocusPolicy(Qt.StrongFocus)
            outer = QVBoxLayout(overlay)
            outer.setContentsMargins(18, 18, 18, 18)
            outer.setAlignment(Qt.AlignCenter)
            card = QFrame(overlay)
            card.setObjectName("StartupUpdateCard")
            card.setMinimumWidth(280)
            card.setMaximumWidth(330)
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(22, 22, 22, 20)
            card_layout.setSpacing(12)
            spinner = _StartupUpdateSpinner(card)
            card_layout.addWidget(spinner, 0, Qt.AlignHCenter)
            title = QLabel(self._t("Проверка обновлений"), card)
            title.setObjectName("StartupUpdateTitle")
            title.setAlignment(Qt.AlignCenter)
            card_layout.addWidget(title)
            subtitle = QLabel(self._t("Проверяем последнюю версию и обязательные обновления…"), card)
            subtitle.setObjectName("StartupUpdateSubtitle")
            subtitle.setAlignment(Qt.AlignCenter)
            subtitle.setWordWrap(True)
            card_layout.addWidget(subtitle)
            progress = QProgressBar(card)
            progress.setObjectName("StartupUpdateProgress")
            progress.setRange(0, 0)
            progress.setTextVisible(False)
            card_layout.addWidget(progress)
            outer.addWidget(card, 0, Qt.AlignCenter)
            self._update_check_overlay = overlay
            self._update_check_spinner = spinner
            self._update_check_title = title
            self._update_check_subtitle = subtitle
            self._update_check_progress = progress

        overlay.setGeometry(self.rect())
        effect = overlay.graphicsEffect()
        if not isinstance(effect, QGraphicsOpacityEffect):
            effect = QGraphicsOpacityEffect(overlay)
            overlay.setGraphicsEffect(effect)
        effect.setOpacity(0.0)
        overlay.show()
        overlay.raise_()
        animation = QPropertyAnimation(effect, b"opacity", overlay)
        animation.setDuration(220)
        animation.setStartValue(0.0)
        animation.setEndValue(1.0)
        animation.setEasingCurve(QEasingCurve.OutCubic)
        self._update_check_overlay_animation = animation
        animation.start()

    def init_ui(self):
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.resize(400, 320)
        self.move(25, 65)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.main_frame = QFrame()
        self.main_frame.setObjectName("MainFrame")
        self.main_frame.setStyleSheet("""
            #MainFrame {
                background-color: rgba(12, 12, 12, 180);
                border-radius: 14px;
                border: 1px solid rgba(255, 255, 255, 18);
            }
        """)

        flay = QVBoxLayout(self.main_frame)
        flay.setContentsMargins(12, 8, 12, 12)

        header = QHBoxLayout()
        self.info_lbl = QLabel(f"v{self.VERSION}")
        self.info_lbl.setStyleSheet("color: rgba(255,255,255,80); font-size: 10px;")

        self.admin_btn = QPushButton("👥")
        self.admin_btn.setFixedSize(22, 22)
        self._style_icon_button(self.admin_btn, 14)
        self.admin_btn.setToolTip(self._t("Участники комнаты"))
        self.admin_btn.clicked.connect(self.show_admin_menu)

        self.call_btn = QPushButton("📞")
        self.call_btn.setFixedSize(22, 22)
        self._style_icon_button(self.call_btn, 14)
        self.call_btn.setToolTip(self._t("Звонок"))
        self.call_btn.clicked.connect(self.on_call_button_clicked)
        header.addWidget(self.call_btn)

        self.sett_btn = QPushButton("⚙")
        self.sett_btn.setFixedSize(22, 22)
        self._style_icon_button(self.sett_btn, 14)
        self.sett_btn.setToolTip(self._t("Настройки"))
        self.sett_btn.clicked.connect(self.open_settings)

        self.minimize_btn = QPushButton("—")
        self.minimize_btn.setFixedSize(22, 22)
        self._style_icon_button(self.minimize_btn, 16)
        self.minimize_btn.setToolTip(self._t("Свернуть в трей"))
        self.minimize_btn.clicked.connect(self.minimize_to_tray)

        self.close_btn = QPushButton("✕")
        self.close_btn.setFixedSize(22, 22)
        self._style_icon_button(self.close_btn, 16, danger=True)
        self.close_btn.setToolTip(self._t("Закрыть Roblox Chat"))
        self.close_btn.clicked.connect(self.quit_app)

        header.addWidget(self.info_lbl)
        header.addStretch()
        header.addWidget(self.admin_btn)
        header.addSpacing(5)
        header.addWidget(self.sett_btn)
        header.addSpacing(5)
        header.addWidget(self.minimize_btn)
        header.addSpacing(5)
        header.addWidget(self.close_btn)
        flay.addLayout(header)

        self.chat_scroll = SmoothChatScrollArea()
        self.chat_scroll.setWidgetResizable(True)
        self.chat_scroll.setFrameShape(QFrame.NoFrame)
        self.chat_scroll.setStyleSheet("""
            QScrollArea { background: transparent; border: none; }
            QScrollBar:vertical {
                background: rgba(255, 255, 255, 8);
                width: 8px;
                margin: 4px 2px 4px 2px;
                border-radius: 4px;
            }
            QScrollBar::handle:vertical {
                background: rgba(226, 209, 137, 118);
                border: 1px solid rgba(226, 209, 137, 35);
                min-height: 34px;
                border-radius: 3px;
                margin: 0px;
            }
            QScrollBar::handle:vertical:hover {
                background: rgba(245, 226, 157, 205);
                border: 1px solid rgba(255, 239, 185, 125);
            }
            QScrollBar::handle:vertical:pressed {
                background: rgba(226, 209, 137, 245);
                border: 1px solid rgba(255, 245, 205, 190);
            }
            QScrollBar::add-line:vertical,
            QScrollBar::sub-line:vertical {
                height: 0px;
                border: none;
                background: transparent;
            }
            QScrollBar::add-page:vertical,
            QScrollBar::sub-page:vertical {
                background: transparent;
            }
        """)
        self.chat_widget = QWidget()
        self.chat_widget.setStyleSheet("background: transparent;")
        self.chat_layout = QVBoxLayout(self.chat_widget)
        self.chat_layout.setContentsMargins(0, 0, 0, 0)
        self.chat_layout.setSpacing(4)
        self.chat_layout.setAlignment(Qt.AlignTop)
        self.chat_scroll.setWidget(self.chat_widget)
        flay.addWidget(self.chat_scroll, 1)

        self.typing_lbl = QLabel("")
        self.typing_lbl.setStyleSheet("color: rgba(255,255,255,100); font-size: 10px; margin-left: 10px;")
        flay.addWidget(self.typing_lbl)

        self.input_container = QFrame()
        self.input_container.setMinimumHeight(40)
        self.input_container.setMaximumHeight(120)
        self.input_container.setFixedHeight(40)
        self.input_container.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.input_container.setStyleSheet("QFrame { background-color: rgba(0, 0, 0, 190); border: 1px solid rgba(226,209,137,0); border-radius: 9px; }")
        input_lay = QHBoxLayout(self.input_container)
        input_lay.setContentsMargins(8, 4, 5, 4)
        input_lay.setSpacing(4)

        self.attach_btn = QPushButton("🔗")
        self.attach_btn.setFixedSize(32, 32)
        self._style_action_button(self.attach_btn, 20)
        self.attach_btn.setToolTip(self._t("Прикрепить файлы"))
        self.attach_btn.clicked.connect(self.select_file)
        input_lay.addWidget(self.attach_btn)

        self.emoji_btn = QPushButton()
        self.emoji_btn.setFixedSize(32, 32)
        self._style_action_button(self.emoji_btn, 20)
        self.emoji_btn.setContentsMargins(0, 0, 0, 0)
        emoji_icon_image = QPixmap(24, 24)
        emoji_icon_image.fill(Qt.transparent)
        emoji_icon_painter = QPainter(emoji_icon_image)
        emoji_icon_painter.setRenderHint(QPainter.Antialiasing, True)
        emoji_icon_color = QColor("#E2D189")
        emoji_icon_pen = QPen(emoji_icon_color, 1.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        emoji_icon_painter.setPen(emoji_icon_pen)
        emoji_icon_painter.setBrush(Qt.NoBrush)
        emoji_icon_painter.drawEllipse(QRectF(3.5, 3.5, 17, 17))
        emoji_icon_painter.setPen(Qt.NoPen)
        emoji_icon_painter.setBrush(emoji_icon_color)
        emoji_icon_painter.drawEllipse(QRectF(8.1, 8.2, 1.8, 1.8))
        emoji_icon_painter.drawEllipse(QRectF(14.1, 8.2, 1.8, 1.8))
        emoji_smile = QPainterPath()
        emoji_smile.moveTo(7.5, 12.5)
        emoji_smile.quadTo(12.0, 17.0, 16.5, 12.5)
        emoji_icon_painter.setPen(emoji_icon_pen)
        emoji_icon_painter.setBrush(Qt.NoBrush)
        emoji_icon_painter.drawPath(emoji_smile)
        emoji_icon_painter.end()
        self.emoji_btn.setIcon(QIcon(emoji_icon_image))
        self.emoji_btn.setIconSize(QSize(21, 21))
        self.emoji_btn.setToolTip(self._t("Эмодзи"))
        self.emoji_btn.clicked.connect(self.toggle_emoji_menu)
        input_lay.addWidget(self.emoji_btn)

        self.input_field = GrowingChatInput(self.input_container)
        self.input_field.setPlaceholderText(self._t("Нажмите для ввода..."))
        self.input_field.setStyleSheet("""
            QPlainTextEdit {
                color: white; background: transparent; border: none;
                padding: 0px; font-size: 13px;
                selection-background-color: rgba(226,209,137,100);
            }
            QScrollBar:vertical {
                background: rgba(255, 255, 255, 8);
                width: 8px;
                margin: 4px 2px 4px 2px;
                border-radius: 4px;
            }
            QScrollBar::handle:vertical {
                background: rgba(226, 209, 137, 118);
                border: 1px solid rgba(226, 209, 137, 35);
                min-height: 34px;
                border-radius: 3px;
                margin: 0px;
            }
            QScrollBar::handle:vertical:hover {
                background: rgba(245, 226, 157, 205);
                border: 1px solid rgba(255, 239, 185, 125);
            }
            QScrollBar::handle:vertical:pressed {
                background: rgba(226, 209, 137, 245);
                border: 1px solid rgba(255, 245, 205, 190);
            }
            QScrollBar::add-line:vertical,
            QScrollBar::sub-line:vertical {
                height: 0px;
                border: none;
                background: transparent;
            }
            QScrollBar::add-page:vertical,
            QScrollBar::sub-page:vertical {
                background: transparent;
            }
        """)
        self.input_field.setToolTip(
            self._t("Shift+Enter — новая строка · Enter — отправить · максимум 2000 символов")
        )
        self.input_field.sendRequested.connect(self.send_msg)
        self.input_field.heightChanged.connect(
            lambda height: self.input_container.setFixedHeight(max(40, min(120, int(height) + 8)))
        )
        self.input_field.textChanged.connect(self.on_input_changed)
        input_lay.addWidget(self.input_field, 1, Qt.AlignVCenter)

        self.input_count_label = QLabel(f"0/{MESSAGE_MAX_CHARACTERS}")
        self.input_count_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.input_count_label.setMinimumWidth(48)
        self.input_count_label.setStyleSheet("QLabel { color: rgba(226,209,137,190); background: transparent; border: none; font-size: 9px; }")
        self.input_count_label.hide()
        self.input_count_label.setToolTip(self._t("Количество символов в сообщении"))
        input_lay.addWidget(self.input_count_label)

        self.send_btn = QPushButton("➤")
        self.send_btn.setCursor(Qt.PointingHandCursor)
        self.send_btn.setToolTip(self._t("Отправить сообщение"))
        self.send_btn.setStyleSheet("""
            QPushButton { color: white; background: rgba(226,209,137,0); border: 1px solid transparent;
                border-radius: 8px; font-size: 28px; padding: 0 5px 4px 5px; }
            QPushButton:hover { color: #FFF0B0; background: rgba(226,209,137,30); border-color: rgba(226,209,137,75); }
            QPushButton:pressed { color: #E2D189; background: rgba(226,209,137,65); padding-top: 3px; padding-bottom: 1px; }
            QPushButton:disabled { color: rgba(255,255,255,70); background: transparent; }
        """)
        self.send_btn.clicked.connect(self.send_msg)
        input_lay.addWidget(self.send_btn)

        flay.addWidget(self.input_container)
        layout.addWidget(self.main_frame)

        self.drag_overlay = DragOverlay(self.main_frame)
        self.drag_overlay.setGeometry(self.main_frame.rect())

        self.current_dm_target = None
        self.pending_tasks = []
        self.request_focus_signal.connect(self.force_activate)

        def global_hotkey_handler():
            if getattr(self, "_startup_update_gate_active", False):
                return
            if self.settings.get("slash_activation", True):
                self.request_focus_signal.emit()
        for key in ['/', 'numpad /', 'divide', 181, 53]:
            try:
                import keyboard
                keyboard.add_hotkey(key, global_hotkey_handler, suppress=False)
            except:
                continue

        app = QApplication.instance()
        if app is not None and not getattr(self, "_dialog_animation_filter_installed", False):
            app.installEventFilter(self)
            self._dialog_animation_filter_installed = True

        QTimer.singleShot(0, lambda: self._animate_widget_in(self, 240))

    def scroll_chat_to_bottom(self):
        def _animate_scroll():
            try:
                bar = self.chat_scroll.verticalScrollBar()
                target = bar.maximum()
                if isinstance(bar, SmoothChatScrollBar):
                    bar.smooth_to(target, 210)
                else:
                    previous = getattr(self, "_chat_scroll_animation", None)
                    if previous is not None:
                        previous.stop()
                        previous.deleteLater()
                    animation = QPropertyAnimation(bar, b"value", self)
                    animation.setDuration(210)
                    animation.setStartValue(bar.value())
                    animation.setEndValue(target)
                    animation.setEasingCurve(QEasingCurve.OutCubic)
                    self._chat_scroll_animation = animation
                    animation.start()
            except RuntimeError:
                pass
        QTimer.singleShot(0, _animate_scroll)
