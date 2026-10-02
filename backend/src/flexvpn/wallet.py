"""Ledger-backed cash/promotional availability; no balance-setting or settlement API."""

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from sqlalchemy import case, func, select, update
from sqlalchemy.orm import Session

from flexvpn.identity import VerifiedCustomerPrincipal, require_customer
from flexvpn.ledger import AccountClass, create_account, require_transaction
from flexvpn.models import JournalEntry, JournalLine, LedgerAccount, User, WalletAccount, WalletHold


class WalletSource(StrEnum):
    CASH = "cash"
    PROMOTIONAL = "promotional"


@dataclass(frozen=True)
class WalletBalance:
    source: WalletSource
    posted_balance_rial: int
    held_amount_rial: int
    available_balance_rial: int


def ensure_wallets(session: Session, user_id: UUID) -> list[WalletAccount]:
    """Internal identity creation. Serialize first use on the existing user row."""
    require_transaction(session)
    session.execute(select(User.id).where(User.id == user_id).with_for_update(key_share=True))
    wallets = list(session.scalars(select(WalletAccount).where(WalletAccount.user_id == user_id)))
    present = {wallet.source for wallet in wallets}
    for source in WalletSource:
        if source not in present:
            account = create_account(
                session,
                code=f"wallet.{user_id.hex}.{source.value}",
                name=f"Wallet {source.value}",
                classification=AccountClass.LIABILITY,
            )
            wallet = WalletAccount(account_id=account.id, user_id=user_id, source=source.value)
            session.add(wallet)
            session.flush()
            wallets.append(wallet)
    return wallets


def lock_wallets(session: Session, user_id: UUID) -> list[WalletAccount]:
    """Order lock precedes wallet locks; all sources use ascending account UUIDs.

    Write the fence so stale REPEATABLE READ transactions fail rather than reserve
    against an old ledger/hold snapshot. Posting and hold DB guards use this fence too.
    """
    wallets = ensure_wallets(session, user_id)
    for wallet in sorted(wallets, key=lambda w: w.account_id):
        session.execute(
            update(WalletAccount)
            .where(WalletAccount.account_id == wallet.account_id)
            .values(revision=WalletAccount.revision + 1)
        )
    return wallets


def balance(session: Session, wallet: WalletAccount) -> WalletBalance:
    # One statement gives a coherent ledger/hold snapshot even for unlocked reads.
    posted = (
        select(
            func.coalesce(
                func.sum(
                    case(
                        (JournalLine.side == "credit", JournalLine.amount_rials),
                        else_=-JournalLine.amount_rials,
                    )
                ),
                0,
            )
        )
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .where(JournalLine.account_id == wallet.account_id, JournalEntry.status == "posted")
        .scalar_subquery()
    )
    held = (
        select(func.coalesce(func.sum(WalletHold.amount_rial), 0))
        .where(
            WalletHold.user_id == wallet.user_id,
            WalletHold.source == wallet.source,
            WalletHold.status == "active",
        )
        .scalar_subquery()
    )
    row = session.execute(select(posted, held)).one()
    posted_rial, held_rial = int(row[0]), int(row[1])
    return WalletBalance(
        WalletSource(wallet.source), posted_rial, held_rial, posted_rial - held_rial
    )


def read_wallets(session: Session, actor: VerifiedCustomerPrincipal) -> list[WalletBalance]:
    user_id = require_customer(session, actor)
    wallets = {
        w.source: w
        for w in session.scalars(select(WalletAccount).where(WalletAccount.user_id == user_id))
    }
    from flexvpn.promotions import promotional_available

    result = []
    for source in WalletSource:
        value = (
            balance(session, wallets[source])
            if source in wallets
            else WalletBalance(source, 0, 0, 0)
        )
        if source == WalletSource.PROMOTIONAL:
            value = WalletBalance(
                source,
                value.posted_balance_rial,
                value.held_amount_rial,
                min(value.available_balance_rial, promotional_available(session, user_id)),
            )
        result.append(value)
    return result


def spendable(session: Session, wallet: WalletAccount) -> int:
    enabled = session.scalar(
        select(LedgerAccount.enabled).where(LedgerAccount.id == wallet.account_id)
    )
    return balance(session, wallet).available_balance_rial if enabled else 0
