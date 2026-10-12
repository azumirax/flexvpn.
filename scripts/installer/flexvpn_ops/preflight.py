"""Read-only host preflight: never installs, writes, stops or reloads anything."""

from __future__ import annotations

import json
import os
import platform
import socket
import ssl
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from flexvpn_ops import config, docker, manifest, ports, system
from flexvpn_ops.ui import UI

PASS, WARN, FAIL, INFO = "PASS", "WARN", "FAIL", "INFO"
CHECKED_PORTS = (22, 80, 443, 5432, 6379, 8000, 3001, 3002)
MIN_MEMORY_MB, RECOMMENDED_MEMORY_MB = 1800, 3800
# Before installing, images still have to be built; afterwards the instance needs headroom for
# backups, logs and the image build of an update (checked again by `flexvpn update`).
MIN_DISK_GB, RECOMMENDED_DISK_GB = 10, 20
INSTALLED_MIN_DISK_GB, INSTALLED_RECOMMENDED_DISK_GB = 2, 5
MIN_INODES = 200_000

# Process names, container name/image fragments and paths of software commonly found on VPN
# servers. Detection is informational: FlexVPN never stops, reconfigures or removes any of it.
KNOWN_SOFTWARE: dict[str, dict[str, tuple[str, ...]]] = {
    "Nginx": {"proc": ("nginx",), "image": ("nginx",)},
    "Apache": {"proc": ("apache2", "httpd"), "image": ("httpd",)},
    "Caddy": {"proc": ("caddy",), "image": ("caddy",)},
    "Traefik": {"proc": ("traefik",), "image": ("traefik",)},
    "HAProxy": {"proc": ("haproxy",), "image": ("haproxy",)},
    "PostgreSQL (host)": {"proc": ("postgres", "postmaster"), "image": ()},
    "Redis (host)": {"proc": ("redis-server",), "image": ()},
    "Xray / V2Ray": {"proc": ("xray", "v2ray", "sing-box", "hysteria"), "image": ("xray", "v2fly")},
    "3x-ui / x-ui": {"proc": ("x-ui", "3x-ui"), "image": ("3x-ui", "x-ui")},
    "PasarGuard / Marzban": {
        "proc": ("pasarguard", "marzban"),
        "image": ("pasarguard", "marzban"),
    },
    "Cloudflare Tunnel": {"proc": ("cloudflared",), "image": ("cloudflared",)},
    "OpenVPN": {"proc": ("openvpn",), "image": ()},
    "Tailscale": {"proc": ("tailscaled",), "image": ()},
}
KNOWN_PATHS = {
    "Virtualizor": ("/usr/local/virtualizor",),
    "PasarGuard / Marzban": ("/opt/pasarguard", "/var/lib/pasarguard", "/opt/marzban"),
    "3x-ui / x-ui": ("/usr/local/x-ui",),
}


@dataclass
class Check:
    id: str
    group: str
    status: str
    title: str
    detail: str = ""
    remedy: str = ""


@dataclass
class Plan:
    """What the operator intends; checks become specific when these are known."""

    instance: str = "main"
    base_dir: Path | None = None
    ports: dict[str, int] = field(default_factory=lambda: dict(config.DEFAULT_PORTS))
    domains: tuple[str, ...] = ()
    proxy_mode: str = ""
    https_port: int = 443
    resume: bool = False
    # Diagnostics of an existing installation (operational thresholds instead of install ones).
    installed: bool = False

    @property
    def project(self) -> str:
        return f"flexvpn-{self.instance}"

    @property
    def target_dir(self) -> Path:
        return self.base_dir or Path("/opt/flexvpn") / self.instance


@dataclass
class Report:
    checks: list[Check] = field(default_factory=list)
    facts: dict[str, Any] = field(default_factory=dict)

    def add(self, *args: Any, **kwargs: Any) -> Check:
        check = Check(*args, **kwargs)
        self.checks.append(check)
        return check

    @property
    def failures(self) -> list[Check]:
        return [check for check in self.checks if check.status == FAIL]

    @property
    def warnings(self) -> list[Check]:
        return [check for check in self.checks if check.status == WARN]

    def to_json(self) -> str:
        return json.dumps(
            {
                "summary": {
                    "fail": len(self.failures),
                    "warn": len(self.warnings),
                    "pass": sum(c.status == PASS for c in self.checks),
                },
                "checks": [asdict(check) for check in self.checks],
                "facts": self.facts,
            },
            indent=2,
            default=str,
        )


CONTAINER_CGROUP_MARKERS = ("docker", "containerd", "libpod", "/lxc/", "kubepods", "buildkit")


def _process_names() -> tuple[set[str], set[str]]:
    """(host process names, names of processes running inside containers).

    The cgroup path identifies container processes; a host systemd service with its own mount
    namespace (for example a sandboxed Caddy or Nginx unit) is still a host service.
    """
    host: set[str] = set()
    contained: set[str] = set()
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            name = (entry / "comm").read_text().strip()
            cgroup = (entry / "cgroup").read_text()
        except OSError:
            continue
        (contained if any(marker in cgroup for marker in CONTAINER_CGROUP_MARKERS) else host).add(name)
    return host, contained


def _tls_probe(host: str, port: int = 443, timeout: float = 6.0) -> tuple[bool, str]:
    """TCP + TLS handshake only; no HTTP request is sent."""
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    if proxy:
        return True, "skipped (HTTPS proxy configured; checked during installation)"
    try:
        context = ssl.create_default_context()
        with socket.create_connection((host, port), timeout=timeout) as raw:
            with context.wrap_socket(raw, server_hostname=host):
                return True, "reachable"
    except (OSError, ssl.SSLError) as error:
        return False, type(error).__name__


def _local_addresses() -> set[str]:
    addresses: set[str] = set()
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None):
            addresses.add(str(info[4][0]))
    except OSError:
        pass
    tool = system.which("ip")
    if tool:
        import subprocess

        try:
            out = subprocess.run([tool, "-j", "addr"], capture_output=True, text=True, timeout=5, check=False).stdout
            for interface in json.loads(out or "[]"):
                for address in interface.get("addr_info", []):
                    addresses.add(address.get("local", ""))
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
    return {address for address in addresses if address}


def free_port_suggestion(listeners: list[ports.Listener], start: int, taken: set[int], step: int = 10) -> int:
    candidate = start
    while candidate <= 65535:
        if (
            candidate not in taken
            and candidate not in config.WELL_KNOWN_PORTS
            and not ports.conflicts(listeners, candidate)
        ):
            return candidate
        candidate += step
    raise ValueError("No free port found")


def run(
    runner: system.Runner,
    plan: Plan,
    *,
    network_checks: bool = True,
) -> Report:
    report = Report()
    facts = report.facts
    root = system.is_root()

    # -- platform --------------------------------------------------------------------------
    info = system.os_info()
    arch = system.architecture()
    facts.update(os=info.pretty, os_id=info.id, os_version=info.version_id, arch=arch)
    if platform.system() != "Linux":
        report.add("os", "Platform", FAIL, "Operating system", platform.system(), "Use Linux.")
    elif info.supported:
        report.add("os", "Platform", PASS, "Operating system", info.pretty)
    elif info.id in ("ubuntu", "debian"):
        report.add(
            "os",
            "Platform",
            WARN,
            "Operating system",
            f"{info.pretty} (not verified)",
            "Verified: Ubuntu 22.04 and 24.04. Elsewhere the installer will not install "
            "prerequisites automatically; install Docker Engine and Compose yourself first.",
        )
    else:
        report.add(
            "os",
            "Platform",
            FAIL,
            "Operating system",
            f"{info.pretty} (unsupported)",
            "Use Ubuntu 22.04 or 24.04 LTS.",
        )
    if arch == "amd64":
        report.add("arch", "Platform", PASS, "CPU architecture", arch)
    elif arch in system.UNVERIFIED_ARCHES:
        report.add(
            "arch",
            "Platform",
            WARN,
            "CPU architecture",
            f"{arch} (not verified by release tests)",
            "All base images are multi-architecture, but this release was only tested on amd64.",
        )
    else:
        report.add("arch", "Platform", FAIL, "CPU architecture", arch, "Use amd64 or arm64.")
    virt = system.virtualization()
    facts["virtualization"] = virt
    if virt in ("lxc", "lxc-libvirt", "openvz", "docker", "docker-container", "podman", "wsl"):
        report.add(
            "virt",
            "Platform",
            WARN,
            "Virtualization",
            virt,
            "Docker inside containers needs nesting/privileges from the host provider.",
        )
    else:
        report.add("virt", "Platform", INFO, "Virtualization", virt)
    report.add("kernel", "Platform", INFO, "Kernel", platform.release())
    if root:
        report.add("root", "Platform", PASS, "Privileges", "running as root")
    else:
        report.add(
            "root",
            "Platform",
            WARN,
            "Privileges",
            "not root: some details are hidden",
            "Run with sudo for complete results; installation always requires sudo.",
        )

    # -- resources -------------------------------------------------------------------------
    memory = system.memory_mb()
    cpus = os.cpu_count() or 1
    facts.update(memory_mb=memory, cpus=cpus)
    if memory < MIN_MEMORY_MB:
        report.add(
            "memory",
            "Resources",
            FAIL,
            "Memory",
            f"{memory} MB",
            "At least 2 GB RAM is required (4 GB recommended); image builds need memory.",
        )
    elif memory < RECOMMENDED_MEMORY_MB:
        report.add("memory", "Resources", WARN, "Memory", f"{memory} MB", "4 GB is recommended.")
    else:
        report.add("memory", "Resources", PASS, "Memory", f"{memory} MB")
    report.add(
        "cpu",
        "Resources",
        PASS if cpus >= 2 else WARN,
        "CPU cores",
        str(cpus),
        "" if cpus >= 2 else "2 or more cores are recommended.",
    )
    for label, path in (("Docker data", Path("/var/lib/docker")), ("Install directory", plan.target_dir)):
        free, inodes = system.disk_free(path)
        gigabytes = free / 1024**3
        status = PASS
        remedy = ""
        if plan.installed:
            minimum, recommended = INSTALLED_MIN_DISK_GB, INSTALLED_RECOMMENDED_DISK_GB
            purpose = "for backups, logs and updates (an update needs about 4 GB)"
        else:
            minimum, recommended = MIN_DISK_GB, RECOMMENDED_DISK_GB
            purpose = "to build the images and run FlexVPN"
        if gigabytes < minimum:
            status, remedy = FAIL, f"Free at least {minimum} GB {purpose}; {recommended} GB recommended."
        elif gigabytes < recommended:
            status, remedy = WARN, f"{recommended} GB free space is recommended {purpose}."
        report.add(f"disk:{label}", "Resources", status, f"Disk space ({label})", f"{gigabytes:.1f} GB free", remedy)
        if inodes < MIN_INODES:
            report.add(
                f"inodes:{label}",
                "Resources",
                FAIL,
                f"Free inodes ({label})",
                str(inodes),
                "Free inodes on this filesystem.",
            )

    # -- packages and tools ---------------------------------------------------------------
    busy = system.package_manager_busy()
    if busy:
        report.add(
            "apt-busy",
            "Packages",
            WARN,
            "Package manager",
            f"busy: {', '.join(busy)}",
            "Wait for the running package operation (often unattended-upgrades) to finish.",
        )
    elif system.which("apt-get"):
        report.add("apt", "Packages", PASS, "Package manager", "apt available and idle")
    else:
        report.add(
            "apt",
            "Packages",
            WARN,
            "Package manager",
            "apt not found",
            "Automatic prerequisite installation needs apt.",
        )
    if system.dpkg_interrupted():
        report.add(
            "dpkg",
            "Packages",
            FAIL,
            "dpkg state",
            "an earlier package installation was interrupted",
            "Inspect with `sudo dpkg --audit` and repair it before installing anything.",
        )
    for tool in ("git", "curl"):
        found = system.which(tool)
        report.add(
            f"tool:{tool}",
            "Packages",
            PASS if found else WARN,
            tool,
            "installed" if found else "missing",
            "" if found else "The installer can install it (with your approval).",
        )
    ca_bundle = Path("/etc/ssl/certs/ca-certificates.crt")
    report.add(
        "ca",
        "Packages",
        PASS if ca_bundle.exists() else WARN,
        "CA certificates",
        "present" if ca_bundle.exists() else "missing",
        "" if ca_bundle.exists() else "The installer can install ca-certificates.",
    )
    timedatectl = system.which("timedatectl")
    if timedatectl:
        synced = runner.run([timedatectl, "show", "-p", "NTPSynchronized", "--value"], check=False, timeout=10)
        if synced.stdout.strip() == "yes":
            report.add("time", "Packages", PASS, "Clock synchronization", "synchronized")
        else:
            report.add(
                "time",
                "Packages",
                WARN,
                "Clock synchronization",
                synced.stdout.strip() or "unknown",
                "TLS certificates and Telegram signatures need an accurate clock; enable NTP.",
            )

    # -- docker ----------------------------------------------------------------------------
    state = docker.inspect_docker(runner)
    facts["docker"] = asdict(state)
    if not state.cli:
        report.add(
            "docker",
            "Docker",
            WARN,
            "Docker Engine",
            "not installed",
            "The installer can install Docker Engine and Compose from Docker's official "
            "repository (supported Ubuntu only, with your approval).",
        )
    elif not state.daemon:
        report.add(
            "docker",
            "Docker",
            FAIL if root else WARN,
            "Docker daemon",
            state.error,
            "Start it with `sudo systemctl start docker`" if root else "Run with sudo to inspect Docker.",
        )
    else:
        engine = system.version_tuple(state.engine_version)
        if engine < docker.MIN_ENGINE:
            report.add(
                "docker", "Docker", FAIL, "Docker Engine", state.engine_version, "Upgrade Docker Engine to 24 or newer."
            )
        elif engine < docker.RECOMMENDED_ENGINE:
            report.add(
                "docker",
                "Docker",
                WARN,
                "Docker Engine",
                state.engine_version,
                "Docker Engine 24 or newer is recommended.",
            )
        else:
            report.add("docker", "Docker", PASS, "Docker Engine", state.engine_version)
    if state.cli:
        if state.compose_ok:
            report.add("compose", "Docker", PASS, "Docker Compose", state.compose_version)
        else:
            report.add(
                "compose",
                "Docker",
                FAIL if state.compose_version else WARN,
                "Docker Compose",
                state.compose_version or "plugin missing",
                "Compose v2.24.4 or newer (the docker-compose-plugin package) is required.",
            )
    if state.daemon:
        context = runner.run(["docker", "context", "show"], check=False).stdout.strip()
        host = os.environ.get("DOCKER_HOST", "")
        if (context and context != "default") or host:
            report.add(
                "context",
                "Docker",
                FAIL,
                "Docker context",
                host or context,
                "The installer manages only the local Docker daemon. Switch to the default "
                "context (`docker context use default`) and unset DOCKER_HOST.",
            )
        else:
            report.add("context", "Docker", PASS, "Docker context", "local daemon")
        _docker_inventory(runner, plan, report)

    # -- ports -----------------------------------------------------------------------------
    listeners = ports.tcp_listeners()
    facts["listeners"] = [{"address": lsn.address, "port": lsn.port, "process": lsn.process_label} for lsn in listeners]
    container_ports = facts.get("container_ports", {})
    for number in CHECKED_PORTS:
        found = [lsn for lsn in listeners if lsn.port == number]
        users = "; ".join(sorted({f"{lsn.process_label} on {lsn.scope}" for lsn in found}))
        owner = container_ports.get(number)
        if owner:
            users = f"{users} (published by container {owner})" if users else f"container {owner}"
        if number in (80, 443):
            continue  # reported with the reverse proxy decision below
        if found:
            report.add(
                f"port:{number}",
                "Ports",
                INFO,
                f"Host port {number}",
                f"in use by {users}",
                "No conflict: FlexVPN uses this port only inside its private Docker network "
                "and never publishes it on the host."
                if number in (5432, 6379, 8000, 3001, 3002)
                else "",
            )
        else:
            report.add(f"port:{number}", "Ports", INFO, f"Host port {number}", "free")
    taken: set[int] = set()
    suggestions: dict[str, int] = {}
    for service, number in plan.ports.items():
        clash = ports.conflicts(listeners, number)
        if clash:
            suggestion = free_port_suggestion(listeners, number, taken | set(plan.ports.values()))
            suggestions[service] = suggestion
            report.add(
                f"bind:{service}",
                "Ports",
                FAIL if plan.resume is False else WARN,
                f"Loopback port for {service} (127.0.0.1:{number})",
                "in use by " + ", ".join(lsn.process_label for lsn in clash),
                f"Choose another port, for example {suggestion}.",
            )
        else:
            report.add(f"bind:{service}", "Ports", PASS, f"Loopback port for {service}", f"127.0.0.1:{number} free")
        taken.add(number)
    facts["port_suggestions"] = suggestions

    # -- reverse proxy and coexisting software --------------------------------------------
    processes, contained = _process_names()
    _web_ports(listeners, processes, plan, report)
    _coexistence(processes, contained, facts.get("container_images", {}), report)
    _firewall(runner, report)

    # -- target paths and instances --------------------------------------------------------
    _paths_and_instances(plan, report)

    # -- network ---------------------------------------------------------------------------
    if network_checks:
        for host in ("github.com", "download.docker.com", "registry-1.docker.io", "api.telegram.org"):
            ok, detail = _tls_probe(host)
            report.add(
                f"net:{host}",
                "Network",
                PASS if ok else WARN,
                f"HTTPS to {host}",
                detail,
                "" if ok else "Needed during installation/updates; check DNS, routing or egress filtering.",
            )
    if plan.domains:
        local = _local_addresses()
        facts["local_addresses"] = sorted(local)
        for name in plan.domains:
            try:
                resolved = sorted({str(i[4][0]) for i in socket.getaddrinfo(name, 443, proto=socket.IPPROTO_TCP)})
            except OSError:
                resolved = []
            if not resolved:
                report.add(
                    f"dns:{name}",
                    "DNS",
                    WARN,
                    f"DNS for {name}",
                    "no A/AAAA record found",
                    "Create an A (and optionally AAAA) record pointing to this server's public IP.",
                )
            elif set(resolved) & local:
                report.add(f"dns:{name}", "DNS", PASS, f"DNS for {name}", ", ".join(resolved))
            else:
                report.add(
                    f"dns:{name}",
                    "DNS",
                    WARN,
                    f"DNS for {name}",
                    ", ".join(resolved) + " (not a local address)",
                    "Fine behind NAT or a CDN; otherwise point the record at this server.",
                )
    return report


def _docker_inventory(runner: system.Runner, plan: Plan, report: Report) -> None:
    facts = report.facts
    containers = docker.list_containers(runner)
    volumes = docker.list_volumes(runner)
    networks = docker.list_networks(runner)
    projects = docker.list_projects(runner)
    facts["compose_projects"] = [p.get("Name", "") for p in projects]
    images: dict[str, str] = {}
    published: dict[int, str] = {}
    for container in containers:
        name = str(container.get("Names", ""))
        images[name] = str(container.get("Image", ""))
        for part in str(container.get("Ports", "")).split(","):
            part = part.strip()
            if "->" in part:
                host_side = part.split("->")[0]
                port_text = host_side.rsplit(":", 1)[-1]
                if port_text.isdigit():
                    published[int(port_text)] = name
    facts["container_images"] = images
    facts["container_ports"] = published
    report.add(
        "docker-inventory",
        "Docker",
        INFO,
        "Existing Docker resources",
        f"{len(containers)} containers, {len(projects)} Compose projects, {len(volumes)} volumes, "
        f"{len(networks)} networks (none will be modified)",
    )
    project_names = {p.get("Name", "") for p in projects}
    container_projects = set()
    for container in containers:
        labels = str(container.get("Labels", ""))
        for item in labels.split(","):
            if item.startswith("com.docker.compose.project="):
                container_projects.add(item.split("=", 1)[1])
    project_names |= container_projects
    if plan.project in project_names and not plan.resume:
        report.add(
            "project",
            "Docker",
            FAIL,
            f"Compose project '{plan.project}'",
            "already exists",
            "Choose another instance name; the installer never reuses another project.",
        )
    elif plan.project in project_names:
        report.add("project", "Docker", INFO, f"Compose project '{plan.project}'", "exists (resume/repair)")
    else:
        report.add("project", "Docker", PASS, f"Compose project '{plan.project}'", "name is free")
    own_volumes = [v.get("Name", "") for v in volumes if str(v.get("Name", "")).startswith(plan.project + "_")]
    if own_volumes and not plan.resume:
        report.add(
            "volumes",
            "Docker",
            FAIL,
            "Instance data volumes",
            ", ".join(own_volumes) + " already exist",
            "These belong to an earlier installation; restore or purge it with its own manager, "
            "or choose another instance name. They are never reused or deleted automatically.",
        )
    if "flexvpn" in project_names:
        report.add(
            "dev-project",
            "Docker",
            INFO,
            "Development stack 'flexvpn'",
            "a local development Compose project exists; it is separate and untouched",
        )


def _web_ports(listeners: list[ports.Listener], processes: set[str], plan: Plan, report: Report) -> None:
    facts = report.facts
    owners: dict[int, list[str]] = {}
    for number in (80, 443):
        found = [lsn for lsn in listeners if lsn.port == number]
        names = sorted({name for lsn in found for name in lsn.processes})
        container = facts.get("container_ports", {}).get(number)
        if container:
            names.append(f"container:{container}")
        owners[number] = names
        if not found and not container:
            report.add(f"port:{number}", "Reverse proxy", INFO, f"Host port {number}", "free")
        else:
            label = ", ".join(names) or "unknown process (run as root)"
            report.add(f"port:{number}", "Reverse proxy", INFO, f"Host port {number}", f"in use by {label}")
    if ports.udp_bound(443):
        report.add(
            "udp:443", "Reverse proxy", INFO, "UDP port 443", "in use (HTTP/3 of a new proxy would not be available)"
        )
    facts["web_port_owners"] = owners
    owner = set(owners[80]) | set(owners[443])
    if not owners[80] and not owners[443]:
        recommendation = "caddy"
        detail = "80/443 are free: the installer can install Caddy for automatic HTTPS."
    elif owner <= {"caddy"} and system.which("caddy") and Path("/etc/caddy/Caddyfile").exists():
        recommendation = "caddy"
        detail = "Host Caddy serves 80/443: FlexVPN can add its own scoped site file."
    elif owner <= {"nginx"} and system.which("nginx"):
        recommendation = "nginx"
        detail = (
            "Host Nginx serves 80/443: FlexVPN can add its own server blocks "
            "(requires existing TLS certificates for both names)."
        )
    elif owners[443] and (not owners[80] or (set(owners[80]) <= {"caddy"} and system.which("caddy"))):
        recommendation = "caddy-alt-port"
        detail = (
            "443 is used by "
            + ", ".join(owners[443])
            + ("; port 80 is free" if not owners[80] else "; your Caddy serves port 80")
            + ", so Caddy can serve FlexVPN on another HTTPS port "
            "(for example 8443) without touching it."
        )
    else:
        recommendation = "manual"
        detail = (
            "80/443 are used by "
            + ", ".join(sorted(owner))
            + ". FlexVPN will not displace it; add the generated routes to that proxy yourself."
        )
    facts["proxy_recommendation"] = recommendation
    report.add("proxy", "Reverse proxy", INFO, "Recommended HTTPS integration", detail)


def _coexistence(processes: set[str], contained: set[str], images: dict[str, str], report: Report) -> None:
    found: dict[str, list[str]] = {}
    for software, signs in KNOWN_SOFTWARE.items():
        for name in signs["proc"]:
            if name in processes:
                found.setdefault(software, []).append(f"process {name}")
            elif name in contained:
                found.setdefault(software.replace(" (host)", ""), []).append(f"process {name} in a container")
        for container, image in images.items():
            if any(fragment in image.lower() or fragment in container.lower() for fragment in signs["image"]):
                found.setdefault(software, []).append(f"container {container}")
    for software, paths in KNOWN_PATHS.items():
        for path in paths:
            if Path(path).exists():
                found.setdefault(software, []).append(path)
    if Path("/sys/class/net").is_dir():
        wireguard = [p.name for p in Path("/sys/class/net").iterdir() if p.name.startswith("wg")]
        if wireguard:
            found["WireGuard"] = wireguard
    report.facts["coexisting"] = found
    for software, evidence in sorted(found.items()):
        report.add(
            f"coexist:{software}",
            "Existing software",
            INFO,
            software,
            "detected (" + ", ".join(sorted(set(evidence))[:4]) + "); left untouched",
        )
    if not found:
        report.add(
            "coexist", "Existing software", INFO, "Other services", "none of the known VPN/proxy panels detected"
        )


def _firewall(runner: system.Runner, report: Report) -> None:
    ufw = system.which("ufw")
    if ufw and system.is_root():
        status = runner.run([ufw, "status"], check=False, timeout=10).stdout
        first = status.splitlines()[0] if status else "unknown"
        report.add(
            "firewall",
            "Network",
            INFO,
            "UFW firewall",
            first,
            "If active, allow 80/tcp and 443/tcp (or your HTTPS port) yourself; "
            "the installer never changes firewall rules.",
        )


def _paths_and_instances(plan: Plan, report: Report) -> None:
    instances = manifest.registered()
    report.facts["instances"] = sorted(instances)
    if instances:
        report.add("instances", "Instances", INFO, "Installed FlexVPN instances", ", ".join(sorted(instances)))
    if plan.instance in instances and not plan.resume:
        report.add(
            "instance-name",
            "Instances",
            FAIL,
            f"Instance name '{plan.instance}'",
            "already installed",
            "Use `sudo flexvpn` to manage it, `--resume` to continue it, or choose another name.",
        )
    target = plan.target_dir
    if not system.safe_existing_components(target):
        report.add(
            "target",
            "Paths",
            FAIL,
            "Install directory",
            f"{target} contains a symlink",
            "Choose a real directory path.",
        )
    elif target.exists() and not target.is_dir():
        report.add("target", "Paths", FAIL, "Install directory", f"{target} is not a directory", "Choose another path.")
    elif target.is_dir() and any(target.iterdir()):
        if (target / "state" / "manifest.json").exists():
            report.add(
                "target",
                "Paths",
                INFO if plan.resume else FAIL,
                "Install directory",
                f"{target} holds a FlexVPN instance",
                "" if plan.resume else "Resume it with --resume or choose another directory.",
            )
        else:
            report.add(
                "target",
                "Paths",
                FAIL,
                "Install directory",
                f"{target} is not empty",
                "Choose an empty or new directory.",
            )
    else:
        report.add(
            "target",
            "Paths",
            PASS,
            "Install directory",
            f"{target} (will be created)" if not target.exists() else str(target),
        )


def print_report(ui: UI, report: Report) -> None:
    groups: dict[str, list[Check]] = {}
    for check in report.checks:
        groups.setdefault(check.group, []).append(check)
    for group, checks in groups.items():
        ui.section(group)
        for check in checks:
            ui.status_line(check.status, check.title, check.detail)
            if check.remedy and check.status in (WARN, FAIL):
                ui.write(f"          -> {check.remedy}")
            elif check.remedy and check.status == INFO and check.id.startswith(("port:", "firewall")):
                ui.write(f"          -> {check.remedy}")
    ui.section("Summary")
    fails, warns = len(report.failures), len(report.warnings)
    passes = sum(check.status == PASS for check in report.checks)
    ui.write(f"  {passes} passed, {warns} warnings, {fails} failures. Nothing on this server was changed.")
