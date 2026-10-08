"""One navigation policy shared by all native Telegram flows."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Navigation:
    depth: int
    back_callback: str | None = None
    home_callback: str = "nav:home"

    def __post_init__(self) -> None:
        if self.depth < 0:
            raise ValueError("Navigation depth cannot be negative")
        if self.depth > 0 and not self.back_callback:
            raise ValueError("Nested navigation requires an exact logical parent")
        for value in (self.back_callback, self.home_callback):
            if value is not None and len(value.encode("utf-8")) > 64:
                raise ValueError("Telegram callback data exceeds 64 bytes")


def labels(navigation: Navigation) -> list[tuple[str, str]]:
    if navigation.depth == 0:
        return []
    result = [("بازگشت", navigation.back_callback or navigation.home_callback)]
    if navigation.depth >= 2:
        result.append(("خانه", navigation.home_callback))
    return result
