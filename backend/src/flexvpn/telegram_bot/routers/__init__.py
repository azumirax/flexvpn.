"""Native Telegram customer and operational routers."""

from aiogram import Router


def build_router() -> Router:
    from flexvpn.telegram_bot.routers import (
        admin_emoji,
        admin_quick,
        commerce,
        customer,
        fallback,
        history,
        services,
        start,
        support,
        wallet,
    )

    router = Router(name="telegram")
    router.include_routers(
        admin_quick.keys,
        start.router,
        commerce.router,
        services.router,
        support.router,
        wallet.router,
        history.router,
        customer.router,
        admin_quick.router,
        admin_emoji.router,
        fallback.router,
    )
    router.errors.register(fallback.unexpected_error)
    return router
