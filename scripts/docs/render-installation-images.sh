#!/usr/bin/env bash
# Re-renders docs/assets/installation/terminal-*.svg from transcripts captured with
# scripts/installer/tests/e2e/drive.py in a disposable test environment.
# Usage: bash scripts/docs/render-installation-images.sh TRANSCRIPT_DIR
set -euo pipefail
src="${1:?transcript directory}"
out="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)/docs/assets/installation"
r() { python3 "$(dirname "${BASH_SOURCE[0]}")/render_terminal.py" "$src/$1" "$out/$2" "${@:3}"; }
r preflight-busy.txt terminal-preflight-busy-server.svg --title "scripts/preflight.sh on a busy test server (read-only)" --start "^--- Ports ---" --end "Nothing on this server was changed"
r prereq-2204.txt terminal-prerequisites.svg --title "Step 2: prerequisites on a clean Ubuntu 22.04 test server" --start "Step 2: Prerequisites" --end "Start Docker, then rerun"
# The wizard pictures come from tests/e2e/wizard_harness.py driven by drive.py (synthetic server
# facts, nothing applied); see the P4 evidence ledger for the exact answer script.
r wizard-docs.txt terminal-telegram-notice.svg --title "Step 3: Telegram preparation notice" --start "Before you continue" --end "Have you created the bot"
r wizard-docs.txt terminal-wizard-1.svg --title "Configuration wizard (1/2): Back with <, hidden token, HTTPS and domains" --start "^--- Instance ---" --end "These origins are fixed" --max-lines 80
r wizard-docs.txt terminal-wizard-2.svg --title "Configuration wizard (2/2)" --start "^--- Local ports ---" --end "\[Y/n\]: n" --max-lines 80
r wizard-docs.txt terminal-review.svg --title "Step 4: numbered review; nothing changes before Apply" --start "^Review: nothing has been changed yet" --end "Q to quit: 3" --max-lines 70
r install-docs.txt terminal-install-progress.svg --title "Step 5: installation phases and health" --start "Step 5: Installing" --end "Bot: |Guides:" --max-lines 70
r cap-status.txt terminal-manager-status.svg --title "sudo flexvpn status" --max-lines 70
r menu.txt terminal-manager-menu.svg --title "sudo flexvpn (interactive menu)" --start "^=+$" --end "Select an option: 1"
r cap-doctor.txt terminal-manager-doctor.svg --title "sudo flexvpn doctor (excerpt)" --start "^--- Ports ---" --end "Summary" --max-lines 75
r cap-backup-create.txt terminal-backup-create.svg --title "sudo flexvpn backup create"
r cap-backup-list.txt terminal-backup-list.svg --title "sudo flexvpn backup list"
r restore.txt terminal-restore.svg --title "sudo flexvpn restore <id> (typed confirmations)" --max-lines 70
r cap-update-check.txt terminal-update-check.svg --title "sudo flexvpn update --check (real GitHub repository)"
r update-dry.txt terminal-update-dry-run.svg --title "sudo flexvpn update --dry-run (local test repository with test releases)" --drop "^  Source:"
r update-fail.txt terminal-update-failed-migration.svg --title "Update to a test release whose migration fails" --start "Pre-update checks" --max-lines 70
r cap-purge-dry.txt terminal-uninstall-dry-run.svg --title "sudo flexvpn uninstall --purge --include-backups --dry-run" --max-lines 70
r cap-config.txt terminal-manager-config.svg --title "sudo flexvpn config show"
r cap-help.txt terminal-manager-help.svg --title "sudo flexvpn help"
r cap-payments.txt terminal-manager-payments.svg --title "sudo flexvpn payments"
r cap-logs.txt terminal-manager-logs.svg --title "sudo flexvpn logs api worker --tail 4"
