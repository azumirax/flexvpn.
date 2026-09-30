import pytest
from pydantic import ValidationError

from flexvpn.settings import Settings


@pytest.mark.parametrize(
    "origin",
    [
        "http://localhost:3001",
        "https://admin.example.test/",
        "https://admin.example.test/path",
        "https://admin.example.test?query=1",
        "https://admin.example.test#fragment",
        "https://user:password@admin.example.test",
        "*",
        "https://*.example.test",
        "https://admin.example.test:99999",
        "https://admin.example.test ",
    ],
)
def test_admin_origins_must_be_exact_https_origins(origin: str) -> None:
    with pytest.raises(ValidationError):
        Settings(admin_session_origins=(origin,))


@pytest.mark.parametrize("seconds", [0, 59, 86401])
def test_session_lifetime_bounds(seconds: int) -> None:
    with pytest.raises(ValidationError):
        Settings(admin_session_lifetime_seconds=seconds)


def test_local_https_is_supported_without_weakening_cookies() -> None:
    assert Settings(admin_session_origins=("https://localhost:3001",)).admin_session_origins == (
        "https://localhost:3001",
    )
