"""Host inspection and command execution. Commands are argument lists, never shell strings."""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from flexvpn_ops.ui import UI

# Ubuntu releases whose prerequisite installation was exercised in disposable containers.
SUPPORTED_UBUNTU = ("22.04", "24.04")
SUPPORTED_ARCHES = ("amd64", "arm64")
# Not exercised by the release tests; allowed only with an explicit warning.
UNVERIFIED_ARCHES = ("arm64",)


class CommandError(RuntimeError):
    def __init__(self, args: list[str], code: int, output: str) -> None:
        super().__init__(f"Command failed ({code}): {' '.join(args[:3])}")
        self.args_list = args
        self.code = code
        self.output = output


@dataclass(frozen=True)
class OsInfo:
    id: str
    version_id: str
    pretty: str
    codename: str
    id_like: str

    @property
    def is_ubuntu(self) -> bool:
        return self.id == "ubuntu"

    @property
    def supported(self) -> bool:
        return self.is_ubuntu and self.version_id in SUPPORTED_UBUNTU


class Runner:
    """Runs commands with logging. Arguments are logged after secret redaction; input never."""

    def __init__(self, ui: UI) -> None:
        self.ui = ui

    def run(
        self,
        args: list[str],
        *,
        input_text: str | None = None,
        check: bool = True,
        timeout: float | None = 600,
        env: dict[str, str | None] | None = None,
        cwd: Path | None = None,
        stdout_path: Path | None = None,
        stdin_path: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        self.ui.log("$ " + " ".join(args))
        full_env = None
        if env is not None:
            # A None value removes the variable from the child environment.
            merged: dict[str, str | None] = {**os.environ, **env}
            full_env = {key: value for key, value in merged.items() if value is not None}
        try:
            if stdout_path is not None or stdin_path is not None:
                stdin_handle = open(stdin_path, "rb") if stdin_path else subprocess.DEVNULL  # noqa: SIM115
                stdout_handle = (
                    open(stdout_path, "xb", opener=_private_opener)  # noqa: SIM115
                    if stdout_path
                    else subprocess.PIPE
                )
                try:
                    raw = subprocess.run(
                        args,
                        stdin=stdin_handle,
                        stdout=stdout_handle,
                        stderr=subprocess.PIPE,
                        timeout=timeout,
                        env=full_env,
                        cwd=cwd,
                        check=False,
                    )
                finally:
                    if stdin_path:
                        stdin_handle.close()  # type: ignore[union-attr]
                    if stdout_path:
                        stdout_handle.close()  # type: ignore[union-attr]
                stdout = raw.stdout.decode("utf-8", "replace") if raw.stdout else ""
                result = subprocess.CompletedProcess(
                    args, raw.returncode, stdout, raw.stderr.decode("utf-8", "replace")
                )
            else:
                result = subprocess.run(
                    args,
                    input=input_text,
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    env=full_env,
                    cwd=cwd,
                    check=False,
                    stdin=None if input_text is not None else subprocess.DEVNULL,
                )
        except FileNotFoundError:
            self.ui.log(f"  command not found: {args[0]}")
            if check:
                raise CommandError(args, 127, f"{args[0]}: command not found") from None
            return subprocess.CompletedProcess(args, 127, "", f"{args[0]}: command not found")
        except subprocess.TimeoutExpired:
            self.ui.log(f"  timed out after {timeout}s")
            if check:
                raise CommandError(args, 124, "timed out") from None
            return subprocess.CompletedProcess(args, 124, "", "timed out")
        self.ui.log(f"  exit {result.returncode}")
        if result.returncode != 0:
            tail = (result.stderr or result.stdout or "").strip().splitlines()[-15:]
            for line in tail:
                self.ui.log(f"  | {line}")
        if check and result.returncode != 0:
            output = self.ui.redact((result.stderr or "") + (result.stdout or ""))
            raise CommandError(args, result.returncode, output)
        return result

    def interactive(self, args: list[str], *, env: dict[str, str | None] | None = None) -> int:
        """Run attached to the terminal (log following). Output is not captured."""
        self.ui.log("$ " + " ".join(args) + "  (interactive)")
        full_env = None
        if env:
            merged: dict[str, str | None] = {**os.environ, **env}
            full_env = {key: value for key, value in merged.items() if value is not None}
        try:
            return subprocess.call(args, env=full_env)
        except KeyboardInterrupt:
            return 130


def _private_opener(path: str, flags: int) -> int:
    return os.open(path, flags | os.O_NOFOLLOW, 0o600)


def which(name: str) -> str | None:
    return shutil.which(name)


def is_root() -> bool:
    return os.geteuid() == 0


def os_info(root: Path = Path("/")) -> OsInfo:
    values: dict[str, str] = {}
    try:
        text = (root / "etc/os-release").read_text(encoding="utf-8")
    except OSError:
        text = ""
    for line in text.splitlines():
        if "=" in line and not line.startswith("#"):
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip().strip('"')
    return OsInfo(
        id=values.get("ID", "unknown").lower(),
        version_id=values.get("VERSION_ID", ""),
        pretty=values.get("PRETTY_NAME", "unknown Linux"),
        codename=values.get("VERSION_CODENAME", values.get("UBUNTU_CODENAME", "")),
        id_like=values.get("ID_LIKE", ""),
    )


def architecture() -> str:
    machine = platform.machine().lower()
    return {"x86_64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(machine, machine)


def systemd_running() -> bool:
    return Path("/run/systemd/system").is_dir()


def virtualization() -> str:
    """Best effort, read-only: container/VM type, or 'none'/'unknown'."""
    if Path("/.dockerenv").exists():
        return "docker-container"
    try:
        environ = Path("/proc/1/environ").read_bytes()
        if b"container=lxc" in environ:
            return "lxc"
    except OSError:
        pass
    tool = which("systemd-detect-virt")
    if tool:
        try:
            out = subprocess.run([tool], capture_output=True, text=True, timeout=5, check=False).stdout.strip()
            return out or "unknown"
        except (OSError, subprocess.TimeoutExpired):
            return "unknown"
    return "unknown"


PACKAGE_PROCESSES = ("apt", "apt-get", "dpkg", "unattended-upgr", "aptitude", "packagekitd")


def package_manager_busy() -> list[str]:
    """Names of running package-manager processes (read from /proc, no locks taken)."""
    busy = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            name = (entry / "comm").read_text().strip()
        except OSError:
            continue
        if name in PACKAGE_PROCESSES and name != "packagekitd":
            busy.append(name)
    return sorted(set(busy))


def dpkg_interrupted() -> bool:
    """dpkg leaves files in its updates directory when an installation was interrupted."""
    updates = Path("/var/lib/dpkg/updates")
    try:
        return any(updates.iterdir())
    except OSError:
        return False


def package_installed(name: str) -> bool:
    if not which("dpkg-query"):
        return False
    try:
        result = subprocess.run(
            ["dpkg-query", "-W", "-f=${Status}", name],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and result.stdout.strip().endswith("installed")


def memory_mb() -> int:
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) // 1024
    except (OSError, ValueError):
        pass
    return 0


def disk_free(path: Path) -> tuple[int, int]:
    """(free bytes, free inodes) of the nearest existing ancestor of path."""
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    stats = os.statvfs(probe)
    return stats.f_bavail * stats.f_frsize, stats.f_favail


def version_tuple(text: str) -> tuple[int, ...]:
    match = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text)
    if not match:
        return ()
    return tuple(int(part) for part in match.groups(default="0"))


def safe_existing_components(path: Path) -> bool:
    """True when no existing component of an absolute path is a symlink."""
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current = current / part
        if current.is_symlink():
            return False
        if not current.exists():
            return True
    return True
