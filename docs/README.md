# Documentation index

[Project home](../README.md) · [صفحهٔ فارسی](../README.fa.md)

## Operators

| Topic | English | فارسی |
| --- | --- | --- |
| Illustrated installation guide | [installation/README.md](installation/README.md) | [installation/README.fa.md](installation/README.fa.md) |
| First real installation on Ubuntu 24.04 (checklist) | | [installation/FIRST_INSTALL_UBUNTU_24.04.fa.md](installation/FIRST_INSTALL_UBUNTU_24.04.fa.md) |
| Secret scanning and exceptions | [SECRET_SCANNING.md](SECRET_SCANNING.md) | |
| Troubleshooting | [TROUBLESHOOTING.md](TROUBLESHOOTING.md) | [TROUBLESHOOTING.fa.md](TROUBLESHOOTING.fa.md) |
| Frequently asked questions | [FAQ.md](FAQ.md) | [FAQ.fa.md](FAQ.fa.md) |
| Configuration reference (files, keys, commands) | [CONFIGURATION.md](CONFIGURATION.md) | |
| Manual installation without the installer | [DEPLOYMENT_MANUAL.md](DEPLOYMENT_MANUAL.md) | |
| Flex OS settings register | [ADMIN_SETTINGS_REGISTER.md](ADMIN_SETTINGS_REGISTER.md) | |
| Android SMS gateway | [PHASE3C_SMS_GATEWAY.md](PHASE3C_SMS_GATEWAY.md) | |
| PasarGuard provider contract | [PASARGUARD_CONTRACT.md](PASARGUARD_CONTRACT.md) | |
| Getting help · Security | [SUPPORT.md](../SUPPORT.md) · [SECURITY.md](../SECURITY.md) | [SUPPORT.md](../SUPPORT.md#فارسی) |

## Contributors

| Topic | Document |
| --- | --- |
| Contributor rules | [AGENTS.md](../AGENTS.md), [CONTRIBUTING.md](../CONTRIBUTING.md) |
| Product specification (authoritative) | [FLEXVPN_SPEC.md](../FLEXVPN_SPEC.md) |
| Requirements register (Q01–Q64, F01–F25) | [REQUIREMENTS_TRACEABILITY.md](REQUIREMENTS_TRACEABILITY.md) |
| Implementation status | [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md) |
| Architecture | [ARCHITECTURE.md](ARCHITECTURE.md) |
| Development guide | [DEVELOPMENT.md](DEVELOPMENT.md) |
| Flex OS plan | [FLEX_OS_MASTER_PLAN.md](FLEX_OS_MASTER_PLAN.md) |
| Native Telegram presentation (screens, emoji, colours, Rich) | [TELEGRAM_PRESENTATION.md](TELEGRAM_PRESENTATION.md) |
| Changelog | [CHANGELOG.md](../CHANGELOG.md) |

## Archive

Finished phase records, checkpoints, audits, plans and runbooks are kept unchanged in
[archive/](archive/) (for example the [Phase 6 checkpoint](archive/PHASE6_CHECKPOINT.md) and the
[Issue #78 design](archive/ISSUE78_DELETE_REPLACE_DESIGN.md)). They are history: where they
differ from the specification or the code, the specification and the code are current. The
[5-B3 checkpoint](PHASE5B3_CHECKPOINT.md) stays here because backups and business reports still
cite it.

## Images

Rendered bot dashboard samples (synthetic values) live in [assets/telegram/](assets/telegram);
the service-card samples there are historical (the per-service image was removed in P5 Part 2).
Installation diagrams and rendered terminal transcripts live in
[assets/installation/](assets/installation). Terminal images are rendered from real captured
sessions with `scripts/docs/render-installation-images.sh`; the Flex OS screenshots show a real
build with synthetic data.
