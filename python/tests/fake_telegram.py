"""Minimal stand-in for python-telegram-bot so handler flows can be simulated offline.

Only used by tests/test_flows.py. Real deployments use the real library (requirements.txt).
"""
import sys
import types


class _Any:
    def __init__(self, *a, **k):
        self.args, self.kwargs = a, k
        for key, v in k.items():
            setattr(self, key, v)

    def __and__(self, o):
        return self

    __or__ = __rand__ = __ror__ = __and__

    def __invert__(self):
        return self


def install():
    if "telegram" in sys.modules and getattr(sys.modules["telegram"], "_FAKE", False):
        return
    tg = types.ModuleType("telegram")
    tg._FAKE = True

    class TelegramError(Exception):
        def __init__(self, message="error"):
            super().__init__(message)
            self.message = message

    class ChatPermissions(_Any):
        @classmethod
        def no_permissions(cls):
            return cls(can_send_messages=False)

        @classmethod
        def all_permissions(cls):
            return cls(can_send_messages=True)

    class InlineKeyboardButton(_Any):
        def __init__(self, text, callback_data=None, url=None):
            self.text, self.callback_data, self.url = text, callback_data, url

    class InlineKeyboardMarkup(_Any):
        def __init__(self, inline_keyboard):
            self.inline_keyboard = inline_keyboard

    class ChatMember:
        MEMBER, ADMINISTRATOR, OWNER, RESTRICTED, LEFT, BANNED = "member", "administrator", "creator", "restricted", "left", "kicked"

    class MessageEntity:
        TEXT_LINK, URL, MENTION, TEXT_MENTION = "text_link", "url", "mention", "text_mention"

    for name, obj in dict(Update=_Any, User=_Any, ChatMemberUpdated=_Any, ChatPermissions=ChatPermissions,
                          InlineKeyboardButton=InlineKeyboardButton, InlineKeyboardMarkup=InlineKeyboardMarkup,
                          ChatMember=ChatMember, MessageEntity=MessageEntity, InputFile=_Any, BotCommand=_Any,
                          BotCommandScopeDefault=_Any, BotCommandScopeAllChatAdministrators=_Any).items():
        setattr(tg, name, obj)
    tg.Update.ALL_TYPES = []

    constants = types.ModuleType("telegram.constants")

    class ParseMode:
        HTML = "HTML"

    class ChatType:
        PRIVATE, GROUP, SUPERGROUP = "private", "group", "supergroup"

    class MessageOriginType:
        CHANNEL, USER, HIDDEN_USER, CHAT = "channel", "user", "hidden_user", "chat"

    constants.ParseMode, constants.ChatType, constants.MessageOriginType = ParseMode, ChatType, MessageOriginType

    error = types.ModuleType("telegram.error")
    error.TelegramError = TelegramError

    ext = types.ModuleType("telegram.ext")

    class ApplicationHandlerStop(Exception):
        pass

    class ContextTypes:
        DEFAULT_TYPE = object

    class ChatMemberHandler(_Any):
        CHAT_MEMBER = 1

    filters = types.ModuleType("telegram.ext.filters")
    filters.Chat = _Any
    filters.UpdateType = types.SimpleNamespace(MESSAGE=_Any(), MESSAGES=_Any())
    filters.StatusUpdate = types.SimpleNamespace(ALL=_Any(), NEW_CHAT_MEMBERS=_Any(), LEFT_CHAT_MEMBER=_Any())
    filters.ChatType = types.SimpleNamespace(PRIVATE=_Any())
    filters.FORWARDED = _Any()

    for name, obj in dict(ApplicationHandlerStop=ApplicationHandlerStop, ContextTypes=ContextTypes,
                          ChatMemberHandler=ChatMemberHandler, CallbackQueryHandler=_Any, CommandHandler=_Any,
                          MessageHandler=_Any, Application=_Any, AIORateLimiter=_Any, filters=filters).items():
        setattr(ext, name, obj)

    tg.constants, tg.error, tg.ext = constants, error, ext
    sys.modules.update({"telegram": tg, "telegram.constants": constants, "telegram.error": error,
                        "telegram.ext": ext, "telegram.ext.filters": filters})
