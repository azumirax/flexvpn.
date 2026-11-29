"""Explicit, restartable E.2 harness. Never scheduled; only the approved test panel/Group.

Requires a dedicated `flexvpn_e2_*_test` database, an existing private run directory and the same
https origin in FLEXVPN_E2_APPROVED_TEST_ORIGIN and PASARGUARD_E2_TEST_PANEL_ORIGIN.
"""

import argparse
import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from pydantic import SecretStr
from sqlalchemy import create_engine, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn import provisioning, subscriptions, test_offers
from flexvpn.admin_sessions import AuthenticatedAdmin, VerifiedAdminPrincipal, create_admin_session
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.bootstrap import BootstrapConfig, install
from flexvpn.identity import VerifiedCustomerPrincipal, link_telegram_identity
from flexvpn.models import (
    AdminAuditLog,
    Installation,
    ProviderBinding,
    ProviderConnection,
    ProviderOperation,
    ProviderPoll,
    Subscription,
)
from flexvpn.provider_config import ConnectionInput, create_connection
from flexvpn.providers.base import ProviderAccountSnapshot, ProviderError, ProviderErrorCode

# The harness-only approval of one *test* panel. The installer never writes it; the operator
# sets it in the private environment of a dedicated run, next to the slot-1 adapter settings.
APPROVED_ORIGIN_ENV = "FLEXVPN_E2_APPROVED_TEST_ORIGIN"
# Slot 1 of the provider adapter (`flexvpn config set-pasarguard`); on a server it may name the
# production panel, so it is never trusted on its own.
SLOT_ORIGIN_ENV = "PASARGUARD_E2_TEST_PANEL_ORIGIN"


def approved_origin() -> str:
    """Return the approved test-panel origin, or refuse.

    Two independent settings must agree exactly: the explicit harness approval and the slot the
    adapter will use. A slot pointing at any other panel, a missing approval or anything but a
    bare ``https://host[:port]`` origin stops the run before a database or panel is touched.
    """
    approved = os.environ.get(APPROVED_ORIGIN_ENV, "")
    try:
        parts = urlsplit(approved)
        _ = parts.port  # raises ValueError for an invalid port
    except ValueError:
        raise ValueError("Approved test origin required") from None
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.path
        or parts.query
        or parts.fragment
        or approved != f"https://{parts.netloc}"
    ):
        raise ValueError("Approved test origin required")
    if os.environ.get(SLOT_ORIGIN_ENV) != approved:
        raise ValueError("Approved test origin required")
    return approved


def _save(path: Path, value: str) -> None:
    if path.is_symlink():
        raise ValueError("Private artifacts cannot be symlinks")
    temporary = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as stream:
        stream.write(value)
    temporary.replace(path)


class LiveRun:
    def __init__(
        self,
        engine: Engine,
        directory: Path,
        factory: provisioning.AdapterFactory = provisioning.runtime_adapter,
    ) -> None:
        database = engine.url.database or ""
        if not database.startswith("flexvpn_e2_") or not database.endswith("_test"):
            raise ValueError("Dedicated E.2 test database required")
        self.origin = approved_origin()
        self.engine, self.directory, self.factory = engine, directory.resolve(), factory
        if not self.directory.is_dir() or self.directory.is_symlink():
            raise ValueError("Existing private run directory required")
        self.manifest_path = self.directory / "run.json"

    def read(self) -> dict[str, str]:
        if self.manifest_path.is_symlink():
            raise ValueError("Invalid run manifest")
        data = json.loads(self.manifest_path.read_text())
        if not isinstance(data, dict) or any(not isinstance(v, str) for v in data.values()):
            raise ValueError("Invalid run manifest")
        if data.get("origin") != self.origin or not data.get("run_id"):
            raise ValueError("Run origin mismatch")
        UUID(data["run_id"])
        return data

    def write(self, data: dict[str, str]) -> None:
        _save(self.manifest_path, json.dumps(data, indent=2) + "\n")

    def actor(self) -> AuthenticatedAdmin:
        with Session(self.engine) as session, session.begin():
            owner = session.scalar(select(Installation.owner_admin_id))
            if owner is None:
                raise ValueError("Isolated harness installation required")
            return create_admin_session(
                session, verified_principal=VerifiedAdminPrincipal(owner), lifetime_seconds=3600
            ).principal

    async def setup(self) -> dict[str, str]:
        if self.manifest_path.exists():
            return self.read()
        with Session(self.engine) as session:
            if (
                session.scalar(select(ProviderConnection.id)) is not None
                or session.scalar(select(Subscription.id)) is not None
            ):
                raise ValueError(
                    "Initial harness database must have no provider or service records"
                )
        run_id = uuid4()
        config = BootstrapConfig(
            bot_token=SecretStr("1:" + "synthetic_e2_only_" * 3),
            owner_telegram_id=900000001,
            payment_url="https://payment.example.test",
            admin_url="https://admin.example.test",
        )
        install(self.engine, config, self.directory / "bootstrap.json")
        actor = self.actor()
        with Session(self.engine) as session, session.begin():
            connection = create_connection(
                session,
                actor,
                ConnectionInput(
                    name=f"E2 {run_id}",
                    endpoint=self.origin,
                    secret_ref="secret://pasarguard/e2-test",
                ),
            )
            groups = await provisioning.refresh_groups(session, actor, connection.id, self.factory)
            matches = [g for g in groups if g.name == "Test" and g.enabled]
            if len(matches) != 1:
                raise ValueError("Exactly one active Test Group required")
            group = matches[0]
            profile = test_offers.save_profile(
                session,
                actor,
                test_offers.ProfileInput(
                    label=f"E2 {run_id}",
                    provider_connection_id=connection.id,
                    provider_group_id=group.id,
                ),
            )
            offer = test_offers.create_offer(
                session,
                actor,
                test_offers.CreateOfferInput(
                    terms=test_offers.TermsInput(
                        display_name="Controlled E.2 test",
                        profile_id=profile.id,
                        traffic_bytes=1000000000,
                        duration_seconds=3600,
                    )
                ),
            )
            user = link_telegram_identity(session, telegram_id=900000002).user_id
            grant = test_offers.claim(
                session, VerifiedCustomerPrincipal(user), offer.id, source_id=run_id
            )
            operation_id = provisioning.prepare_test_grant(session, grant.id)
            operation = session.get(ProviderOperation, operation_id)
            assert operation is not None
            data = {
                "run_id": str(run_id),
                "origin": self.origin,
                "group_id": group.external_id,
                "connection_id": str(connection.id),
                "profile_id": str(profile.id),
                "user_id": str(user),
                "grant_id": str(grant.id),
                "operation_id": str(operation_id),
                "subscription_id": str(operation.subscription_id),
                "status": "prepared",
            }
        self.write(data)
        return data

    async def guard(
        self, *, require_account: bool = True
    ) -> tuple[ProviderBinding | None, ProviderAccountSnapshot | None]:
        data = self.read()
        with Session(self.engine, expire_on_commit=False) as session:
            binding = session.get(ProviderBinding, UUID(data["subscription_id"]))
            sub = session.get(Subscription, UUID(data["subscription_id"]))
            connection = session.get(ProviderConnection, UUID(data["connection_id"]))
            op = session.get(ProviderOperation, UUID(data["operation_id"]))
            # New provisions bind only inside the executor, so before delivery there may be none.
            unbound = binding is None and not require_account and sub is not None
            if (
                sub is None
                or connection is None
                or op is None
                or op.business_key != UUID(data["run_id"])
                or op.subscription_id != sub.id
                or sub.user_id != UUID(data["user_id"])
                or connection.endpoint != self.origin
                or not connection.enabled
                or (unbound and sub.provider_connection_id != connection.id)
                or (
                    not unbound
                    and (
                        binding is None
                        or binding.operation_id != op.id
                        or connection.id != binding.provider_connection_id
                        or binding.endpoint != self.origin
                        or binding.group_external_id != data["group_id"]
                    )
                )
            ):
                raise ValueError("Run ownership guard failed")
            account_id = sub.provider_account_id
            if data.get("provider_id") and data["provider_id"] != account_id:
                raise ValueError("Provider ID changed")
        adapter = self.factory(self.origin, connection.secret_ref)
        group = await adapter.read_group(data["group_id"])
        if group.label != "Test" or not group.enabled or group.external_id != data["group_id"]:
            raise ValueError("Live Test Group guard failed")
        if not require_account:
            return binding, None
        if not account_id or not data.get("provider_id"):
            raise ValueError("Positively tracked provider ID required")
        assert binding is not None
        snapshot = await adapter.read_account(account_id)
        provisioning._owned(snapshot, binding, account_id)
        return binding, snapshot

    async def deliver(self) -> dict[str, str]:
        data = self.read()
        await self.guard(require_account=False)
        await provisioning.execute_operation(self.engine, UUID(data["operation_id"]), self.factory)
        with Session(self.engine) as session:
            sub = session.get(Subscription, UUID(data["subscription_id"]))
            if sub is None or sub.provider_account_id is None:
                raise ValueError("Provider success not persisted")
            data["provider_id"] = sub.provider_account_id
        data["status"] = "awaiting_owner_connection"
        self.write(data)
        _, snapshot = await self.guard()
        assert snapshot is not None
        _save(
            self.directory / "test-subscription.txt",
            snapshot.subscription.url.get_secret_value() + "\n",
        )
        return data

    async def observe(self) -> dict[str, str]:
        data = self.read()
        await self.guard()
        await provisioning.poll_subscription(
            self.engine, UUID(data["subscription_id"]), self.factory
        )
        with Session(self.engine) as session:
            sub = session.get(Subscription, UUID(data["subscription_id"]))
            poll = session.get(ProviderPoll, UUID(data["subscription_id"]))
            assert sub is not None and poll is not None
            result = {
                "state": sub.state,
                "sync_status": sub.sync_status,
                "observed_activation_at": sub.activation_at.isoformat()
                if sub.activation_at
                else "",
                "provider_expiry": sub.expiry_at.isoformat() if sub.expiry_at else "",
                "next_poll_at": poll.next_poll_at.isoformat(),
                "error": sub.last_error_code or "",
            }
        if sub.activation_at:
            data["status"] = "activation_verified"
            data.update(result)
            self.write(data)
        return result

    async def transitions(self) -> dict[str, str]:
        data = self.read()
        for disabled in (True, False):
            await self.guard()
            actor = self.actor()
            with Session(self.engine) as session, session.begin():
                operation = (
                    subscriptions.request_disable if disabled else subscriptions.request_enable
                )(session, actor, UUID(data["subscription_id"]), uuid4())
                operation_id = operation.id
            await provisioning.execute_operation(self.engine, operation_id, self.factory)
            # Replaying the same durable operation must not mutate twice.
            await provisioning.execute_operation(self.engine, operation_id, self.factory)
        data["transitions"] = "disable_enable_verified"
        self.write(data)
        return {"transitions": data["transitions"]}

    async def manual(self) -> dict[str, str]:
        from sqlalchemy import func

        from flexvpn import inventory
        from flexvpn.catalog import (
            Availability,
            CategoryInput,
            ProductInput,
            VersionInput,
            create_category,
            create_product,
            publish_version,
            set_product_state,
        )
        from flexvpn.models import (
            ManualService,
            ProductInventory,
            ServiceOrder,
            WalletHold,
        )

        data = self.read()
        await self.guard()
        directory = self.directory / "manual"
        directory.mkdir(mode=0o700, exist_ok=True)
        child = LiveRun(self.engine, directory, self.factory)
        actor = self.actor()
        if not child.manifest_path.exists():
            with Session(self.engine) as session, session.begin():
                category = create_category(
                    session, actor, CategoryInput(name="E2 controlled catalog")
                )
                product = create_product(
                    session, actor, category.id, ProductInput(name="E2 30 day service")
                )
                publish_version(
                    session,
                    actor,
                    product.id,
                    VersionInput(
                        traffic_bytes=1000000000,
                        duration_days=30,
                        selling_price_rials=10000,
                        cost_per_gb_rials=100,
                        profile_id=UUID(data["profile_id"]),
                    ),
                )
                set_product_state(session, actor, product.id, Availability.AVAILABLE)
                inventory.configure(
                    session,
                    actor,
                    product.id,
                    key="e2-stock",
                    data=inventory.InventoryInput(enabled=True, add_units=1),
                )
                sid = provisioning.create_manual_service(
                    session,
                    actor,
                    key="e2-manual",
                    data=provisioning.ManualServiceInput(
                        user_id=UUID(data["user_id"]),
                        product_id=product.id,
                        profile_id=UUID(data["profile_id"]),
                        reason=f"Controlled E2 run {data['run_id']}",
                    ),
                )
                manual = session.scalar(
                    select(ManualService).where(ManualService.subscription_id == sid)
                )
                op = session.scalar(
                    select(ProviderOperation).where(ProviderOperation.subscription_id == sid)
                )
                assert manual is not None and op is not None
                child_data = {
                    **data,
                    "run_id": str(manual.id),
                    "parent_run_id": data["run_id"],
                    "operation_id": str(op.id),
                    "subscription_id": str(sid),
                    "status": "prepared",
                    "product_id": str(product.id),
                }
                child_data.pop("provider_id", None)
                child_data.pop("grant_id", None)
            child.write(child_data)
        child_data = child.read()
        await child.guard(require_account=False)
        await provisioning.execute_operation(
            self.engine, UUID(child_data["operation_id"]), self.factory
        )
        with Session(self.engine) as session:
            sub = session.get(Subscription, UUID(child_data["subscription_id"]))
            stock = session.get(ProductInventory, UUID(child_data["product_id"]))
            assert sub is not None and sub.provider_account_id is not None and stock is not None
            if (stock.available, stock.reserved, stock.consumed) != (0, 0, 1):
                raise ValueError("Manual inventory outcome not verified")
            if session.scalar(select(func.count()).select_from(ServiceOrder)) or session.scalar(
                select(func.count()).select_from(WalletHold)
            ):
                raise ValueError("Unexpected financial order or wallet hold")
            child_data["provider_id"] = sub.provider_account_id
            child_data["status"] = "manual_delivery_verified"
        child.write(child_data)
        await child.guard()
        return {
            "manual_provider_id": child_data["provider_id"],
            "inventory": "one_consumed",
            "wallet": "no_order_or_hold",
        }

    def record_cleanup(self, data: dict[str, str], *, deleted: bool) -> None:
        actor = self.actor()
        action = AuditAction.PROVIDER_TEST_DELETED if deleted else AuditAction.PROVIDER_TEST_ON_HOLD
        with Session(self.engine) as session, session.begin():
            sub = subscriptions._subscription(session, UUID(data["subscription_id"]))
            if session.scalar(
                select(AdminAuditLog.id).where(
                    AdminAuditLog.action == action.value,
                    AdminAuditLog.target_id == sub.id,
                    AdminAuditLog.correlation_id == UUID(data["run_id"]),
                )
            ):
                return
            if deleted and sub.state != "disabled":
                subscriptions._transition(
                    session,
                    sub,
                    subscriptions.SubscriptionState.DISABLED,
                    datetime.now(UTC),
                    f"e2:cleanup:{data['run_id']}",
                )
            record_admin_action(
                session,
                actor_admin_id=actor.admin_id,
                action=action,
                target_type=AuditTarget.SUBSCRIPTION,
                target_id=sub.id,
                correlation_id=UUID(data["run_id"]),
            )

    async def cleanup(self) -> dict[str, str]:
        data = self.read()
        if data.get("status") == "awaiting_owner_connection":
            raise ValueError("Owner connection is pending; cleanup forbidden")
        if data.get("status") == "cleaned":
            return {"provider_id": data["provider_id"], "cleanup": "already_verified"}
        if data.get("status") == "cleanup_pending":
            await self.guard(require_account=False)
            adapter = self.factory(self.origin, "secret://pasarguard/e2-test")
            try:
                await adapter.read_account(data["provider_id"])
            except ProviderError as error:
                if error.code != ProviderErrorCode.NOT_FOUND:
                    raise
                self.record_cleanup(data, deleted=True)
                data["status"] = "cleaned"
                self.write(data)
                (self.directory / "test-subscription.txt").unlink(missing_ok=True)
                return {"provider_id": data["provider_id"], "cleanup": "reconciled_not_found"}
        binding, snapshot = await self.guard()
        assert binding is not None and snapshot is not None
        adapter = self.factory(self.origin, "secret://pasarguard/e2-test")
        # Reverse On Hold is exercised only here, immediately before cleanup.
        await self.guard()
        await adapter.set_on_hold_for_test(snapshot.external_id, duration_seconds=3600)
        held = await adapter.read_account(snapshot.external_id)
        provisioning._owned(held, binding, data["provider_id"])
        if (
            held.state != "on_hold"
            or held.expires_at is not None
            or held.on_hold_duration_seconds != 3600
        ):
            raise ValueError("Controlled reverse transition not confirmed")
        self.record_cleanup(data, deleted=False)
        await self.guard()
        data["status"] = "cleanup_pending"
        self.write(data)
        await adapter.delete_account(data["provider_id"])
        try:
            await adapter.read_account(data["provider_id"])
        except ProviderError as error:
            if error.code != ProviderErrorCode.NOT_FOUND:
                raise
        else:
            raise ValueError("Cleanup not confirmed")
        self.record_cleanup(data, deleted=True)
        data["status"] = "cleaned"
        self.write(data)
        (self.directory / "test-subscription.txt").unlink(missing_ok=True)
        return {"provider_id": data["provider_id"], "cleanup": "verified_not_found"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=["setup", "deliver", "observe", "transitions", "manual", "cleanup"]
    )
    parser.add_argument("--directory", type=Path, required=True)
    args = parser.parse_args()
    engine = create_engine(os.environ["FLEXVPN_E2_DATABASE_URL"])
    try:
        run = LiveRun(engine, args.directory)
        result = asyncio.run(getattr(run, args.action)())
        # Manifest contains only opaque ownership IDs and normalized states, never access links.
        print(json.dumps(result, sort_keys=True))
    except ProviderError as error:
        print(json.dumps({"error": error.code.value}))
        raise SystemExit(1) from None
    except Exception:
        print(json.dumps({"error": "local_harness_failure"}))
        raise SystemExit(1) from None
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
