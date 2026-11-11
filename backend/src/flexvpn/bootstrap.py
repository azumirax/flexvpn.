"""Local, first-install wizard. Never expose owner bootstrap over HTTP."""

import argparse
import getpass
import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, SecretStr, ValidationError, field_validator
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.identity import link_telegram_identity
from flexvpn.models import (
    Admin,
    AdminRole,
    Installation,
    Permission,
    Role,
    RolePermission,
    TelegramIdentity,
    User,
)
from flexvpn.settings import Settings


class BootstrapConfig(BaseModel):
    bot_token: SecretStr
    owner_telegram_id: Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
    owner_username: str | None = None
    # Optional commercial brand from the installer (P5-U14); None shows a neutral label.
    brand_name: str | None = None
    payment_url: str
    admin_url: str

    @field_validator("bot_token")
    @classmethod
    def token_shape(cls, value: SecretStr) -> SecretStr:
        if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]{30,}", value.get_secret_value()):
            raise ValueError("Invalid Telegram bot token format")
        return value

    @field_validator("owner_username")
    @classmethod
    def username_shape(cls, value: str | None) -> str | None:
        if not value:
            return None
        value = value.removeprefix("@")
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", value):
            raise ValueError("Invalid optional Telegram username")
        return value

    @field_validator("brand_name")
    @classmethod
    def brand_shape(cls, value: str | None) -> str | None:
        if not value or not value.strip():
            return None
        from flexvpn.brand_guard import contains_internal
        from flexvpn.branding import validate_name

        if contains_internal(value, strict=True):
            # Issue #93: the internal project name is never a brand. An older config file that
            # holds it still loads (the bot and API must start); visible copy stays neutral.
            return None
        return validate_name(value)

    @field_validator("payment_url", "admin_url")
    @classmethod
    def https_origin(cls, value: str) -> str:
        parsed = urlsplit(value)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or any(character.isspace() for character in value)
            or parsed.path not in ("", "/")
        ):
            raise ValueError("Use a public HTTPS origin without credentials, path, or query")
        # Trigger validation of malformed ports too.
        _ = parsed.port
        return value.rstrip("/")


def load_config(path: Path) -> BootstrapConfig:
    # Validate the opened file, not a path checked before opening it. O_NONBLOCK
    # also lets us reject a FIFO without waiting for a writer.
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor) as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
            raise ValueError("Configuration must be a private regular file")
        return BootstrapConfig.model_validate_json(handle.read())


def save_config(config: BootstrapConfig, path: Path) -> None:
    """Publish a complete private file without replacing any existing file."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            payload = config.model_dump(mode="json")
            payload["bot_token"] = config.bot_token.get_secret_value()
            json.dump(payload, handle)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
            try:
                os.link(temporary, path)
            except FileExistsError:
                if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077:
                    raise ValueError(
                        "Existing configuration must be a private regular file"
                    ) from None
                if load_config(path) != config:
                    raise ValueError(
                        "Existing configuration differs; refusing to overwrite"
                    ) from None
        finally:
            temporary.unlink(missing_ok=True)


def install(engine: Engine, config: BootstrapConfig, path: Path) -> bool:
    """Create exactly one owner; retry safely after a database failure."""
    with Session(engine) as session, session.begin():
        session.execute(text("SELECT pg_advisory_xact_lock(873201)"))
        existing = session.get(Installation, 1)
        if existing:
            owner_id = session.scalar(
                select(TelegramIdentity.telegram_id)
                .join(Admin, Admin.user_id == TelegramIdentity.user_id)
                .where(Admin.id == existing.owner_admin_id)
            )
            if (
                owner_id != config.owner_telegram_id
                or existing.payment_url != config.payment_url
                or existing.admin_url != config.admin_url
            ):
                raise ValueError("Already installed; refusing to change owner or configuration")
            owner_role = session.scalar(
                select(Role.id)
                .join(AdminRole, AdminRole.role_id == Role.id)
                .join(RolePermission, RolePermission.role_id == Role.id)
                .where(
                    AdminRole.admin_id == existing.owner_admin_id,
                    Role.name == "owner",
                    RolePermission.permission_key == "*",
                )
            )
            if owner_role is None:
                raise ValueError(
                    "Installed owner role is incomplete; explicit recovery is required"
                )

        # A complete file survives DB rollback so an identical retry can recover.
        # No deletion after releasing the lock: another installer may already use it.
        save_config(config, path)

        if existing:
            return False

        if session.scalar(select(Admin.id).limit(1)) is not None:
            raise ValueError("Admin records already exist; manual recovery is required")
        identity = link_telegram_identity(
            session,
            telegram_id=config.owner_telegram_id,
            username=config.owner_username,
        )
        if not session.scalar(select(User.is_active).where(User.id == identity.user_id)):
            raise ValueError("Owner identity is inactive; explicit recovery is required")
        admin = Admin(user_id=identity.user_id)
        role = Role(name="owner")
        session.add_all([admin, role])
        if session.get(Permission, "*") is None:
            session.add(Permission(key="*"))
        session.flush()
        session.add_all(
            [
                AdminRole(admin_id=admin.id, role_id=role.id),
                RolePermission(role_id=role.id, permission_key="*"),
                Installation(
                    id=1,
                    owner_admin_id=admin.id,
                    payment_url=config.payment_url,
                    admin_url=config.admin_url,
                ),
            ]
        )
        record_admin_action(
            session,
            actor_admin_id=admin.id,
            action=AuditAction.OWNER_INITIALIZED,
            target_type=AuditTarget.ADMIN,
            target_id=admin.id,
        )
        if config.brand_name:
            # The installer's brand becomes the first brand version, attributed to the owner.
            from flexvpn.branding import BrandConfiguration, suggested_wordmark
            from flexvpn.models import CustomerConfiguration

            brand = CustomerConfiguration(
                kind="brand",
                settings=BrandConfiguration(
                    name=config.brand_name,
                    latin_wordmark=suggested_wordmark(config.brand_name) or "",
                ).model_dump(mode="json"),
                actor_admin_id=admin.id,
            )
            session.add(brand)
            session.flush()
            record_admin_action(
                session,
                actor_admin_id=admin.id,
                action=AuditAction.BRAND_CHANGED,
                target_type=AuditTarget.CUSTOMER_CONFIGURATION,
                target_id=brand.id,
            )
    return True


def rotate_token(path: Path, new_token: SecretStr) -> None:
    """Replace only the bot token of an installed configuration, for the same Telegram bot.

    The owner and both origins stay unchanged; a token of a different bot is refused here
    (`switch_bot` is the explicit path for moving the installation to another bot).
    """
    _replace_token(path, new_token, same_bot=True)


def switch_bot(path: Path, new_token: SecretStr) -> None:
    """Move the installation to a different Telegram bot (Issue #84).

    Only the token changes; owner, origins, brand and the database stay as they are. The
    server manager checks the new bot with Telegram (getMe and a test message to the owner)
    before calling this, and calls it again with the previous token to roll back.
    """
    _replace_token(path, new_token, same_bot=False)


def _replace_token(path: Path, new_token: SecretStr, *, same_bot: bool) -> None:
    current = load_config(path)
    replaced = BootstrapConfig.model_validate({**current.model_dump(), "bot_token": new_token})
    old_bot = current.bot_token.get_secret_value().split(":", 1)[0]
    new_bot = replaced.bot_token.get_secret_value().split(":", 1)[0]
    if same_bot and new_bot != old_bot:
        raise ValueError("New token belongs to a different bot")
    if not same_bot and new_bot == old_bot:
        raise ValueError("New token belongs to the installed bot; rotate the token instead")
    if replaced.bot_token == current.bot_token:
        raise ValueError("New token equals the installed token")
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            payload = replaced.model_dump(mode="json")
            payload["bot_token"] = replaced.bot_token.get_secret_value()
            json.dump(payload, handle)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="First-install wizard")
    source_group = parser.add_mutually_exclusive_group()
    source_group.add_argument(
        "--from-file", type=Path, help="Read an existing private config for unattended/recovery use"
    )
    source_group.add_argument(
        "--stdin",
        action="store_true",
        help="Read the JSON configuration from standard input (used by the server installer)",
    )
    token_group = parser.add_mutually_exclusive_group()
    token_group.add_argument(
        "--rotate-token",
        action="store_true",
        help="Replace the installed bot token with a new token of the same bot",
    )
    token_group.add_argument(
        "--switch-bot",
        action="store_true",
        help="Replace the installed bot token with the token of a different bot",
    )
    args = parser.parse_args()
    settings = Settings()
    if args.rotate_token or args.switch_bot:
        flag, replace, done = (
            ("--rotate-token", rotate_token, "Bot token rotated.")
            if args.rotate_token
            else ("--switch-bot", switch_bot, "Bot switched.")
        )
        if args.from_file:
            parser.exit(2, f"{flag} reads the new token from a hidden prompt or --stdin.\n")
        try:
            if args.stdin:
                token = SecretStr(json.loads(sys.stdin.read())["bot_token"])
            else:
                token = SecretStr(getpass.getpass("New Telegram Bot Token (hidden): "))
            replace(settings.config_file, token)
        except (ValidationError, ValueError, OSError, KeyError, TypeError):
            parser.exit(1, "Token change refused; the installed configuration is unchanged.\n")
        print(f"{done} Restart the API and bot services.")
        return
    try:
        if args.stdin:
            config = BootstrapConfig.model_validate_json(sys.stdin.read())
        elif args.from_file:
            source = Path(args.from_file)
            if source.is_symlink() or not source.is_file() or source.stat().st_mode & 0o077:
                raise ValueError("Input configuration must have private permissions (0600)")
            config = load_config(source)
        else:
            config = BootstrapConfig(
                bot_token=SecretStr(getpass.getpass("Telegram Bot Token (hidden): ")),
                owner_telegram_id=int(input("Main Admin Telegram numeric ID: ")),
                owner_username=input("Optional admin username: ").strip() or None,
                payment_url=input("Payment Mini App HTTPS origin: ").strip(),
                admin_url=input("Admin dashboard HTTPS origin: ").strip(),
            )
        engine = create_engine(settings.database_url.get_secret_value())
        try:
            created = install(engine, config, settings.config_file)
        finally:
            engine.dispose()
        print("Installation created." if created else "Installation already configured; unchanged.")
    except (ValidationError, ValueError, OSError):
        # Pydantic errors and IO errors may contain raw input. Do not print them.
        parser.exit(
            1, "Invalid configuration or conflicting installation; check inputs privately.\n"
        )
    except Exception:
        parser.exit(1, "Installation failed; check database availability and migrations.\n")


if __name__ == "__main__":
    main()
