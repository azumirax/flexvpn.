"""PasarGuard compatibility status per connection and capability (Issue #83).

- `provider_compatibility`: one row per connection with the latest reported panel version
  (metadata), the previous version and when it changed, the last API check attempt and the
  last fully compatible check, a sanitized error code, the bounded next automatic check time,
  a 48-bit keyed key revision (never the key) and, separately, the group synchronization's
  last attempt, last success, sanitized error and group count.
- `provider_capability_results`: the latest result of each capability. READ capabilities
  (`system`, `groups`, `group`, `account`, `account_lookup`) come from read-only probes; WRITE
  capabilities (`create`, `modify`, `next_plan`, `activate_next`, `disable`, `revoke_sub`,
  `delete`) only from real outcomes, with the adapter contract revision and when a restriction
  began; `scope` (part of the key) is the plan version of a create the panel rejected, else
  empty. The version is never a gate.
- `provider_groups.removed_at`: set when a complete, validated sync no longer lists the group;
  the row stays for history and is never deleted.
- Both tables are bound to the origin and secret slot that were checked, contain no keys, links
  or account data, and are deleted with their connection (ON DELETE CASCADE).
- audit actions `provider.compatibility_checked`, `provider.capability_restriction_cleared`.
Downgrade drops the two diagnostics tables (no business data) and the group column, and refuses
while a new audit action or a removed group is recorded (history is retained).
"""

import importlib

import sqlalchemy as sa
from alembic import op

revision = "0042_provider_compatibility"
down_revision = "0041_provider_connections"
branch_labels = None
depends_on = None

_part3 = importlib.import_module("flexvpn.migrations.versions.0027_p5_part3")
_previous = importlib.import_module("flexvpn.migrations.versions.0041_provider_connections")
ACTIONS = [*_previous.ACTIONS, *_previous.NEW_ACTIONS]
NEW_ACTIONS = ["provider.compatibility_checked", "provider.capability_restriction_cleared"]
CAPABILITIES = (
    "'system', 'groups', 'group', 'account', 'account_lookup', 'create', 'modify', "
    "'next_plan', 'activate_next', 'disable', 'revoke_sub', 'delete'"
)

VERSION = "^[!-~]{1,64}$"
CODE = "^[a-z_]{1,64}$"


def _connection() -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        "connection_id",
        sa.Uuid(),
        sa.ForeignKey("provider_connections.id", ondelete="CASCADE"),
        primary_key=True,
    )


def upgrade() -> None:
    op.create_table(
        "provider_compatibility",
        _connection(),
        sa.Column("endpoint", sa.String(2048), nullable=False),
        sa.Column("secret_ref", sa.String(512), nullable=False),
        sa.Column("observed_version", sa.String(64)),
        sa.Column("version_observed_at", sa.DateTime(timezone=True)),
        sa.Column("previous_version", sa.String(64)),
        sa.Column("version_changed_at", sa.DateTime(timezone=True)),
        sa.Column("checked_at", sa.DateTime(timezone=True)),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("last_error_code", sa.String(64)),
        sa.Column("check_trigger", sa.String(16)),
        sa.Column("failure_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "next_check_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("key_revision", sa.String(12)),
        sa.Column("group_sync_attempt_at", sa.DateTime(timezone=True)),
        sa.Column("group_sync_success_at", sa.DateTime(timezone=True)),
        sa.Column("group_sync_error", sa.String(64)),
        sa.Column("group_sync_count", sa.Integer()),
        sa.CheckConstraint("failure_count >= 0", name="ck_compat_failures"),
        sa.CheckConstraint(
            "key_revision IS NULL OR key_revision ~ '^[0-9a-f]{12}$'", name="ck_compat_key"
        ),
        sa.CheckConstraint(
            f"group_sync_error IS NULL OR group_sync_error ~ '{CODE}'",
            name="ck_compat_sync_error",
        ),
        sa.CheckConstraint(
            "group_sync_count IS NULL OR group_sync_count >= 0", name="ck_compat_sync_count"
        ),
        sa.CheckConstraint(
            f"observed_version IS NULL OR observed_version ~ '{VERSION}'",
            name="ck_compat_version",
        ),
        sa.CheckConstraint(
            f"previous_version IS NULL OR previous_version ~ '{VERSION}'",
            name="ck_compat_previous_version",
        ),
        sa.CheckConstraint(
            f"last_error_code IS NULL OR last_error_code ~ '{CODE}'", name="ck_compat_error"
        ),
        sa.CheckConstraint(
            "check_trigger IS NULL OR check_trigger IN "
            "('manual', 'auto', 'version_changed', 'refresh')",
            name="ck_compat_trigger",
        ),
    )
    op.create_table(
        "provider_capability_results",
        _connection(),
        sa.Column("capability", sa.String(32), primary_key=True),
        sa.Column("scope", sa.String(200), primary_key=True, server_default=""),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("error_code", sa.String(64)),
        sa.Column("observed_version", sa.String(64)),
        sa.Column("endpoint", sa.String(2048), nullable=False),
        sa.Column("secret_ref", sa.String(512), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_success_at", sa.DateTime(timezone=True)),
        sa.Column("adapter_contract", sa.String(32)),
        sa.Column("restricted_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(f"capability IN ({CAPABILITIES})", name="ck_capability_name"),
        sa.CheckConstraint("scope = '' OR capability = 'create'", name="ck_capability_scope"),
        sa.CheckConstraint(
            "status IN ('compatible', 'incompatible', 'permission_denied', 'unavailable', "
            "'not_tested')",
            name="ck_capability_status",
        ),
        sa.CheckConstraint(
            f"error_code IS NULL OR error_code ~ '{CODE}'", name="ck_capability_error"
        ),
        sa.CheckConstraint(
            f"observed_version IS NULL OR observed_version ~ '{VERSION}'",
            name="ck_capability_version",
        ),
        sa.CheckConstraint(
            "(status = 'compatible') = (error_code IS NULL) OR status = 'not_tested'",
            name="ck_capability_error_status",
        ),
    )
    op.add_column("provider_groups", sa.Column("removed_at", sa.DateTime(timezone=True)))
    _part3._replace_check(
        "ck_admin_audit_action", "admin_audit_logs", _part3._in("action", ACTIONS + NEW_ACTIONS)
    )


def downgrade() -> None:
    actions = ", ".join(f"'{action}'" for action in NEW_ACTIONS)
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS(SELECT 1 FROM admin_audit_logs WHERE action IN ({actions})) THEN
                RAISE EXCEPTION 'Compatibility checks were audited; use forward recovery';
            END IF;
            IF EXISTS(SELECT 1 FROM provider_groups WHERE removed_at IS NOT NULL) THEN
                RAISE EXCEPTION 'Removed provider groups are recorded; use forward recovery';
            END IF;
        END $$;
        """
    )
    _part3._replace_check(
        "ck_admin_audit_action", "admin_audit_logs", _part3._in("action", ACTIONS)
    )
    op.drop_column("provider_groups", "removed_at")
    op.drop_table("provider_capability_results")
    op.drop_table("provider_compatibility")
