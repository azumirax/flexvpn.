"""Synthetic READ responses shaped after the official PasarGuard source models (Issue #83).

Contract verified on source only, no panel was contacted:
- v5.4.1 b56ffe369f542152c52c69733205baeaf3f6e4cd
- v5.5.1 eba70d68eaa5a89e34ffebb47c8fd5ce054d0e43
- v5.6.0 2b75db15cb0019a00252c59f9d1c34e6082a121f
`app/models/system.py:SystemResourceStats` (version, uptime_seconds, optional resource metrics),
`app/models/group.py:GroupsResponse/GroupResponse` (id, name, inbound_tags, is_disabled,
total_users) and `app/models/user.py:UserResponse` are unchanged between these tags for the
fields FlexVPN reads; extra fields are ignored by the adapter. These fixtures are not evidence of
a live panel and never of write compatibility.
"""

UPSTREAM = {
    "5.4.1": "b56ffe369f542152c52c69733205baeaf3f6e4cd",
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
