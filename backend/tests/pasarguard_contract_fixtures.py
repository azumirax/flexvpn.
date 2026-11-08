"""Synthetic responses shaped after the official PasarGuard source models (Issue #83).

Contract verified on source only, no panel was contacted:
- v5.4.1 b56ffe369f542152c52c69733205baeaf3f6e4cd
- v5.5.0 5eb8628cfe6db233ed2a6bbaf53f0ed497e797f9 (same relevant files as v5.5.1)
- v5.5.1 eba70d68eaa5a89e34ffebb47c8fd5ce054d0e43
- v5.6.0 2b75db15cb0019a00252c59f9d1c34e6082a121f (latest release, 2026-11-03)
`app/models/system.py:SystemResourceStats` (version, uptime_seconds, optional resource metrics),
`app/models/group.py:GroupsResponse/GroupResponse` (id, name, inbound_tags, is_disabled,
total_users) and `app/models/user.py:UserResponse` are unchanged between these tags for the
fields the adapter reads; the routes, permissions and status codes of every write it sends
(POST /api/user 201, PUT /api/user/by-id/{id} 200, PUT .../disabled 200, POST .../revoke_sub 200,
POST .../active_next 200, DELETE /api/user/by-id/{id} 204) are identical too. v5.6.0 adds
`proxy_settings.masque` (ignored), bounds `next_plan.expire` to 0..2**31-1 (the adapter's own
bound) and, from v5.5.0, keeps an omitted `next_plan` on a partial PUT (the adapter never sends
a PUT while a next plan is staged). Extra fields are ignored. These fixtures are not evidence of
a live panel.
"""

UPSTREAM = {
    "5.4.1": "b56ffe369f542152c52c69733205baeaf3f6e4cd",
    "5.5.0": "5eb8628cfe6db233ed2a6bbaf53f0ed497e797f9",
    "5.5.1": "eba70d68eaa5a89e34ffebb47c8fd5ce054d0e43",
    "5.6.0": "2b75db15cb0019a00252c59f9d1c34e6082a121f",
}


def resources(version: str) -> dict[str, object]:
    return {
        "version": version,
        "uptime_seconds": 86_400,
        "mem_total": 4_000_000_000,
        "mem_used": 1_000_000_000,
        "disk_total": 40_000_000_000,
        "disk_used": 9_000_000_000,
        "cpu_cores": 2,
        "cpu_usage": 3.5,
    }


def group(group_id: int = 9, *, disabled: bool = False) -> dict[str, object]:
    return {
        "id": group_id,
        "name": "Synthetic group",
        "inbound_tags": ["VLESS TCP"],
        "is_disabled": disabled,
        "total_users": 3,
    }


def groups(*ids: int, total: int | None = None) -> dict[str, object]:
    return {"groups": [group(i) for i in ids], "total": len(ids) if total is None else total}


def proxies(version: str) -> dict[str, object]:
    """`ProxyTable` as the panel serializes it; v5.6.0 adds a masque password."""
    table: dict[str, object] = {
        "vmess": {"id": "00000000-0000-4000-8000-000000000001"},
        "vless": {"id": "00000000-0000-4000-8000-000000000002", "flow": ""},
        "trojan": {"password": "synthetic-trojan"},
        "shadowsocks": {"password": "synthetic-ss", "method": "chacha20-ietf-poly1305"},
        "wireguard": {"private_key": None, "public_key": None, "peer_ips": []},
    }
    if version.lstrip("v") >= "5.6.0":
        table["masque"] = {"password": "synthetic-masque"}
    return table


def user(version: str, base: dict[str, object]) -> dict[str, object]:
    """`UserResponse` of that tag: the base fields plus what the panel adds around them."""
    return {
        **base,
        "proxy_settings": proxies(version),
        "next_plan": None,
        "admin": None,
        "group_names": None,
        "hwid_limit": 0,
        "auto_delete_in_days": -1,
        "lifetime_used_traffic": base.get("lifetime_used_traffic", 0),
    }
