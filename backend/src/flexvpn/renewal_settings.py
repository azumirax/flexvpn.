"""Versioned, typed operational settings; integrity rules are never configurable."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode
from flexvpn.admin_sessions import AuthenticatedAdmin, require_admin_permission
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.idempotency import Outcome, execute_once
from flexvpn.models import RenewalSettings
from flexvpn.sms_config import pipeline_lock


class AutoRenewConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    engine_enabled: bool = Field(default=True, strict=True)
    user_bot_enabled: bool = Field(default=True, strict=True)
    time_enabled: bool = Field(default=True, strict=True)
    remaining_time_threshold_seconds: int = Field(default=86400, strict=True, gt=0, le=31536000)
    traffic_enabled: bool = Field(default=True, strict=True)
    remaining_traffic_threshold_bytes: int = Field(
        default=1_000_000_000, strict=True, gt=0, le=2**63 - 1
    )


class UsageThreshold(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    percentage: int = Field(strict=True, gt=0, lt=100)
    enabled: bool = Field(default=True, strict=True)


class TimeThreshold(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    seconds: int = Field(strict=True, gt=0, le=31536000)
    enabled: bool = Field(default=True, strict=True)


class AlertConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    usage: list[UsageThreshold] = Field(
        default_factory=lambda: [UsageThreshold(percentage=80), UsageThreshold(percentage=90)],
        max_length=10,
    )
    time: list[TimeThreshold] = Field(
        default_factory=lambda: [TimeThreshold(seconds=86400), TimeThreshold(seconds=21600)],
        max_length=10,
    )

    @model_validator(mode="after")
    def unique(self) -> "AlertConfiguration":
        if len({t.percentage for t in self.usage}) != len(self.usage) or len(
            {t.seconds for t in self.time}
        ) != len(self.time):
            raise ValueError("Duplicate thresholds are unavailable")
        return self


class ValidityConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    new_service: Literal["START_ON_FIRST_CONNECTION"] = Field(
        default="START_ON_FIRST_CONNECTION",
        description="زمان سرویس جدید از اولین اتصال شروع میشه، نه از زمان پرداخت.",
    )
    expired_renewal: Literal["START_ON_FIRST_CONNECTION"] = Field(
        default="START_ON_FIRST_CONNECTION",
        description="زمان سرویس منقضی‌شده بعد از تمدید، از اولین اتصال دوباره شروع میشه.",
    )


class Configuration(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    auto: AutoRenewConfiguration = Field(default_factory=AutoRenewConfiguration)
    alerts: AlertConfiguration = Field(default_factory=AlertConfiguration)
    validity: ValidityConfiguration = Field(default_factory=ValidityConfiguration)


def current(session: Session) -> tuple[UUID | None, Configuration]:
    row = session.scalar(
        select(RenewalSettings)
        .order_by(RenewalSettings.created_at.desc(), RenewalSettings.id.desc())
        .limit(1)
    )
    return (row.id, Configuration.model_validate(row.settings)) if row else (None, Configuration())


def configure(
    session: Session,
    actor: AuthenticatedAdmin,
    *,
    key: str,
    data: AutoRenewConfiguration | AlertConfiguration | ValidityConfiguration,
) -> UUID:
    kind = (
        "auto"
        if isinstance(data, AutoRenewConfiguration)
        else "validity"
        if isinstance(data, ValidityConfiguration)
        else "alerts"
    )
    require_admin_permission(
        session,
        actor,
        PermissionCode.AUTO_RENEW_MANAGE
        if kind == "auto"
        else PermissionCode.SUBSCRIPTIONS_MANAGE
        if kind == "validity"
        else PermissionCode.NOTIFICATION_SETTINGS_MANAGE,
    )
    pipeline_lock(session)

    def effect() -> Outcome:
        settings = current(session)[1].model_dump(mode="json")
        settings[kind] = data.model_dump(mode="json")
        row = RenewalSettings(
            settings=Configuration.model_validate(settings).model_dump(mode="json"),
            actor_admin_id=actor.admin_id,
        )
        session.add(row)
        session.flush()
        record_admin_action(
            session,
            actor_admin_id=actor.admin_id,
            action=AuditAction.RENEWAL_CONFIGURED,
            target_type=AuditTarget.CUSTOMER_CONFIGURATION,
            target_id=row.id,
        )
        return Outcome("renewal_settings", row.id)

    return execute_once(
        session,
        scope=f"renewal.settings.{kind}.{actor.admin_id}",
        key=key,
        request=data.model_dump(mode="json"),
        effect=effect,
    ).result_id
