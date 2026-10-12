"""Prerequisite detection and operator-approved installation (Ubuntu apt only)."""

from __future__ import annotations

import base64
import hashlib
import os
import ssl
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from flexvpn_ops import docker, manifest, system
from flexvpn_ops.system import CommandError, Runner
from flexvpn_ops.ui import UI

DOCKER_KEY_URL = "https://download.docker.com/linux/ubuntu/gpg"
# Docker Release (CE deb) signing key, as published in Docker's installation documentation.
DOCKER_KEY_FINGERPRINT = "9DC858229FC7DD38854AE2D88D81803C0EBFCD88"
DOCKER_KEYRING = Path("/etc/apt/keyrings/docker.asc")
DOCKER_SOURCE = Path("/etc/apt/sources.list.d/docker.list")
DOCKER_PACKAGES = (
    "docker-ce",
    "docker-ce-cli",
    "containerd.io",
    "docker-buildx-plugin",
    "docker-compose-plugin",
)
APT_ENV = {"DEBIAN_FRONTEND": "noninteractive", "NEEDRESTART_MODE": "l"}


class PrereqError(RuntimeError):
    pass


def record_path() -> Path:
    return manifest.REGISTRY_DIR.parent / "installed-prerequisites.json"


def recorded() -> dict[str, list[str]]:
    """Software this installer added to the server, kept even if an installation aborts later."""
    try:
        data = manifest.read_private_json(record_path())
    except (OSError, ValueError, manifest.ManifestError):
        return {"packages": [], "files": []}
    return {key: sorted({str(item) for item in data.get(key, [])}) for key in ("packages", "files")}


def _record(packages: list[str], files: list[str]) -> None:
    current = recorded()
    manifest.write_private_json(
        record_path(),
        {
            "packages": sorted({*current["packages"], *packages}),
            "files": sorted({*current["files"], *files}),
            "updated_at": manifest.now(),
        },
    )


@dataclass
class Action:
    description: str
    packages: tuple[str, ...] = ()
    kind: str = "apt"  # apt | docker-repo | start-docker


@dataclass
class PrereqPlan:
    actions: list[Action] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not self.actions


def openpgp_fingerprint(armored: str) -> str:
    """V4 fingerprint of the first public key in an ASCII-armored OpenPGP block (RFC 4880)."""
    lines = armored.strip().splitlines()
    try:
        start = lines.index("-----BEGIN PGP PUBLIC KEY BLOCK-----")
        end = lines.index("-----END PGP PUBLIC KEY BLOCK-----")
    except ValueError:
        raise PrereqError("Downloaded Docker key is not an OpenPGP public key block") from None
    body = lines[start + 1 : end]
    while body and ":" in body[0]:
        body.pop(0)  # armor headers
    payload = "".join(line for line in body if line and not line.startswith("="))
    data = base64.b64decode(payload)
    if not data or not data[0] & 0x80:
        raise PrereqError("Malformed OpenPGP packet")
    header = data[0]
    if header & 0x40:  # new format
        tag = header & 0x3F
        first = data[1]
        if first < 192:
            length, offset = first, 2
        elif first < 224:
            length, offset = ((first - 192) << 8) + data[2] + 192, 3
        elif first == 255:
            length, offset = int.from_bytes(data[2:6], "big"), 6
        else:
            raise PrereqError("Unsupported OpenPGP packet length")
    else:
        tag = (header >> 2) & 0x0F
        length_type = header & 0x03
        size = {0: 1, 1: 2, 2: 4}.get(length_type)
        if size is None:
            raise PrereqError("Unsupported OpenPGP packet length")
        length, offset = int.from_bytes(data[1 : 1 + size], "big"), 1 + size
    if tag != 6:
        raise PrereqError("First OpenPGP packet is not a public key")
    packet = data[offset : offset + length]
    if not packet or packet[0] != 4:
        raise PrereqError("Only version 4 OpenPGP keys are supported")
    digest = hashlib.sha1(b"\x99" + len(packet).to_bytes(2, "big") + packet).hexdigest()  # noqa: S324
    return digest.upper()


def plan(runner: Runner, *, need_caddy: bool = False) -> PrereqPlan:
    result = PrereqPlan()
    info = system.os_info()
    missing_basic = tuple(package for package, tool in (("git", "git"), ("curl", "curl")) if not system.which(tool))
    if not Path("/etc/ssl/certs/ca-certificates.crt").exists():
        missing_basic = (*missing_basic, "ca-certificates")
    state = docker.inspect_docker(runner)
    need_docker_repo = False
    docker_packages: tuple[str, ...] = ()
    if not state.cli:
        if Path("/snap/bin/docker").exists():
            result.blockers.append(
                "Docker from Snap is installed but not usable here; the installer does not "
                "modify Snap packages. Use Docker Engine from Docker's apt repository."
            )
        else:
            need_docker_repo = True
            docker_packages = DOCKER_PACKAGES
    elif not state.compose_ok:
        if system.package_installed("docker-ce"):
            docker_packages = ("docker-compose-plugin",)
            need_docker_repo = not DOCKER_SOURCE.exists()
        elif system.package_installed("docker.io") and info.supported:
            docker_packages = ("docker-compose-v2",)
        else:
            result.blockers.append(
                f"Docker Compose {state.compose_version or 'plugin'} is missing or older than "
                "2.24.4 and Docker was not installed from a package the installer recognizes. "
                "Install the Compose v2 plugin manually, then rerun."
            )
    if (missing_basic or docker_packages or need_caddy) and not info.supported:
        result.blockers.append(
            f"{info.pretty} is not a verified distribution for automatic package installation. "
            "Install the missing software yourself: "
            + ", ".join([*missing_basic, *docker_packages, *(("caddy",) if need_caddy else ())])
        )
        return result
    if (missing_basic or docker_packages or need_caddy) and not system.which("apt-get"):
        result.blockers.append("apt-get is not available.")
        return result
    if missing_basic:
        result.actions.append(Action("Install from the Ubuntu archive: " + ", ".join(missing_basic), missing_basic))
    if need_docker_repo:
        result.actions.append(
            Action(
                "Add Docker's official apt repository (download.docker.com) after verifying its "
                f"signing key fingerprint {DOCKER_KEY_FINGERPRINT}",
                kind="docker-repo",
            )
        )
    if docker_packages:
        source = "Docker's repository" if docker_packages != ("docker-compose-v2",) else "the Ubuntu archive"
        result.actions.append(Action(f"Install from {source}: " + ", ".join(docker_packages), docker_packages))
    if state.cli and not state.daemon and system.systemd_running():
        result.actions.append(
            Action("Enable and start the Docker service (systemctl enable --now docker)", kind="start-docker")
        )
    elif not state.cli and docker_packages:
        result.actions.append(Action("Start the Docker service after installation", kind="start-docker"))
    if need_caddy and not system.which("caddy"):
        candidate = runner.run(["apt-cache", "policy", "caddy"], check=False).stdout
        if "Candidate: (none)" in candidate or "Candidate:" not in candidate:
            result.blockers.append(
                "Caddy is not available from this system's configured apt sources. Install Caddy "
                "yourself (see https://caddyserver.com/docs/install) or choose manual proxy mode."
            )
        else:
            result.actions.append(
                Action("Install Caddy from the Ubuntu archive (reverse proxy with automatic HTTPS)", ("caddy",))
            )
    return result


def describe(ui: UI, prereq_plan: PrereqPlan) -> None:
    for number, action in enumerate(prereq_plan.actions, start=1):
        ui.info(f"{number}. {action.description}")
    ui.info("Nothing else is upgraded or removed. Unrelated services are not restarted.")


def _check_apt_safe() -> None:
    busy = system.package_manager_busy()
    if busy:
        raise PrereqError(
            f"Another package operation is running ({', '.join(busy)}). Wait for it to finish "
            "(for example unattended-upgrades), then rerun the installer."
        )
    if system.dpkg_interrupted():
        raise PrereqError("dpkg reports an interrupted installation. Run `sudo dpkg --audit` and repair it first.")


def _apt_install(runner: Runner, packages: tuple[str, ...], recommends: bool) -> None:
    args = ["apt-get", "install", "-y"]
    if not recommends:
        args.append("--no-install-recommends")
    runner.run([*args, *packages], env=APT_ENV, timeout=1800)


def _add_docker_repo(runner: Runner, ui: UI) -> list[str]:
    created: list[str] = []
    info = system.os_info()
    if DOCKER_SOURCE.exists():
        if "download.docker.com" not in DOCKER_SOURCE.read_text(encoding="utf-8"):
            raise PrereqError(f"{DOCKER_SOURCE} exists with unexpected content; review it manually.")
        ui.info(f"Reusing existing {DOCKER_SOURCE}.")
        return created
    # Use the distribution CA bundle explicitly: minimal images lack OpenSSL's default cafile.
    bundle = Path("/etc/ssl/certs/ca-certificates.crt")
    context = ssl.create_default_context(cafile=str(bundle) if bundle.is_file() else None)
    with urllib.request.urlopen(DOCKER_KEY_URL, timeout=30, context=context) as response:  # noqa: S310
        armored = response.read(200_000).decode("ascii")
    fingerprint = openpgp_fingerprint(armored)
    if fingerprint != DOCKER_KEY_FINGERPRINT:
        raise PrereqError(f"Docker signing key fingerprint mismatch ({fingerprint}); refusing to trust it.")
    ui.ok(f"Docker signing key fingerprint verified: {fingerprint}")
    DOCKER_KEYRING.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    if not DOCKER_KEYRING.exists():
        DOCKER_KEYRING.write_text(armored, encoding="ascii")
        os.chmod(DOCKER_KEYRING, 0o644)
        created.append(str(DOCKER_KEYRING))
    elif openpgp_fingerprint(DOCKER_KEYRING.read_text(encoding="ascii")) != DOCKER_KEY_FINGERPRINT:
        raise PrereqError(f"{DOCKER_KEYRING} holds a different key; review it manually.")
    arch = runner.run(["dpkg", "--print-architecture"]).stdout.strip()
    DOCKER_SOURCE.write_text(
        f"deb [arch={arch} signed-by={DOCKER_KEYRING}] https://download.docker.com/linux/ubuntu "
        f"{info.codename} stable\n",
        encoding="ascii",
    )
    os.chmod(DOCKER_SOURCE, 0o644)
    created.append(str(DOCKER_SOURCE))
    runner.run(["apt-get", "update"], env=APT_ENV, timeout=600)
    return created


def execute(runner: Runner, ui: UI, prereq_plan: PrereqPlan) -> tuple[list[str], list[str]]:
    """Run the approved plan. Returns (packages newly installed, files created)."""
    _check_apt_safe()
    wanted = [package for action in prereq_plan.actions for package in action.packages]
    before = {package: system.package_installed(package) for package in wanted}
    created: list[str] = []
    installed: list[str] = []
    updated = False
    for action in prereq_plan.actions:
        ui.info(action.description)
        try:
            if action.kind == "docker-repo":
                created += _add_docker_repo(runner, ui)
                updated = True
            elif action.kind == "apt":
                if not updated:
                    runner.run(["apt-get", "update"], env=APT_ENV, timeout=600)
                    updated = True
                _apt_install(runner, action.packages, recommends=action.packages == DOCKER_PACKAGES)
            elif action.kind == "start-docker":
                if system.systemd_running():
                    runner.run(["systemctl", "enable", "--now", "docker"], timeout=180)
                else:
                    ui.warn(
                        "systemd is not running here; start the Docker daemon yourself "
                        "(for example `sudo dockerd &`), then rerun the installer."
                    )
        except (CommandError, OSError) as error:
            raise PrereqError(f"{action.description} failed: {error}") from None
        finally:
            installed = [p for p, was in before.items() if not was and system.package_installed(p)]
            _record(installed, created)
    return installed, created
