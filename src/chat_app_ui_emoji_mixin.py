from PyQt5.QtWidgets import *
from PyQt5.QtCore import *
from PyQt5.QtGui import *
from .chat_app_ui_components import _OutlinedEmojiButton, _split_emoji_clusters


class ChatAppUIEmojiMixin:
    def _close_emoji_menu_animated(self):
        menu = getattr(self, "_emoji_menu", None)
        if menu is None or getattr(self, "_emoji_menu_closing", False):
            return
        try:
            if not menu.isVisible():
                self._emoji_menu_hidden(menu)
                return
            self._emoji_menu_closing = True
            animation = QPropertyAnimation(menu, b"windowOpacity", menu)
            animation.setDuration(140)
            animation.setStartValue(menu.windowOpacity())
            animation.setEndValue(0.0)
            animation.setEasingCurve(QEasingCurve.InCubic)
            self._emoji_menu_animation = animation
            animation.finished.connect(menu.close)
            animation.start()
        except RuntimeError:
            self._emoji_menu_hidden(menu)

    def _emoji_menu_hidden(self, menu):
        if getattr(self, "_emoji_menu", None) is menu:
            self._emoji_menu = None
            self._emoji_menu_closing = False
            self._emoji_menu_animation = None

    def _insert_emoji_and_close(self, emoji, menu):
        editor = getattr(self, "input_field", None)
        if editor is not None:
            editor.insertPlainText(str(emoji))
            editor.setFocus(Qt.OtherFocusReason)
        if getattr(self, "_emoji_menu", None) is menu:
            self._close_emoji_menu_animated()

    def toggle_emoji_menu(self):
        current = getattr(self, "_emoji_menu", None)
        if current is not None:
            try:
                if current.isVisible():
                    self._close_emoji_menu_animated()
                    return
            except RuntimeError:
                self._emoji_menu_hidden(current)

        menu = QFrame(self, Qt.Popup | Qt.FramelessWindowHint)
        self._emoji_menu = menu
        self._emoji_menu_closing = False
        menu.setObjectName("EmojiPopup")
        menu.setAttribute(Qt.WA_DeleteOnClose, True)
        menu.setWindowOpacity(0.0)
        menu.setStyleSheet("#EmojiPopup { background: #171923; color: white; border: 1px solid rgba(226,209,137,180); border-radius: 10px; }")
        menu.destroyed.connect(lambda _=None, m=menu: self._emoji_menu_hidden(m))

        scroll = QScrollArea(menu)
        scroll.setWidgetResizable(True)
        scroll.setFocusPolicy(Qt.NoFocus)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.verticalScrollBar().setStyleSheet("QScrollBar:vertical { border:none; background:#171923; width:8px; } QScrollBar::handle:vertical { background:#8f8050; min-height:20px; border-radius:4px; } QScrollBar::handle:vertical:hover { background:#E2D189; } QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0px; } QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background:none; }")
        container = QWidget()
        container.setStyleSheet("background: transparent; color: white;")
        grid = QGridLayout(container)
        grid.setSpacing(3)
        grid.setContentsMargins(5, 5, 5, 5)
        all_emojis = "😀😁😂🤣😃😄😅😆😉😊😋😎😍😘🥰😗😙😚☺️🙂🤗🤩🤔🤨😐😑😶🙄😏😣😥😮🤐😯😪😫🥱😴😌😛😜😝🤤😒😓😔😕🙃🤑😲☹️🙁😖😞😟😤😢😭😦😧😨😩🤯😬😰😱🥵🥶😳🤪😵😡😠🤬😷🤒🤕🤢🤮🤧😇🥳🥺🤠🤡🤥🤫🤭🧐🤓😈👿👹👺💀👻👽🤖💩😺😸😹😻😼😽🙀😿😾🙈🙉🙊💥🔥💫⭐🌟✨⚡☄️☀️🌤️⛅🌥️🌦️☁️🌧️⛈️🌩️⚡❄️☃️⛄🌊💨🌬️🌫️🌪️🌡️🍇🍈🍉🍊🍋🍌🍍🥭🍎🍏🍑🍒🍓🥝🍅🥥🥑🥦🥬🥒🌶️🌽🥕🥔🍠🥐🍞🥖🥨🥯🥞🧀🍖🥩🍗🥓🍔🍟🍕🌭🥪🌮🌯🥙🍳🥘🍲🥣🥗🍿🧂🥫⚽🏀🏈⚾🥎🎾🏐🏉🎱🏓🏸🥅🏒🏑🏏🥍🏹🎣🤿🥊🥋⛸️🎿🛷🛹🚣🏊🏄🏌️🏇🚴🚵🏎️🏍️🤸🤼🤽🤾🧗🧘🕹️🎮🕹️🎰🎲🎯🎳🎮👾🎹🎸🎺🎻🥁📱💻🖥️⌨️🖱️🖨️💽💾💿📀🎥🎞️📽️🎬🎭🎫🎟️🏆🏅🥇🥈🥉📢📣🔔🔕🎼🎵🎶🎙️👂👀👁️❤️🧡💛💚💙💜🖤🤍🤎💔❣️💕💞💓💗💖💘💝💟☮️✝️☪️🕉️☸️✡️🔯🕎☯️☦️🛐⛎♈♉♊♋♌♍♎♏♐♑♒♓🆔⚛️🉑☢️☣️📴📳🈶🈚🈸🈺🈷️✴️🆚💮🉐㊙️㊗️🈴🈵🈹🈺🌓🌔🌕🌖🌗🌘🌙🌚🌛🌜🌡️☀️⭐🌟☁️⛅🌀🌈🌂☔⚡❄️🚀🛸🛰️🌑🪐🌠🌌⚓⚓🛸🛶🛸🚜🚑🚒🚜⚙️⚒️🛠️⛏️🔩🔧🔩⛓️🔫💣🧨🔪🗡️⚔️🛡️🚬⚰️⚱️🏺🔮📿🧿💈⚗️🔭🔬🕳️💊💉🩸🩹🏷️🔖🧹🧺🧼🪒🚿🛀🧼"
        emoji_items = list(dict.fromkeys(_split_emoji_clusters(all_emojis)))
        columns = 7
        for i, emoji in enumerate(emoji_items):
            btn = _OutlinedEmojiButton(emoji, container)
            btn.clicked.connect(lambda _, c=emoji, m=menu: self._insert_emoji_and_close(c, m))
            grid.addWidget(btn, i // columns, i % columns)
        scroll.setWidget(container)
        menu_layout = QVBoxLayout(menu)
        menu_layout.setContentsMargins(0, 0, 0, 0)
        menu_layout.addWidget(scroll)

        window_origin = self.mapToGlobal(QPoint(0, 0))
        chat_bounds = QRect(window_origin, self.size()).adjusted(8, 8, -8, -8)
        menu_width = max(1, min(300, chat_bounds.width()))
        menu_height = max(1, min(250, chat_bounds.height()))
        menu.setFixedSize(menu_width, menu_height)

        button_origin = self.emoji_btn.mapToGlobal(QPoint(0, 0))
        button_rect = QRect(button_origin, self.emoji_btn.size())
        max_x = chat_bounds.right() - menu_width + 1
        max_y = chat_bounds.bottom() - menu_height + 1
        x = button_rect.center().x() - menu_width // 2
        x = max(chat_bounds.left(), min(x, max_x))

        y = button_rect.top() - menu_height - 8
        if y < chat_bounds.top():
            y = button_rect.bottom() + 9
        y = max(chat_bounds.top(), min(y, max_y))
        menu.move(x, y)
        menu.show()
        menu.raise_()

        animation = QPropertyAnimation(menu, b"windowOpacity", menu)
        animation.setDuration(180)
        animation.setStartValue(0.0)
        animation.setEndValue(1.0)
        animation.setEasingCurve(QEasingCurve.OutCubic)
        self._emoji_menu_animation = animation
        animation.start()
