import asyncio
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError
from test_live_provisioning import prepared  # noqa: F401
from test_test_offers import foundation  # noqa: F401

from flexvpn import provisioning


def test_main_to_e2_seconds_preserves_immutable_terms(engine):
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    command.downgrade(config, "0014_testoffers_provider")
    user, connection, group, sub, term, source = [uuid4() for _ in range(6)]
    params = dict(user=user, connection=connection, group=group, sub=sub, term=term, source=source)
    with engine.begin() as c:
        c.execute(text("INSERT INTO users(id) VALUES (:user)"), params)
        c.execute(
            text(
                "INSERT INTO provider_connections(id,provider_type,name,endpoint,secret_ref) "
                "VALUES (:connection,'pasarguard','old','https://example.test','secret://old')"
            ),
            params,
        )
        c.execute(
            text(
                "INSERT INTO provider_groups(id,provider_connection_id,external_id,name) "
                "VALUES (:group,:connection,'9','old')"
            ),
            params,
        )
        c.execute(
            text(
                "INSERT INTO subscriptions(id,user_id,kind,state,"
                "provider_connection_id,provider_group_id) "
                "VALUES (:sub,:user,'trial','provisioning',:connection,:group)"
            ),
            params,
        )
        c.execute(
            text(
                "INSERT INTO subscription_terms(id,subscription_id,grant_kind,source_ref,"
                "traffic_bytes,duration_days,carried_bytes,resulting_bytes,effective_at) "
                "VALUES (:term,:sub,'trial',:source,1000,37,0,1000,now())"
            ),
            params,
        )
        before = c.execute(
            text("SELECT to_jsonb(t) FROM subscription_terms t WHERE id=:term"), params
        ).scalar()
    command.upgrade(config, "head")
    command.check(config)
    with engine.connect() as c:
        after = c.execute(
            text("SELECT to_jsonb(t) FROM subscription_terms t WHERE id=:term"), params
        ).scalar()
    assert after.pop("duration_seconds") == before.pop("duration_days") * 86400
    before["validity_start"] = "first_connection"
    assert before == after
    assert "duration_days" not in {
        c["name"] for c in inspect(engine).get_columns("subscription_terms")
    }
    with engine.begin() as c, pytest.raises(DBAPIError, match="immutable"):
        c.execute(text("UPDATE subscription_terms SET duration_seconds=1 WHERE id=:term"), params)


def test_e2_ownership_history_blocks_downgrade(engine, prepared):  # noqa: F811
    panel, op, *_ = prepared
    # The create identity is bound by the executor (P5), so deliver it first.
    asyncio.run(provisioning.execute_operation(engine, op, panel.factory))
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    with pytest.raises(DBAPIError, match="E.2 history"):
        command.downgrade(config, "0014_testoffers_provider")
    with engine.begin() as c, pytest.raises(DBAPIError):
        c.execute(text("DELETE FROM provider_bindings"))
