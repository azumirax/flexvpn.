"""Read-only TCP listener inspection from /proc (no packets are sent)."""

from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass, field
from pathlib import Path

LISTEN = "0A"
WILDCARDS = {"0.0.0.0", "::"}


@dataclass
class Listener:
    address: str
    port: int
    inode: int
    processes: list[str] = field(default_factory=list)

    @property
    def scope(self) -> str:
        if self.address in WILDCARDS:
            return "all interfaces"
        try:
            if ipaddress.ip_address(self.address).is_loopback:
                return "loopback only"
        except ValueError:
            pass
        return f"address {self.address}"

    @property
    def process_label(self) -> str:
        return ", ".join(sorted(set(self.processes))) or "unknown process (run as root to see)"


def _decode_address(hex_address: str) -> str:
    raw = bytes.fromhex(hex_address)
    if len(raw) == 4:
        return str(ipaddress.IPv4Address(raw[::-1]))
    # /proc stores IPv6 as four host-order 32-bit words.
    words = b"".join(raw[i : i + 4][::-1] for i in range(0, 16, 4))
    address = ipaddress.IPv6Address(words)
    mapped = address.ipv4_mapped
    return str(mapped) if mapped else str(address)


def _socket_owners(proc: Path) -> dict[int, list[str]]:
    owners: dict[int, list[str]] = {}
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            name = (entry / "comm").read_text().strip()
            fds = list((entry / "fd").iterdir())
        except OSError:
            continue
        for fd in fds:
            try:
                target = os.readlink(fd)
            except OSError:
                continue
            if target.startswith("socket:["):
                owners.setdefault(int(target[8:-1]), []).append(name)
    return owners


def tcp_listeners(proc: Path = Path("/proc")) -> list[Listener]:
    listeners: list[Listener] = []
    for table in ("net/tcp", "net/tcp6"):
        try:
            lines = (proc / table).read_text().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            parts = line.split()
            if len(parts) < 10 or parts[3] != LISTEN:
                continue
            address, _, port = parts[1].partition(":")
            listeners.append(Listener(_decode_address(address), int(port, 16), int(parts[9])))
    owners = _socket_owners(proc)
    for listener in listeners:
        listener.processes = owners.get(listener.inode, [])
    return listeners


def udp_bound(port: int, proc: Path = Path("/proc")) -> bool:
    for table in ("net/udp", "net/udp6"):
        try:
            lines = (proc / table).read_text().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            parts = line.split()
            if len(parts) > 2 and int(parts[1].partition(":")[2], 16) == port:
                return True
    return False


def conflicts(listeners: list[Listener], port: int, bind_address: str = "127.0.0.1") -> list[Listener]:
    """Listeners that would make binding bind_address:port fail.

    A listener on a different specific address does not conflict; a wildcard listener or one
    on the same address does.
    """
    found = []
    for listener in listeners:
        if listener.port != port:
            continue
        if listener.address in WILDCARDS or bind_address in WILDCARDS or listener.address == bind_address:
            found.append(listener)
    return found


def by_port(listeners: list[Listener]) -> dict[int, list[Listener]]:
    result: dict[int, list[Listener]] = {}
    for listener in listeners:
        result.setdefault(listener.port, []).append(listener)
    return result
