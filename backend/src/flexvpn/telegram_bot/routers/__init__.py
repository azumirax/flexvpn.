"""Phase 4-A aiogram routers."""

from aiogram import Router


def build_router() -> Router:
    from flexvpn.telegram_bot.routers import admin_emoji, commerce, customer, services, start

    router = Router(name="phase4a")
    router.include_routers(
        start.router,
        commerce.router,
        services.router,
        customer.router,
        admin_emoji.router,
    )
    return router
