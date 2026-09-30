from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FLEXVPN_", extra="ignore")

    database_url: SecretStr = SecretStr(
        "postgresql+psycopg://flexvpn:flexvpn_local_only@127.0.0.1:5432/flexvpn"
    )
    redis_url: SecretStr = SecretStr("redis://127.0.0.1:6379/0")
    config_file: Path = Path("/run/flexvpn/bootstrap.json")
