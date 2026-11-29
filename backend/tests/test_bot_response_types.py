"""The bot keeps aiogram's parametrized reply models alive (no rebuild per Bot API call)."""

import gc

from aiogram.methods import EditMessageText, GetUpdates, SendMessage
from aiogram.methods.base import Response

from flexvpn import bot
from flexvpn.telegram_bot.response_types import pin_response_types


def test_reply_models_survive_garbage_collection():
    assert pin_response_types() >= 30  # distinct return types of all Bot API methods
    before = {m: Response[m.__returning__] for m in (SendMessage, EditMessageText, GetUpdates)}
    gc.collect()
    for method, model in before.items():
        assert Response[method.__returning__] is model
    reply = Response[SendMessage.__returning__].model_validate(
        {"ok": True, "result": {"message_id": 1, "date": 0, "chat": {"id": 7, "type": "private"}}}
    )
    assert reply.result.chat.id == 7


def test_bot_runtime_pins_reply_models():
    assert "pin_response_types()" in open(bot.__file__, encoding="utf-8").read()
