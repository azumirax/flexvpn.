"""Instance state manifest and registry (root-owned, mode 0600)."""

from __future__ import annotations

import fcntl
import json
import os
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from flexvpn_ops import MANIFEST_SCHEMA

REGISTRY_DIR = Path(os.environ.get("FLEXVPN_OPS_REGISTRY", "/etc/flexvpn/instances"))
MANAGER_LIB = Path(os.environ.get("FLEXVPN_OPS_LIB", "/usr/local/lib/flexvpn"))
MANAGER_BIN = Path(os.environ.get("FLEXVPN_OPS_BIN", "/usr/local/bin/flexvpn"))
OWNED_MARKER = "# FlexVPN manager wrapper (installed by scripts/install.sh)"


class ManifestError(RuntimeError):
    pass


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def write_private_json(path: Path, data: dict[str, Any]) -> None:
    """Atomic 0600 write; refuses to follow a symlink at the destination."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink():
        raise ManifestError(f"Refusing to write through a symlink: {path}")
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def read_private_json(path: Path) -> dict[str, Any]:
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(descriptor, encoding="utf-8") as handle:
        info = os.fstat(handle.fileno())
        if info.st_uid != os.geteuid() and info.st_uid != 0:
            raise ManifestError(f"{path} is not owned by root")
        if info.st_mode & 0o022:
            raise ManifestError(f"{path} is writable by other users")
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ManifestError(f"{path} is not a JSON object")
    return data


@dataclass
class Instance:
    data: dict[str, Any]

    @property
    def name(self) -> str:
        return str(self.data["instance"])

    @property
    def instance_id(self) -> str:
        return str(self.data["instance_id"])

    @property
    def project(self) -> str:
        return str(self.data["project"])

    @property
    def base_dir(self) -> Path:
        return Path(self.data["base_dir"])

    @property
    def backup_dir(self) -> Path:
        return Path(self.data["backup_dir"])

    @property
    def app_dir(self) -> Path:
        return self.base_dir / "app"

    @property
    def env_file(self) -> Path:
        return self.base_dir / "instance.env"

    @property
    def override_file(self) -> Path:
        return self.base_dir / "compose.instance.yaml"

    @property
    def state_dir(self) -> Path:
        return self.base_dir / "state"

    @property
    def manifest_path(self) -> Path:
        return self.state_dir / "manifest.json"

    @property
    def log_path(self) -> Path:
        return self.state_dir / "flexvpn-ops.log"

    @property
    def proxy_dir(self) -> Path:
        return self.base_dir / "proxy"

    @property
    def settings(self) -> dict[str, Any]:
        return self.data.setdefault("settings", {})

    @property
    def owned(self) -> dict[str, Any]:
        return self.data.setdefault("owned", {})

    @property
    def status(self) -> str:
        return str(self.data.get("status", "unknown"))

    @property
    def commit(self) -> str:
        return str(self.data.get("source", {}).get("commit", ""))

    @property
    def image_tag(self) -> str:
        return self.commit[:12] or "unknown"

    def phase_done(self, phase: str) -> bool:
        return self.data.get("phases", {}).get(phase) == "done"

    def mark_phase(self, phase: str) -> None:
        self.data.setdefault("phases", {})[phase] = "done"
        self.save()

    def add_history(self, action: str, result: str, **details: Any) -> None:
        entry = {"at": now(), "action": action, "result": result, **details}
        history = self.data.setdefault("history", [])
        history.append(entry)
        del history[:-200]

    def save(self) -> None:
        self.data["updated_at"] = now()
        write_private_json(self.manifest_path, self.data)

    @contextmanager
    def lock(self) -> Iterator[None]:
        """One mutating manager operation per instance at a time."""
        self.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self.state_dir / "lock"
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ManifestError("Another FlexVPN manager operation is running for this instance.") from None
            yield
        finally:
            os.close(descriptor)


def new_instance(name: str, instance_id: str, base_dir: Path, backup_dir: Path, project: str) -> Instance:
    return Instance(
        {
            "schema": MANIFEST_SCHEMA,
            "instance": name,
            "instance_id": instance_id,
            "project": project,
            "base_dir": str(base_dir),
            "backup_dir": str(backup_dir),
            "status": "installing",
            "created_at": now(),
            "phases": {},
            "settings": {},
            "owned": {"packages": [], "images": []},
            "history": [],
        }
    )


def load(path: Path) -> Instance:
    data = read_private_json(path)
    schema = data.get("schema")
    if not isinstance(schema, int) or schema > MANIFEST_SCHEMA:
        raise ManifestError("This manifest was written by a newer FlexVPN manager; update the manager first.")
    for key in ("instance", "instance_id", "project", "base_dir", "backup_dir"):
        if not isinstance(data.get(key), str) or not data[key]:
            raise ManifestError(f"Manifest field '{key}' is missing")
    return Instance(data)


def register(instance: Instance) -> None:
    write_private_json(
        REGISTRY_DIR / f"{instance.name}.json",
        {
            "instance": instance.name,
            "instance_id": instance.instance_id,
            "base_dir": str(instance.base_dir),
        },
    )


def unregister(name: str) -> None:
    path = REGISTRY_DIR / f"{name}.json"
    if path.is_file() and not path.is_symlink():
        path.unlink()


def registered() -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    if not REGISTRY_DIR.is_dir():
        return result
    for path in sorted(REGISTRY_DIR.glob("*.json")):
        try:
            entry = read_private_json(path)
        except (OSError, ValueError, ManifestError):
            continue
        name = entry.get("instance")
        if isinstance(name, str) and path.stem == name:
            result[name] = entry
    return result


def load_registered(name: str) -> Instance:
    entries = registered()
    if name not in entries:
        raise ManifestError(f"No FlexVPN instance named '{name}' is registered on this server.")
    entry = entries[name]
    instance = load(Path(entry["base_dir"]) / "state" / "manifest.json")
    if instance.instance_id != entry.get("instance_id") or instance.name != name:
        raise ManifestError("Registry entry and instance manifest do not match.")
    return instance
