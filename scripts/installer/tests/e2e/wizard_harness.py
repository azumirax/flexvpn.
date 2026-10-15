"""Run the real interactive installer up to its review with synthetic server facts.

Used by test_wizard.py through drive.py (a pseudo-terminal, as over SSH): real prompts and
hidden input, while the server check, prerequisites and registry are replaced so nothing on the
machine is inspected or changed. Usage: wizard_harness.py REGISTRY_DIR
"""

import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from flexvpn_ops import install, manifest, preflight, prereqs, system  # noqa: E402
from flexvpn_ops import ports as port_tools  # noqa: E402
from flexvpn_ops.ui import UI  # noqa: E402

manifest.REGISTRY_DIR = Path(sys.argv[1])
system.is_root = lambda: True
install.source_revision = lambda runner: ("a" * 40, "v1.2.3", False, install.OFFICIAL_REPOSITORY)
report = preflight.Report()
report.facts.update(proxy_recommendation="caddy", web_port_owners={})
preflight.run = lambda runner, plan, network_checks=True: report
preflight.print_report = lambda ui, report: ui.ok("server check (synthetic)")
port_tools.tcp_listeners = lambda: []
system.which = lambda name: None if name == "caddy" else f"/usr/bin/{name}"
prereqs.recorded = lambda: {"packages": [], "files": []}
prereqs.plan = lambda runner, need_caddy=False: prereqs.PrereqPlan(
    actions=[prereqs.Action("Install Caddy from the Ubuntu archive", ("caddy",))] if need_caddy else []
)


def refuse(*args: object, **kwargs: object) -> None:
    raise AssertionError("nothing may be applied by this harness")


prereqs.execute = refuse
install.execute = refuse
args = types.SimpleNamespace(answers=None, resume=None, offline=True, accept_prerequisites=False, accept_plan=False)
sys.exit(install.run(args, UI(), None))
