"""Executable aiogram polling runtime for the native customer bot."""

import asyncio
import contextlib
import logging
from concurrent.futures import ThreadPoolExecutor

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from redis.asyncio import Redis
from sqlalchemy import create_engine

from flexvpn.api import dependency_probe
from flexvpn.bootstrap import BootstrapConfig, load_config
from flexvpn.chat_retention import Cleaner, LivePolicy
from flexvpn.settings import Settings
from flexvpn.telegram_bot import rate_limits
from flexvpn.telegram_bot.domain import BotDomain
from flexvpn.telegram_bot.fsm import redis_storage
from flexvpn.telegram_bot.middleware import (
    MaintenanceMiddleware,
    NavigationStateMiddleware,
    TrustedIdentityMiddleware,
)
from flexvpn.telegram_bot.presentation import PresentationMiddleware
from flexvpn.telegram_bot.rate_limits import InteractiveUpdates, SharedLimits
from flexvpn.telegram_bot.response_types import pin_response_types
from flexvpn.telegram_bot.routers import build_router
from flexvpn.telegram_bot.ui import configure_cleanup, version_of
from flexvpn.telegram_bot.visible_guard import database_brand, install
from flexvpn.telegram_delivery import AiogramSender, run_forever

# Handlers run updates concurrently and do their database work in worker threads. The default
# executor has only cpu+4 threads, so a few slow requests would queue every other customer.
# The pool exceeds the thread count so a thread never waits for a connection.
WORKER_THREADS = 16
# aiogram logs "Run polling for bot @…" once at start; the manager's health check reads recent
# logs, so a long-running healthy bot needs a periodic, cheap liveness line (P5 Part 3, C08).
HEARTBEAT_SECONDS = 600
logger = logging.getLogger("flexvpn.bot")


async def heartbeat(bot: Bot) -> None:
    while True:
        await asyncio.sleep(HEARTBEAT_SECONDS)
        try:
            me = await bot.me()
            logger.info("Polling heartbeat for bot @%s", me.username)
        except Exception:  # noqa: BLE001 - a failed getMe is itself visible in the logs
            logger.warning("Polling heartbeat could not reach Telegram")


async def run(config: BootstrapConfig, settings: Settings) -> None:
    asyncio.get_running_loop().set_default_executor(
        ThreadPoolExecutor(max_workers=WORKER_THREADS, thread_name_prefix="flexvpn-bot")
    )
    engine = create_engine(
        settings.database_url.get_secret_value(),
        pool_pre_ping=True,
        pool_size=WORKER_THREADS // 2,
        max_overflow=WORKER_THREADS,
        pool_timeout=10,
        connect_args={"connect_timeout": 10},
    )
    pin_response_types()  # every Bot API reply is validated without rebuilding its model
    bot = Bot(
        token=config.bot_token.get_secret_value(),
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    # Issue #93: every request of this bot (handlers, outbox delivery, cleanup) passes the
    # visible-text guard, so the internal project name never reaches a Telegram chat.
    install(bot, database_brand(engine))
    # Issue #102: Telegram's per-chat limits and flood waits, shared with every process of this
    # bot token through Redis; one bounded retry of an interactive reply after a short 429.
    limits_redis = Redis.from_url(settings.redis_url.get_secret_value())
    limits = SharedLimits(limits_redis, bot.id)
    rate_limits.install(bot, limits, screen_version=version_of)
    # Conversation steps survive a bot restart (P5-X04); see telegram_bot/fsm.py.
    dispatcher = Dispatcher(storage=redis_storage(settings.redis_url.get_secret_value()))
    dispatcher.update.outer_middleware(InteractiveUpdates(limits))
    router = build_router()
    identity = TrustedIdentityMiddleware(engine)
    router.message.outer_middleware(identity)
    router.callback_query.outer_middleware(identity)
    # Emoji snapshot refresh (at most every 30 s) and the lazy per-customer presentation mode.
    presentation = PresentationMiddleware(engine)
    router.message.outer_middleware(presentation)
    router.callback_query.outer_middleware(presentation)
    maintenance = MaintenanceMiddleware()
    router.message.outer_middleware(maintenance)
    router.callback_query.outer_middleware(maintenance)
    router.callback_query.middleware(NavigationStateMiddleware())
    dispatcher.include_router(router)
    # The same DB/schema/Redis readiness probe as the API, for the Telegram status screen.
    domain = BotDomain(
        engine, config, readiness=dependency_probe(engine, settings.redis_url.get_secret_value())
    )
    domain.rich_default_new_customers = settings.telegram_rich_default_new_customers
    # P5 chat hygiene: routine messages are deleted durably by this process (it owns the token).
    # Stage 5E: panel-managed retention (explicit environment value first), refreshed live.
    policy = LivePolicy(engine, settings)
    retention = asyncio.create_task(policy.run_forever(), name="chat-retention-policy")
    cleaner = Cleaner(engine, bot, policy=policy, limits=limits)
    configure_cleanup(cleaner)
    cleanup = asyncio.create_task(cleaner.run_forever(), name="chat-cleanup")
    alive = asyncio.create_task(heartbeat(bot), name="heartbeat")
    # Durable outbox delivery shares this process's token, session and Telegram rate budget.
    # Receipt notices read the private receipt file through the same storage as the bot.
    delivery = asyncio.create_task(
        run_forever(engine, AiogramSender(bot, files=domain.files), policy=policy, limits=limits),
        name="delivery",
    )
    try:
        await dispatcher.start_polling(
            bot,
            allowed_updates=dispatcher.resolve_used_update_types(),
            bot_domain=domain,
        )
    finally:
        for task in (delivery, cleanup, alive, retention):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await cleaner.settle()
        await dispatcher.storage.close()
        await limits_redis.aclose()
        await bot.session.close()
        engine.dispose()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        settings = Settings()
        config = load_config(settings.config_file)
    except (ValueError, OSError):
        raise SystemExit(
            "Bot configuration missing or invalid; run the installation wizard."
        ) from None
    try:
        asyncio.run(run(config, settings))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
