"""Docker and Compose access scoped to one FlexVPN instance."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from flexvpn_ops.config import compose_defines
from flexvpn_ops.manifest import Instance
from flexvpn_ops.system import CommandError, Runner, version_tuple, which

MIN_COMPOSE = (2, 24, 4)  # `!override` / `!reset` merge tags used by the generated override
MIN_ENGINE = (20, 10, 0)
RECOMMENDED_ENGINE = (24, 0, 0)
WRITERS = ("bot", "worker", "ops", "api", "admin", "payment")
ALL_SERVICES = ("db", "redis", "api", "worker", "ops", "admin", "payment", "bot")
# Services that the checked-out compose.yaml of an older release does not define yet.
OPTIONAL_SERVICES = ("ops",)


@dataclass
class DockerState:
    cli: bool
    daemon: bool
    engine_version: str
    compose_version: str
    error: str

    @property
    def compose_ok(self) -> bool:
        return version_tuple(self.compose_version) >= MIN_COMPOSE


def inspect_docker(runner: Runner) -> DockerState:
    if not which("docker"):
        return DockerState(False, False, "", "", "Docker CLI is not installed")
    info = runner.run(["docker", "version", "--format", "{{.Server.Version}}"], check=False, timeout=20)
    daemon = info.returncode == 0 and bool(info.stdout.strip())
    error = "" if daemon else (info.stderr.strip().splitlines() or ["daemon not reachable"])[-1]
    compose = runner.run(["docker", "compose", "version", "--short"], check=False, timeout=20)
    compose_version = compose.stdout.strip() if compose.returncode == 0 else ""
    return DockerState(True, daemon, info.stdout.strip() if daemon else "", compose_version, error)


def json_lines(text: str) -> list[dict[str, Any]]:
    """`docker ... --format json` prints one object per line (or one array on some versions)."""
    text = text.strip()
    if not text:
        return []
    if text.startswith("["):
        data = json.loads(text)
        return [item for item in data if isinstance(item, dict)]
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def list_containers(runner: Runner) -> list[dict[str, Any]]:
    result = runner.run(["docker", "ps", "-a", "--format", "{{json .}}"], check=False)
    return json_lines(result.stdout) if result.returncode == 0 else []


def list_volumes(runner: Runner) -> list[dict[str, Any]]:
    result = runner.run(["docker", "volume", "ls", "--format", "{{json .}}"], check=False)
    return json_lines(result.stdout) if result.returncode == 0 else []


def list_networks(runner: Runner) -> list[dict[str, Any]]:
    result = runner.run(["docker", "network", "ls", "--format", "{{json .}}"], check=False)
    return json_lines(result.stdout) if result.returncode == 0 else []


def list_projects(runner: Runner) -> list[dict[str, Any]]:
    result = runner.run(["docker", "compose", "ls", "-a", "--format", "json"], check=False)
    return json_lines(result.stdout) if result.returncode == 0 else []


def labels_of(runner: Runner, kind: str, name: str) -> dict[str, str] | None:
    """Labels of a volume/network/container/image, or None if it does not exist."""
    result = runner.run(["docker", kind, "inspect", "--format", "{{json .Labels}}", name], check=False)
    if result.returncode != 0:
        if kind == "container":
            result = runner.run(["docker", "inspect", "--format", "{{json .Config.Labels}}", name], check=False)
            if result.returncode == 0:
                return json.loads(result.stdout.strip() or "null") or {}
        return None
    return json.loads(result.stdout.strip() or "null") or {}


class Compose:
    """`docker compose` bound to one instance's project, files and private env file."""

    def __init__(self, instance: Instance, runner: Runner) -> None:
        self.instance = instance
        self.runner = runner

    def env(self) -> dict[str, str | None]:
        # COMPOSE_* variables from the operator's shell must not redirect this instance.
        return {
            "COMPOSE_PROJECT_NAME": None,
            "COMPOSE_FILE": None,
            "COMPOSE_PROFILES": None,
            "COMPOSE_ENV_FILES": None,
        }

    def base_args(self, profiles: tuple[str, ...] = ("bot",)) -> list[str]:
        args = [
            "docker",
            "compose",
            "--project-name",
            self.instance.project,
            "--project-directory",
            str(self.instance.app_dir),
            "--env-file",
            str(self.instance.env_file),
            "-f",
            str(self.instance.app_dir / "compose.yaml"),
            "-f",
            str(self.instance.override_file),
        ]
        for profile in profiles:
            args += ["--profile", profile]
        return args

    def run(
        self,
        *args: str,
        profiles: tuple[str, ...] = ("bot",),
        check: bool = True,
        timeout: float | None = 900,
        input_text: str | None = None,
        stdout_path: Path | None = None,
        stdin_path: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        return self.runner.run(
            [*self.base_args(profiles), *args],
            check=check,
            timeout=timeout,
            input_text=input_text,
            env=self.env(),
            stdout_path=stdout_path,
            stdin_path=stdin_path,
        )

    def interactive(self, *args: str) -> int:
        return self.runner.interactive([*self.base_args(), *args], env=self.env())

    def config_json(self) -> dict[str, Any]:
        result = self.run("config", "--format", "json", timeout=120)
        data = json.loads(result.stdout)
        if not isinstance(data, dict):
            raise ValueError("Unexpected compose config output")
        return data

    def published_ports(self) -> list[tuple[str, str, int, int]]:
        """(service, host_ip, published, target) from the effective configuration."""
        found = []
        for service, spec in self.config_json().get("services", {}).items():
            for entry in spec.get("ports", []) or []:
                published = entry.get("published")
                if published in (None, ""):
                    continue
                found.append((service, entry.get("host_ip", "") or "0.0.0.0", int(published), int(entry["target"])))
        return found

    def ps(self) -> list[dict[str, Any]]:
        result = self.run("ps", "-a", "--format", "json", check=False, timeout=60)
        return json_lines(result.stdout) if result.returncode == 0 else []

    def service_states(self) -> dict[str, dict[str, str]]:
        states: dict[str, dict[str, str]] = {}
        for row in self.ps():
            service = row.get("Service", "")
            if service in ALL_SERVICES:
                states[service] = {
                    "state": str(row.get("State", "")),
                    "health": str(row.get("Health", "")),
                    "status": str(row.get("Status", "")),
                }
        return states

    def defines(self, service: str) -> bool:
        return service not in OPTIONAL_SERVICES or compose_defines(self.instance.app_dir, service)

    def writers(self) -> tuple[str, ...]:
        """Application services of the checked-out release (older releases have no `ops`)."""
        return tuple(name for name in WRITERS if self.defines(name))

    def running(self, services: tuple[str, ...] | None = None) -> list[str]:
        states = self.service_states()
        return [
            name
            for name in (services if services is not None else self.writers())
            if states.get(name, {}).get("state") in ("running", "restarting")
        ]

    def with_companions(self, services: list[str]) -> list[str]:
        """The provider executor always accompanies the worker, including right after the
        update that introduces it (it was not among the previously running services)."""
        result = list(services)
        if "worker" in result and "ops" not in result and self.defines("ops"):
            result.insert(result.index("worker") + 1, "ops")
        return result

    def start(self, services: list[str] | tuple[str, ...], *, check: bool = True) -> None:
        """Start services, waiting for health; the bot has no health check and starts last."""
        core = [name for name in services if name != "bot"]
        if core:
            self.run("up", "-d", "--wait", "--wait-timeout", "300", *core, check=check, timeout=900)
        if "bot" in services:
            self.run("up", "-d", "bot", check=check, timeout=300)

    def psql(self, sql: str) -> list[list[str]]:
        """Read-only query in the instance database via the db container's local socket."""
        result = self.runner.run(
            [
                *self.base_args(),
                "exec",
                "-T",
                "-e",
                "PGOPTIONS=-c default_transaction_read_only=on -c statement_timeout=15000",
                "db",
                "psql",
                "-X",
                "-q",
                "-A",
                "-t",
                "-F",
                "\t",
                "-v",
                "ON_ERROR_STOP=1",
                "-U",
                "flexvpn",
                "-d",
                "flexvpn",
                "-c",
                sql,
            ],
            env=self.env(),
            timeout=60,
        )
        return [line.split("\t") for line in result.stdout.splitlines() if line.strip()]

    def db_scalar(self, sql: str) -> str | None:
        try:
            rows = self.psql(sql)
        except CommandError:
            return None
        return rows[0][0] if rows and rows[0] else None

    def alembic_revision(self) -> str | None:
        return self.db_scalar("SELECT version_num FROM alembic_version")
