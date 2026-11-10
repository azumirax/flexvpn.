import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from alembic.runtime.migration import MigrationContext
from fastapi import FastAPI, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from redis import Redis
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from flexvpn import brand_guard
from flexvpn.admin_auth import router as admin_session_router
from flexvpn.admin_console_api import router as admin_console_router
from flexvpn.admin_management_api import router as admin_management_router
from flexvpn.backups_api import router as backups_router
from flexvpn.branding_api import router as branding_router
from flexvpn.catalog_api import router as catalog_router
from flexvpn.communications_api import router as communications_router
from flexvpn.content_api import router as content_router
from flexvpn.customer_admin_api import router as customer_admin_router
from flexvpn.customer_payment_api import router as customer_payment_router
from flexvpn.finance_admin_api import router as finance_admin_router
from flexvpn.gift_api import router as gift_router
from flexvpn.operations_api import router as operations_router
from flexvpn.payment_api import router as payment_router
from flexvpn.refund_api import router as refund_router
from flexvpn.renewal_admin_api import router as renewal_admin_router
from flexvpn.reports_api import router as reports_router
from flexvpn.reseller_admin_api import router as reseller_admin_router
from flexvpn.schema import migration_heads
from flexvpn.settings import Settings
from flexvpn.subscription_api import router as subscription_router
from flexvpn.support_admin_api import router as support_admin_router
from flexvpn.test_offer_api import router as test_offer_router
from flexvpn.wallet_admin_api import router as wallet_admin_router


def dependency_probe(engine: Engine, redis_url: str) -> Callable[[], dict[str, bool]]:
    expected_heads = migration_heads()

    def probe() -> dict[str, bool]:
        checks = {"database": False, "schema": False, "redis": False}
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
                checks["database"] = True
                # Never run migrations from a health request.
                current_heads = MigrationContext.configure(connection).get_current_heads()
                checks["schema"] = frozenset(current_heads) == expected_heads
        except Exception:
            pass  # Public readiness responses must not disclose connection strings.
        try:
            with Redis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2) as client:
                checks["redis"] = bool(client.ping())
        except Exception:
            pass
        return checks

    return probe


def create_app(probe: Callable[[], dict[str, bool]] | None = None) -> FastAPI:
    settings = Settings()
    engine = create_engine(
        settings.database_url.get_secret_value(),
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"connect_timeout": 2, "options": "-c statement_timeout=2000"},
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        engine.dispose()

    # Neutral OpenAPI title (Issue #93): no internal project name in any served page.
    app = FastAPI(title="API", version="0.1.0", lifespan=lifespan)
    app.state.database_engine = engine
    app.state.settings = settings

    @app.exception_handler(RequestValidationError)
    async def refused_names(request: Request, error: RequestValidationError) -> Response:
        # Issue #93: a new name or text that names the project gets the explained 409 code
        # `internal_name` (the Admin shows what to change); other validation errors are unchanged.
        if any(
            brand_guard.INTERNAL_NAME_CODE in str(item.get("msg", "")) for item in error.errors()
        ):
            return JSONResponse({"detail": brand_guard.INTERNAL_NAME_CODE}, status_code=409)
        return await request_validation_exception_handler(request, error)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.admin_session_origins),
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["X-FlexVPN-CSRF", "Idempotency-Key"],
    )
    app.include_router(admin_session_router)
    app.include_router(admin_console_router)
    app.include_router(admin_management_router)
    app.include_router(catalog_router)
    app.include_router(customer_payment_router)
    app.include_router(customer_admin_router)
    app.include_router(wallet_admin_router)
    app.include_router(subscription_router)
    app.include_router(payment_router)
    app.include_router(finance_admin_router)
    app.include_router(reseller_admin_router)
    app.include_router(refund_router)
    app.include_router(gift_router)
    app.include_router(renewal_admin_router)
    app.include_router(test_offer_router)
    app.include_router(operations_router)
    app.include_router(support_admin_router)
    app.include_router(communications_router)
    app.include_router(reports_router)
    app.include_router(backups_router)
    app.include_router(content_router)
    app.include_router(branding_router)
    check = probe or dependency_probe(engine, settings.redis_url.get_secret_value())
    app.state.readiness = check

    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready")
    async def ready() -> JSONResponse:
        checks = await asyncio.to_thread(check)
        healthy = all(checks.values())
        return JSONResponse(
            {"status": "ready" if healthy else "unavailable", "checks": checks},
            status_code=200 if healthy else 503,
        )

    return app
