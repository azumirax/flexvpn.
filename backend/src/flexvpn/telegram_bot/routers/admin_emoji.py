"""Telegram-only semantic emoji management with fresh backend authorization."""

import asyncio
import re
from dataclasses import dataclass
from uuid import UUID

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import select
from sqlalchemy.orm import Session

from flexvpn.access import PermissionDenied
from flexvpn.bot_appearance import (
    EffectiveEmoji,
    extract_custom_emoji_id,
    list_registry,
    render_message,
    reset_mapping,
    set_master,
    update_mapping,
)
from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.models import BotAppearanceSetting, SemanticEmoji
from flexvpn.telegram_bot.domain import BotDomain
from flexvpn.telegram_bot.navigation import Navigation
from flexvpn.telegram_bot.presentation import admin_heading, appearance
from flexvpn.telegram_bot.ui import add_navigation, answer, button, keyboard, safe
from flexvpn.telegram_bot.ui import edit_or_send as _show
from flexvpn.telegram_bot.ui import reply as routine

router = Router(name="emoji-admin")


async def edit_or_send(
    event: Message | CallbackQuery, text: str, reply_markup: InlineKeyboardMarkup | None
) -> object:
    """Admin screens share the quick panel's heading style (Admin-mappable icon)."""
    return await _show(event, admin_heading(text), reply_markup)


class EmojiInput(StatesGroup):
    waiting_custom_emoji = State()


@dataclass(frozen=True)
class EmojiDetail:
    row: SemanticEmoji
    effective: EffectiveEmoji
    preview: str
    master: bool


async def _admin_id(
    callback_or_message: CallbackQuery | Message,
    domain: BotDomain,
    actor: VerifiedCustomerPrincipal,
) -> UUID | None:
    admin_id = await asyncio.to_thread(domain.admin_id, actor)
    if admin_id is None:
        if isinstance(callback_or_message, CallbackQuery):
            await answer(callback_or_message, "دسترسی ندارید.", show_alert=True)
        else:
            typed: Message = callback_or_message
            await routine(typed, "دسترسی ندارید.", reply_markup=_home_markup())
        return None
    return admin_id


def _home_markup() -> InlineKeyboardMarkup:
    """Under a refused typed input: the way out (Issue #95)."""
    return keyboard(add_navigation([], Navigation(1, "nav:home")))


def _menu_data(
    domain: BotDomain, actor: VerifiedCustomerPrincipal
) -> tuple[bool, list[tuple[str, str, str]]]:
    admin_id = domain.admin_id(actor)
    if admin_id is None:
        raise PermissionError
    with Session(domain.engine) as session:
        setting = session.get(BotAppearanceSetting, 1)
        return bool(setting and setting.premium_enabled), [
            (row.semantic_key, row.unicode_fallback, row.description or row.semantic_key)
            for row in list_registry(session)
        ]


def _detail_data(domain: BotDomain, actor: VerifiedCustomerPrincipal, key: str) -> EmojiDetail:
    admin_id = domain.admin_id(actor)
    if admin_id is None:
        raise PermissionError
    with Session(domain.engine) as session:
        row = session.scalar(select(SemanticEmoji).where(SemanticEmoji.semantic_key == key))
        if row is None:
            raise LookupError
        value = domain.emojis((key,))[key]
        setting = session.get(BotAppearanceSetting, 1)
        session.expunge(row)
        return EmojiDetail(
            row, value, render_message(session, key), bool(setting and setting.premium_enabled)
        )


async def _show_detail(
    callback: CallbackQuery,
    domain: BotDomain,
    actor: VerifiedCustomerPrincipal,
    key: str,
) -> None:
    try:
        detail = await asyncio.to_thread(_detail_data, domain, actor, key)
    except (LookupError, PermissionError):
        await answer(callback, "گزینه نامعتبر است.", show_alert=True)
        return
    row = detail.row
    mapping = row.custom_emoji_id or "ثبت نشده"
    text = (
        f"<b>{safe(row.description or key)}</b>\n"
        f"کلید: <code>{safe(key)}</code>\n"
        f"ایموجی معمولی جایگزین: {row.unicode_fallback}\n"
        f"شناسه پرمیوم: <code>{safe(mapping)}</code>\n"
        f"فعال: {'بله' if row.enabled else 'خیر'}\n"
        f"در پیام‌ها: {'بله' if row.message_available else 'خیر'} | "
        f"در دکمه‌ها: {'بله' if row.button_available else 'خیر'}\n"
        f"نمایش فعلی: {detail.preview}"
    )
    rows: list[list[InlineKeyboardButton]] = [
        [button("ثبت ایموجی پرمیوم", callback_data=f"emoji:set:{key}", style="primary")],
        [
            button("حذف ایموجی پرمیوم", callback_data=f"emoji:remove:{key}", style="danger"),
            button("برگشت به حالت پیش‌فرض", callback_data=f"emoji:reset:{key}"),
        ],
        [
            button("روشن یا خاموش", callback_data=f"emoji:toggle:{key}"),
            button("در پیام‌ها", callback_data=f"emoji:message:{key}"),
            button("در دکمه‌ها", callback_data=f"emoji:button:{key}"),
        ],
    ]
    await edit_or_send(
        callback,
        text,
        keyboard(add_navigation(rows, Navigation(2, "emoji:menu"))),
    )


@router.callback_query(F.data == "emoji:menu")
async def emoji_menu(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    if await _admin_id(callback, bot_domain, customer) is None:
        return
    master, rows_data = await asyncio.to_thread(_menu_data, bot_domain, customer)
    rows: list[list[InlineKeyboardButton]] = [
        [
            button(
                f"ایموجی‌های پرمیوم: {'روشن' if master else 'خاموش'}",
                callback_data="emoji:master",
                style="success" if master else None,
            )
        ]
    ]
    rows.extend(
        [button(f"{fallback} {description}", callback_data=f"emoji:key:{key}")]
        for key, fallback, description in rows_data
    )
    await edit_or_send(
        callback,
        "<b>ایموجی‌های ربات</b>\nجایی از ربات را که می‌خواهید ایموجی‌اش را عوض کنید انتخاب کنید.",
        keyboard(add_navigation(rows, Navigation(2, "admin:menu"))),
    )


@router.callback_query(F.data == "emoji:master")
async def emoji_master(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    admin_id = await _admin_id(callback, bot_domain, customer)
    if admin_id is None:
        return

    def change() -> None:
        with Session(bot_domain.engine) as session, session.begin():
            setting = session.get(BotAppearanceSetting, 1)
            set_master(session, admin_id, enabled=not bool(setting and setting.premium_enabled))

    try:
        await asyncio.to_thread(change)
        appearance.invalidate()
    except PermissionDenied:
        await answer(callback, "دسترسی ندارید.", show_alert=True)
        return
    await emoji_menu(callback, customer, bot_domain)


def _key(data: str, action: str) -> str:
    parts = data.split(":", 2)
    if (
        len(parts) != 3
        or parts[:2] != ["emoji", action]
        or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", parts[2])
    ):
        raise ValueError
    return parts[2]


@router.callback_query(F.data.startswith("emoji:key:"))
async def emoji_detail(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    if await _admin_id(callback, bot_domain, customer) is None:
        return
    try:
        key = _key(callback.data or "", "key")
    except ValueError:
        await answer(callback, "گزینه نامعتبر است.", show_alert=True)
        return
    await _show_detail(callback, bot_domain, customer, key)


@router.callback_query(F.data.startswith("emoji:set:"))
async def emoji_set_start(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    if await _admin_id(callback, bot_domain, customer) is None:
        return
    try:
        key = _key(callback.data or "", "set")
    except ValueError:
        await answer(callback, "گزینه نامعتبر است.", show_alert=True)
        return
    await state.set_state(EmojiInput.waiting_custom_emoji)
    await state.update_data(emoji_key=key)
    await edit_or_send(
        callback,
        "یک پیام شامل دقیقاً یک ایموجی سفارشی تلگرام بفرستید.",
        keyboard(add_navigation([], Navigation(3, f"emoji:key:{key}"))),
    )


@router.message(EmojiInput.waiting_custom_emoji)
async def emoji_set_message(
    message: Message,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    admin_id = await _admin_id(message, bot_domain, customer)
    if admin_id is None:
        await state.clear()
        return
    data = await state.get_data()
    key = data.get("emoji_key")
    if not isinstance(key, str):
        await state.clear()
        await routine(
            message,
            "این مرحله منقضی شده است.",
            reply_markup=keyboard(add_navigation([], Navigation(1, "emoji:menu"))),
        )
        return
    try:
        custom_id = extract_custom_emoji_id(message.entities)

        def save() -> None:
            with Session(bot_domain.engine) as session, session.begin():
                update_mapping(session, admin_id, key, custom_emoji_id=custom_id)

        await asyncio.to_thread(save)
        appearance.invalidate()
    except PermissionDenied:
        await state.clear()
        await routine(message, "دسترسی ندارید.", reply_markup=_home_markup())
        return
    except (ValueError, LookupError, PermissionError):
        await routine(
            message,
            "یک ایموجی سفارشی معتبر بفرستید.",
            reply_markup=keyboard(add_navigation([], Navigation(3, f"emoji:key:{key}"))),
        )
        return
    await state.clear()
    await routine(
        message,
        "ایموجی پرمیوم ذخیره شد.",
        reply_markup=keyboard(add_navigation([], Navigation(3, f"emoji:key:{key}"))),
        category="admin_transient",
    )


async def _mapping_action(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    domain: BotDomain,
    action: str,
) -> None:
    admin_id = await _admin_id(callback, domain, customer)
    if admin_id is None:
        return
    try:
        key = _key(callback.data or "", action)

        def change() -> None:
            with Session(domain.engine) as session, session.begin():
                row = session.scalar(select(SemanticEmoji).where(SemanticEmoji.semantic_key == key))
                if row is None:
                    raise LookupError
                if action == "remove":
                    update_mapping(session, admin_id, key, custom_emoji_id=None)
                elif action == "reset":
                    reset_mapping(session, admin_id, key)
                elif action == "toggle":
                    update_mapping(
                        session,
                        admin_id,
                        key,
                        custom_emoji_id=row.custom_emoji_id,
                        enabled=not row.enabled,
                    )
                elif action == "message":
                    update_mapping(
                        session,
                        admin_id,
                        key,
                        custom_emoji_id=row.custom_emoji_id,
                        message_available=not row.message_available,
                    )
                else:
                    update_mapping(
                        session,
                        admin_id,
                        key,
                        custom_emoji_id=row.custom_emoji_id,
                        button_available=not row.button_available,
                    )

        await asyncio.to_thread(change)
        appearance.invalidate()
    except PermissionDenied:
        await answer(callback, "دسترسی ندارید.", show_alert=True)
        return
    except (ValueError, TypeError, LookupError, PermissionError):
        await answer(callback, "این تغییر قابل انجام نیست.", show_alert=True)
        return
    await _show_detail(callback, domain, customer, key)


@router.callback_query(F.data.startswith("emoji:remove:"))
async def emoji_remove(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    await _mapping_action(callback, customer, bot_domain, "remove")


@router.callback_query(F.data.startswith("emoji:reset:"))
async def emoji_reset(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    await _mapping_action(callback, customer, bot_domain, "reset")


@router.callback_query(F.data.startswith("emoji:toggle:"))
async def emoji_toggle(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    await _mapping_action(callback, customer, bot_domain, "toggle")


@router.callback_query(F.data.startswith("emoji:message:"))
async def emoji_message(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    await _mapping_action(callback, customer, bot_domain, "message")


@router.callback_query(F.data.startswith("emoji:button:"))
async def emoji_button(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    await _mapping_action(callback, customer, bot_domain, "button")
