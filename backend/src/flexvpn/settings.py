from pathlib import Path
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FLEXVPN_", extra="ignore")

    database_url: SecretStr = SecretStr(
        "postgresql+psycopg://flexvpn:flexvpn_local_only@127.0.0.1:5432/flexvpn"
    )
    redis_url: SecretStr = SecretStr("redis://127.0.0.1:6379/0")
    config_file: Path = Path("/run/flexvpn/bootstrap.json")
    private_storage_root: Path = Path("/var/lib/flexvpn/private")

    @field_validator("private_storage_root")
    @classmethod
    def validate_private_storage_root(cls, root: Path) -> Path:
        from flexvpn.storage import validate_root

        return validate_root(root)

    # Empty until the operator configures the separate admin application's origins.
    # Cookies remain Secure even in local/test environments; use local HTTPS.
    admin_session_origins: tuple[str, ...] = ()
    admin_session_lifetime_seconds: int = Field(default=28800, ge=60, le=86400)
    customer_payment_session_lifetime_seconds: int = Field(default=600, ge=60, le=900)
    telegram_init_data_max_age_seconds: int = Field(default=300, ge=60, le=600)
    # Private backup archives (0700, outside any public/static path) and PostgreSQL client tools.
    backup_root: Path = Path("/var/lib/flexvpn/backups")
    backup_max_bytes: int = Field(default=5 * 1024**3, ge=1024 * 1024, le=200 * 1024**3)
    pg_bin_dir: Path | None = None
    # Optional dedicated Telegram backup destination; credentials come from the environment only.
    backup_telegram_bot_token: SecretStr | None = None
    backup_telegram_chat_id: int | None = None

    @field_validator("backup_root")
    @classmethod
    def validate_backup_root(cls, root: Path) -> Path:
        from flexvpn.storage import validate_root

        return validate_root(root)

    # Report exports above this many rows are refused (never silently truncated).
    report_export_max_rows: int = Field(default=50_000, ge=1, le=1_000_000)
    # P5 chat hygiene: how long routine bot messages stay before deletion. "short" covers
    # acknowledgements of an action the customer is doing (service deleted, QR, input errors);
    # "status" covers outcomes also visible in Services (trial/service ready, first connection,
    # link changed); default 3 hours (owner decision 2026-11-02, was 12). "rejection" is the
    # chat copy of a rejected payment (#50A), 1 hour after delivery. All stay below Telegram's
    # 48-hour deletion window.
    chat_short_retention_seconds: int = Field(default=600, ge=60, le=3600)
    chat_status_retention_seconds: int = Field(default=10_800, ge=600, le=165_600)
    chat_rejection_retention_seconds: int = Field(default=3_600, ge=600, le=165_600)
    # Stage 5.5 (#86): genuinely new customers start in Rich mode with a one-time first-login
    # preview (classic fallback and opt-out kept). On by owner decision in Issue #95; `false`
    # turns it off. Existing customers' stored choices never change either way.
    telegram_rich_default_new_customers: bool = True
    # Issue #102: bot process model (bot_plan): `auto` (usable CPUs minus one, bounded by
    # memory and the PostgreSQL connection budget), a number of workers, or `single`.
    bot_workers: str = Field(default="auto", pattern=r"^(auto|single|[0-9]{1,3})$")

    @field_validator("admin_session_origins")
    @classmethod
    def validate_admin_origins(cls, origins: tuple[str, ...]) -> tuple[str, ...]:
        for origin in origins:
            parsed = urlsplit(origin)
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.username is not None
                or parsed.password is not None
                or parsed.path
                or parsed.query
                or parsed.fragment
                or any(char.isspace() or char in "*\\" for char in origin)
                or origin != f"https://{parsed.netloc}"
            ):
                raise ValueError("Admin session origins must be exact HTTPS origins")
            # Accessing port rejects malformed or out-of-range values.
            if parsed.port is not None and not 1 <= parsed.port <= 65535:
                raise ValueError("Invalid admin origin port")
        return origins
