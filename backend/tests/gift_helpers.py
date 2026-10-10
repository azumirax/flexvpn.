"""Synthetic local registry handoff only; no invented provider URL contract."""

from uuid import uuid4

from flexvpn import gifts


class CurrentLinkFixture:
    def __init__(self, target):
        self.target = target
        self.current = True

    def is_current(self, session, target):
        return self.current and target == self.target

    def consume(self, session, target, order):
        pass


def renewal_confirmation(session, actor, sub):
    target = gifts.VerifiedGiftRenewalTarget(sub.id, sub.user_id, uuid4())
    registry = CurrentLinkFixture(target)
    preview = gifts.resolve_renewal_target(session, actor, target, registry)
    return gifts.ConfirmedGift(preview, target, registry)
