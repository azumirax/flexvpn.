"""Chat retention times as a versioned panel setting (stage 5E, spec §4.8 and §6.3).

Additive: the customer configuration kind `chat_retention`. Saves are new audited
`customer_configurations` rows, as for the other bot settings. An explicitly set environment
value still wins; without either the defaults apply. Older code ignores the kind.
Downgrade refuses while such a row exists (forward recovery keeps that history).
"""

import importlib

from alembic import op

revision = "0037_chat_retention_settings"
down_revision = "0036_payment_route_changes"
branch_labels = None
depends_on = None

_part3 = importlib.import_module("flexvpn.migrations.versions.0027_p5_part3")
OLD_KINDS = _part3.KINDS
KINDS = (
    "kind IN ('channels','guides','support','notifications','maintenance','content',"
    "'wallet','checkout','brand','chat_retention')"
)


def upgrade() -> None:
    _part3._replace_check("ck_customer_config_kind", "customer_configurations", KINDS)


def downgrade() -> None:
    op.execute(
        """DO $$ BEGIN
        IF EXISTS(SELECT 1 FROM customer_configurations WHERE kind = 'chat_retention')
        THEN RAISE EXCEPTION 'Chat retention settings exist; use forward recovery';
        END IF; END $$"""
    )
    _part3._replace_check("ck_customer_config_kind", "customer_configurations", OLD_KINDS)
