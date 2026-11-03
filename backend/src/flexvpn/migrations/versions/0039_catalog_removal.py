"""Delete, archive, restore and move catalog records (Issue #78, spec §6.4, R6–R8, G11).

- `protect_catalog_record` (full text): categories and products may be deleted (their foreign
  keys refuse any with history); a version only while it is not the current one. An archived
  category or product changes only from archived to disabled (a product only while its
  category is not archived), replacing the archive-is-final rule of G11. A product may move to
  another category while neither the product nor the target category is archived. A version's
  `availability` may become `archived` only while it is not current, and an archived version is
  never selected again; every term stays immutable.
- `protect_phase2c_record`: a provider mapping may be deleted while no subscription term names
  it (the composite foreign keys refuse any other reference).
- audit actions `category.*`, `product.*` and `version.*` for archive, restore, move and delete.
0038 code keeps working: it never deletes these rows or sets an archived version.
Downgrade refuses once a new action is recorded or a version is archived (forward recovery).
"""

import importlib

import sqlalchemy as sa
from alembic import op

revision = "0039_catalog_removal"
down_revision = "0038_payment_sms_removal"
branch_labels = None
depends_on = None

_part3 = importlib.import_module("flexvpn.migrations.versions.0027_p5_part3")
_previous = importlib.import_module("flexvpn.migrations.versions.0038_payment_sms_removal")
ACTIONS = [*_previous.ACTIONS, *_previous.NEW_ACTIONS]
NEW_ACTIONS = [
    "category.archived",
    "category.restored",
    "category.deleted",
    "product.archived",
    "product.restored",
    "product.moved",
    "product.deleted",
    "version.archived",
    "version.deleted",
]

# 0004, unchanged since.
OLD_CATALOG = """
CREATE OR REPLACE FUNCTION protect_catalog_record() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'Catalog records must be retained';
            END IF;
            IF TG_TABLE_NAME = 'product_versions' THEN
                IF (to_jsonb(NEW) - 'is_current') IS DISTINCT FROM
                   (to_jsonb(OLD) - 'is_current') THEN
                    RAISE EXCEPTION 'Published product version is immutable';
                END IF;
            ELSE
                IF NEW.id IS DISTINCT FROM OLD.id OR
                   NEW.created_at IS DISTINCT FROM OLD.created_at OR
                   (OLD.state = 'archived' AND NEW IS DISTINCT FROM OLD) THEN
                    RAISE EXCEPTION 'Catalog identity and archived records are immutable';
                END IF;
                IF TG_TABLE_NAME = 'products' THEN
                    IF NEW.category_id IS DISTINCT FROM OLD.category_id THEN
                        RAISE EXCEPTION 'Product category is immutable';
                    END IF;
                END IF;
                NEW.updated_at = statement_timestamp();
            END IF;
            RETURN NEW;
        END $$
"""

CATALOG = """
CREATE OR REPLACE FUNCTION protect_catalog_record() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    -- Conditions on table-specific fields are nested: PL/pgSQL resolves every record field of
    -- an expression, whatever the table.
    IF TG_OP = 'DELETE' THEN
        -- Issue #78: foreign keys refuse any category, product or version with history.
        IF TG_TABLE_NAME = 'product_versions' THEN
            IF OLD.is_current THEN
                RAISE EXCEPTION 'The current product version cannot be deleted';
            END IF;
        END IF;
        RETURN OLD;
    END IF;
    IF TG_TABLE_NAME = 'product_versions' THEN
        IF (to_jsonb(NEW) - ARRAY['is_current','availability']) IS DISTINCT FROM
           (to_jsonb(OLD) - ARRAY['is_current','availability']) THEN
            RAISE EXCEPTION 'Published product version is immutable';
        END IF;
        IF NEW.availability IS DISTINCT FROM OLD.availability
           AND (NEW.availability <> 'archived' OR OLD.is_current OR NEW.is_current) THEN
            RAISE EXCEPTION
                'Published product version is immutable; not current may be archived only';
        END IF;
        IF OLD.availability = 'archived' AND NEW.is_current THEN
            RAISE EXCEPTION 'An archived product version cannot be selected';
        END IF;
    ELSE
        IF NEW.id IS DISTINCT FROM OLD.id OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
            RAISE EXCEPTION 'Catalog identity and archived records are immutable';
        END IF;
        IF OLD.state = 'archived' AND NEW IS DISTINCT FROM OLD THEN
            IF NEW.state <> 'disabled'
               OR (to_jsonb(NEW) - ARRAY['state','updated_at'])
                  IS DISTINCT FROM (to_jsonb(OLD) - ARRAY['state','updated_at']) THEN
                RAISE EXCEPTION 'Catalog identity and archived records are immutable';
            END IF;
        END IF;
        IF TG_TABLE_NAME = 'products' THEN
            IF OLD.state = 'archived' AND NEW.state = 'disabled' AND EXISTS (
                SELECT 1 FROM product_categories c
                WHERE c.id = NEW.category_id AND c.state = 'archived') THEN
                RAISE EXCEPTION 'Catalog identity and archived records are immutable';
            END IF;
            IF NEW.category_id IS DISTINCT FROM OLD.category_id AND (OLD.state = 'archived'
               OR EXISTS (SELECT 1 FROM product_categories c
                          WHERE c.id = NEW.category_id AND c.state = 'archived')) THEN
                RAISE EXCEPTION 'Product category is immutable while archived';
            END IF;
        END IF;
        NEW.updated_at = statement_timestamp();
    END IF;
    RETURN NEW;
END $$
"""

PHASE2C_DELETE = "RAISE EXCEPTION 'Subscription/provider history must be retained';"
# Nested: PL/pgSQL resolves every record field of a condition, whatever the table.
PHASE2C_MAPPING_DELETE = (
    """IF TG_TABLE_NAME = 'product_provider_mappings' THEN
                IF NOT EXISTS (SELECT 1 FROM subscription_terms WHERE mapping_id = OLD.id) THEN
                    RETURN OLD;
                END IF;
            END IF;
            """
    + PHASE2C_DELETE
)


def _replace_function(name: str, before: str, after: str) -> None:
    definition = op.get_bind().scalar(
        sa.text("SELECT pg_get_functiondef(CAST(:name AS regprocedure))"), {"name": name + "()"}
    )
    if not isinstance(definition, str) or definition.count(before) != 1:
        raise RuntimeError("Unexpected previous migration function definition")
    op.execute(definition.replace(before, after))


def upgrade() -> None:
    op.execute(CATALOG)
    _replace_function("protect_phase2c_record", PHASE2C_DELETE, PHASE2C_MAPPING_DELETE)
    _part3._replace_check(
        "ck_admin_audit_action", "admin_audit_logs", _part3._in("action", ACTIONS + NEW_ACTIONS)
    )


def downgrade() -> None:
    actions = ", ".join(f"'{action}'" for action in NEW_ACTIONS)
    op.execute(
        f"""DO $$ BEGIN
        IF EXISTS(SELECT 1 FROM product_versions WHERE availability = 'archived')
           OR EXISTS(SELECT 1 FROM admin_audit_logs WHERE action IN ({actions}))
        THEN RAISE EXCEPTION 'Catalog removal history exists; use forward recovery';
        END IF; END $$"""
    )
    _part3._replace_check(
        "ck_admin_audit_action", "admin_audit_logs", _part3._in("action", ACTIONS)
    )
    _replace_function("protect_phase2c_record", PHASE2C_MAPPING_DELETE, PHASE2C_DELETE)
    op.execute(OLD_CATALOG)
