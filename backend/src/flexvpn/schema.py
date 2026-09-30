"""The packaged migration graph is the source of truth for schema readiness."""

from alembic.config import Config
from alembic.script import ScriptDirectory


def migration_heads(script_location: str = "flexvpn:migrations") -> frozenset[str]:
    config = Config()
    config.set_main_option("script_location", script_location)
    heads = frozenset(ScriptDirectory.from_config(config).get_heads())
    if not heads:
        raise RuntimeError("Application migrations are missing")
    return heads
