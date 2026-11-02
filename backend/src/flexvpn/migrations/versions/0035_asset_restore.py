"""Restore and rename media assets (Admin CRUD audit G9, spec §6.3, Stage 5D).

Additive: the audit actions `asset.restored` and `asset.updated`. `media_assets` already allows
clearing `archived_at` and changing `label` (no trigger guards it); the stored file is never
touched. Downgrade refuses once either action is recorded (forward recovery keeps that history).
"""

import importlib

from alembic import op

revision = "0035_asset_restore"
down_revision = "0034_role_archive"
branch_labels = None
depends_on = None

_part3 = importlib.import_module("flexvpn.migrations.versions.0027_p5_part3")
_roles = importlib.import_module("flexvpn.migrations.versions.0034_role_archive")
ACTIONS = [*_roles.ACTIONS, *_roles.NEW_ACTIONS]
NEW_ACTIONS = ["asset.restored", "asset.updated"]


def upgrade() -> None:
    _part3._replace_check(
        "ck_admin_audit_action", "admin_audit_logs", _part3._in("action", ACTIONS + NEW_ACTIONS)
    )


def downgrade() -> None:
    op.execute(
        """DO $$ BEGIN
        IF EXISTS(SELECT 1 FROM admin_audit_logs
                  WHERE action IN ('asset.restored', 'asset.updated'))
        THEN RAISE EXCEPTION 'Asset restore history exists; use forward recovery';
        END IF; END $$"""
    )
    _part3._replace_check(
        "ck_admin_audit_action", "admin_audit_logs", _part3._in("action", ACTIONS)
    )
