"""Bot process shell; customer handlers arrive in Phase 4."""

from flexvpn.bootstrap import load_config
from flexvpn.settings import Settings


def main() -> None:
    try:
        load_config(Settings().config_file)
    except (ValueError, OSError):
        raise SystemExit(
            "Bot configuration missing or invalid; run the installation wizard."
        ) from None
    print("Bot configuration valid. Polling is disabled until Phase 4 handlers are implemented.")


if __name__ == "__main__":
    main()
