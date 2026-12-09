from .chat_app_ui_layout_mixin import ChatAppUILayoutMixin
from .chat_app_ui_interaction_mixin import ChatAppUIInteractionMixin
from .chat_app_ui_emoji_mixin import ChatAppUIEmojiMixin
from .chat_app_ui_file_mixin import ChatAppUIFileMixin
from .chat_app_ui_room_mixin import ChatAppUIRoomMixin


class ChatAppUIMixin(
    ChatAppUILayoutMixin,
    ChatAppUIInteractionMixin,
    ChatAppUIEmojiMixin,
    ChatAppUIFileMixin,
    ChatAppUIRoomMixin,
):
    pass
