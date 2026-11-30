# Troubleshooting

**English** · [فارسی](TROUBLESHOOTING.fa.md)

Start with the two read-only commands below; they explain most problems. Every remedy here is
safe: none of them stops other services, deletes data or weakens a protection. Messages quoted
in `monospace` are what the installer and manager actually print.

```sh
sudo flexvpn doctor            # or before installing: sudo bash scripts/preflight.sh
sudo flexvpn status
sudo flexvpn logs --errors --tail 2000
```

The manager's own log is `/opt/flexvpn/<instance>/state/flexvpn-ops.log` (secrets redacted).

## Installation

### Unsupported operating system or CPU
- **Symptom:** `Operating system ... (unsupported)` or `(not verified)`; `CPU architecture ... FAIL`.
- **Cause:** only Ubuntu 22.04/24.04 on amd64 were verified. Other Ubuntu/Debian releases get a
  warning and no automatic prerequisite installation; other systems are refused.
- **Remedy:** use Ubuntu 22.04 or 24.04 LTS. On an unverified system, install Docker Engine and
  the Compose plugin (2.24.4+) yourself first; the installer then continues with a warning.
- **Verify:** `sudo bash scripts/preflight.sh` shows no FAIL in *Platform*.

### A prerequisite is missing or cannot be installed
- **Symptom:** `Another package operation is running (unattended-upgr)` or
  `dpkg reports an interrupted installation`.
- **Check:** `ps aux | grep -E 'apt|dpkg'`, `sudo dpkg --audit`.
- **Remedy:** wait for the automatic update to finish; repair an interrupted dpkg as `dpkg --audit`
  advises. Never delete apt lock files.
- **Symptom:** `Docker signing key fingerprint mismatch` → stop: the download was not the
  official key. Check DNS/proxy interception; do not trust the key.
- **Symptom:** `Python 3 is required` → `sudo apt-get install -y python3`. `Git is required` →
  `sudo apt-get install -y git`.

### Docker daemon not available
- **Symptom:** `Docker daemon: ... connect: no such file or directory`, or
  `Docker is still not ready` right after installing it.
- **Check:** `sudo systemctl status docker`, `sudo docker info`.
- **Remedy:** `sudo systemctl enable --now docker`, then rerun the installer (or `--resume <instance>`).
  In containers/LXC without systemd, Docker needs nesting support from your provider.
- **Symptom:** `Docker context ... FAIL` → the CLI points to another machine:
  `docker context use default` and `unset DOCKER_HOST`.

### Docker Compose too old or missing
- **Symptom:** `Docker Compose ... Compose v2.24.4 or newer ... is required`.
- **Remedy:** the installer offers `docker-compose-plugin` (Docker's repository) or
  `docker-compose-v2` (Ubuntu archive) depending on how Docker was installed. Docker from Snap is
  not modified: install Docker Engine from Docker's apt repository instead.
- **Verify:** `docker compose version`.

### Port already in use
- **Symptom:** `Loopback port for api (127.0.0.1:18000): in use by ...`.
- **Remedy:** accept the free port the wizard proposes, or choose another. After installation:
  `sudo flexvpn config set-ports --api 18100 --admin 13101 --payment 13102`.
- Host ports **5432, 6379, 8000, 3001, 3002** being used is *not* a conflict: FlexVPN uses them
  only inside its Docker network (`No conflict: FlexVPN uses this port only inside...`).

### Ports 80/443 owned by Nginx, Caddy, Traefik, Xray or a panel
- **Check:** the preflight's *Reverse proxy* section names the owner and a recommendation.
- **Remedy:** host Caddy or Nginx → choose that mode (a scoped file is added and validated).
  443 used by Xray/REALITY and 80 free or served by your Caddy → Caddy on 8443. Traefik, HAProxy,
  tunnels, Docker-based proxies → *manual*; add the three routes from
  `/opt/flexvpn/<instance>/proxy/`. Never stop the other program to free a port.
- **Symptom:** the Admin or payment site does not open although the installer reported Caddy
  as configured, and an older guide suggested `sudo chmod 755 /etc/caddy/flexvpn.d`. Cause:
  `/etc/caddy/flexvpn.d` was not readable by the `caddy` account (restrictive umask or a later
  hardening step), so Caddy silently loaded no FlexVPN sites. Since P4 the installer, `sudo
  flexvpn repair` and `sudo flexvpn update` repair only that FlexVPN directory (0755) and the
  FlexVPN site files (0644), and adapt the configuration *as the Caddy account* before reloading.
  `sudo flexvpn doctor` reports it as "Caddy access to the FlexVPN site file". No manual chmod is
  needed; if a parent such as `/etc/caddy` itself is closed to the `caddy` account, the installer
  names it and changes nothing outside its own directory.
- **Symptom:** `Caddy rejected the combined configuration; all FlexVPN changes were rolled back`
  → your existing Caddyfile has a form that cannot take an extra site (for example a single-site
  file without braces). Use manual mode or convert the Caddyfile to site blocks yourself.
- **Symptom:** `Nginx does not include /etc/nginx/conf.d/*.conf` → use manual mode or include it.

### Instance name, project or volumes already exist
- **Symptom:** `Instance name 'main' already installed`, `Compose project 'flexvpn-main' already exists`,
  `Docker volume ... does not belong to this instance`.
- **Cause:** an earlier installation or another project with the same name.
- **Remedy:** manage the existing instance with `sudo flexvpn --instance main ...`, continue it
  with `--resume main`, or install under a new name. The installer never adopts or deletes
  volumes it cannot prove it owns.

### Interrupted installation
- **Symptom:** `Progress was saved. Resume with: sudo bash scripts/install.sh --resume <instance>`.
- **Remedy:** fix the reported cause and run exactly that command (it asks for the bot token again
  if the owner setup had not finished). `sudo flexvpn repair` does the same.

### Database password does not match an existing volume
- **Symptom:** API not ready, logs show `password authentication failed`; or the installer says
  `A database volume exists but its password is unknown`.
- **Cause:** PostgreSQL applies `POSTGRES_PASSWORD` only when its volume is first created; a
  changed `instance.env` (or a lost one) no longer matches.
- **Remedy:** restore the original `instance.env` from a server backup
  (`instance/instance.env` inside the backup). Do not delete the volume and do not "reset" the
  password by editing the file.

### Migration failure
- **During installation:** `Database revision X is not the code head` or a failed `migrate` run.
  Check `sudo flexvpn logs migrate --tail 200`. A database created from a pre-release body of
  migration 0024 must be recreated (development only).
- **During an update:** see [Update failed](#update-failed).

### Low disk space
- **Before installing:** 10 GB free required (images are built locally).
- **After installing:** `doctor` fails below 2 GB and warns below 5 GB.
- **Remedy:** `sudo flexvpn repair --images` removes older images of this instance; prune old
  manual backups with `sudo flexvpn backup prune --keep 5`; move backups off the server
  (`backup export`). Do not run `docker system prune --volumes`: it can delete other projects' data.

### Bad file permissions
- **Symptom:** `Permissions of instance.env: 0o644 FAIL`, `... is writable by other users`.
- **Remedy:** `sudo chmod 600 /opt/flexvpn/<instance>/instance.env /opt/flexvpn/<instance>/state/manifest.json`.
  Symlinked manifests, env files or proxy files are refused on purpose.

## Telegram

### Wrong token
- **Symptom:** `Token check: Telegram rejected the token (revoked or mistyped)`; or the bot logs
  `TelegramUnauthorizedError`.
- **Remedy:** copy the token again from @BotFather. After installation, a new token of the
  same bot: `sudo flexvpn bot rotate-token` (a token of a *different* bot is refused there). To move
  the installation to a different bot: `sudo flexvpn bot switch-bot` (the owner first presses
  `/start` in the new bot).

### Wrong owner ID
- **Symptom:** you do not see the Admin entry in the bot; the test message fails with
  `chat not found`.
- **Cause:** the ID is not your numeric user ID (for example a @username, a channel ID or the bot's ID).
- **Remedy:** ownership cannot be changed after installation (by design). If the wrong ID was
  entered on a fresh installation without data, purge and reinstall:
  `sudo flexvpn uninstall --purge`, then install again.

### The owner did not press START
- **Symptom:** `Test message: Telegram refused. The owner has not pressed START in this bot yet, or has blocked it.`
- **Remedy:** open the bot with the owner account, press START (unblock it if needed), then
  `sudo flexvpn bot test-message`.

### "no polling confirmation in recent logs" while the bot answers
- Before P5 Part 3 the check only looked for aiogram's start-up line in the last 30 minutes of
  bot logs, so any bot running longer than that was reported this way although it worked.
  Bots from P5 Part 3 log `Polling heartbeat for bot @…` every 10 minutes and the warning goes
  away after `sudo flexvpn update`. If it remains, read `sudo flexvpn logs bot --since 30m`.

### Another program uses the same bot (webhook or polling)
- **Symptom:** installer warns `A webhook is set for this bot`; doctor `--telegram` reports
  `a webhook is set`; bot status `another process is polling this bot token (duplicate consumer)`.
- **Remedy:** stop the other program and remove its webhook there (Bot API `deleteWebhook`).
  FlexVPN never removes another program's webhook or stops it. Meanwhile keep FlexVPN's bot
  stopped: `sudo flexvpn stop bot`; afterwards `sudo flexvpn start bot`.
- A second FlexVPN instance on the same server cannot use the same bot (`This bot is already used by FlexVPN instance ...`).

### Bot cannot reach Telegram / restarts repeatedly
- **Symptom:** `the bot cannot reach api.telegram.org (DNS, routing or egress filtering)`,
  `the bot container restarted N times`.
- **Check:** `curl -sS https://api.telegram.org` from the server.
- **Cause:** blocked egress, DNS or routing. The current bot process exits when Telegram is
  unreachable at startup and Docker restarts it, which uses CPU.
- **Remedy:** fix connectivity; until then `sudo flexvpn stop bot`. Then `sudo flexvpn start bot`
  and `sudo flexvpn bot status`.

## HTTPS, domains and the Mini Apps

### Certificate or DNS failures
- **Symptom:** `https-admin: ... not reachable`, `TLS certificate not valid yet`,
  `DNS for ... no A/AAAA record found`.
- **Check:** `dig +short admin.your-domain.com`, `sudo flexvpn logs proxy`, `sudo ufw status`.
- **Cause:** DNS not pointing to the server yet, port 80/443 (or your HTTPS port) closed in a
  firewall or at the provider, a CDN proxy in front, reserved example names.
- **Remedy:** fix DNS; allow the ports yourself (the installer never changes firewall rules);
  then `sudo flexvpn config proxy-apply` and `sudo flexvpn doctor`.
- `reached a server, but not the FlexVPN app` → the domain is served by another site/vhost;
  check the proxy routes.

### The Mini App does not open in Telegram
- **Check:** open `https://pay.your-domain.com/health` in a browser — it must answer
  `{"status":"ok","component":"payment"}` with a valid certificate.
- **Cause:** invalid certificate, wrong origin, HTTP instead of HTTPS, or a port Telegram cannot reach.
- **Remedy:** fix HTTPS first. The origins are fixed at installation; they must be exactly what
  the proxy serves (including `:8443` if used).

### Admin shows an origin or sign-in error
- **Cause:** the Admin must be opened from the bot (Telegram signs the session); opening the URL
  in a normal browser cannot sign in. Cookies are accepted only from the exact Admin origin.
- **Check:** `sudo flexvpn config show` (Admin origin) and that the proxy serves exactly that origin.
- **Session expired:** open the Admin again from the bot. Payment sessions last 10 minutes by
  default (`sudo flexvpn config set-session-lifetime`, 60–900 s); customers reopen the payment
  from the bot.

## Payments, SMS and providers

### Payment stuck or under review
- **Check:** `sudo flexvpn payments` (counts only) and the Admin's payment review queue.
- **Cause:** manual review mode, non-exact amount, missing or ambiguous SMS, late receipt.
- **Remedy:** review in the Admin. Never credit money outside the review flow.

### SMS gateway offline or webhooks lost
- **Symptom:** device `STALE/OFFLINE` in `sudo flexvpn payments`; `400 HTTPS required` in API logs
  for webhooks.
- **Remedy:** check the phone, its app and network. The webhook URL is
  `https://<admin-domain>/webhooks/sms/<device-id>`. If the API was stopped (update, restart),
  open the SMS gateway app and resend failed or pending messages — the manager prints the exact
  time window after updates. `400 HTTPS required` behind a custom proxy means it does not send
  `X-Forwarded-Proto: https`.

### Provider changes do nothing
- **Cause:** provider changes start automatically only once the panel for new services is verified
  (key, compatibility check, groups), or the emergency stop is on (`Provider mutations: STOPPED`).
- **Remedy:** run the connection check in the Admin's provider page; to lift the emergency stop,
  `sudo flexvpn config provider-mutations auto`.

### PasarGuard unavailable or credentials refused
- **Check:** `sudo flexvpn provider --check-connection`.
- **Cause:** panel down/unreachable, or the Admin's connection URL differs from the server
  setting (`... differs from the server setting; provider calls will be refused`), or the secret
  reference is not `secret://pasarguard/e2-test`.
- **Remedy:** make both URLs identical: `sudo flexvpn config set-pasarguard --origin <url>`.

### PasarGuard was updated, a group disappeared, or one operation is "restricted"
- **Version is only metadata.** A new or unknown PasarGuard version never stops sales, renewals,
  test grants, manual services or any other operation on its own. Every write is sent normally
  with its usual safeguards (stable identity, locks, idempotency, read-back).
- **API check:** Admin → سرویس‌دهنده → the connection → «بررسی سازگاری API» (read-only: version,
  first groups page, one group from that list, one account this bot created; no user is created or
  changed, stored groups are not touched). It shows the reported version, the last attempt and last
  success, each READ capability and the state of each WRITE capability.
- **A WRITE capability shows «متوقف پس از خطای واقعی» (`capability_restricted`):** a real write on
  this panel was refused by the panel (`request_rejected`, 400/422), by the key's scope
  (`missing_scope`, 403) or returned a response that does not match the contract
  (`schema_incompatible`). Only that operation on that panel waits (nothing is sent, nothing is
  charged again; a create rejected for one plan stops only that plan version, the group's other
  plans keep selling); everything else
  keeps working and admins got one Telegram notice. Fix the cause
  (key scope, panel setting, or update the bot if the panel changed its API), then «رفع محدودیت».
  It also lifts by itself when the panel reports another version or the key changes. Timeouts,
  5xx, 429 and 401 never restrict.
- **Group sync:** «همگام‌سازی گروه‌ها» reads every page and saves only a complete, valid list; it
  has its own last attempt/success and error. If it fails, the stored groups stay as they were and
  are labeled «ذخیره‌شده، تأییدنشده»; fix the cause and run it again.
- **A group was deleted in PasarGuard:** after the next successful sync it moves to «حذف‌شده از
  پنل», disappears from selectors and the bot's plan list, and only plans mapped to that group on
  that panel stop selling (admins get one notice naming them, with any paid orders awaiting
  delivery). Services, links, orders and history are kept. If the group comes back, it is
  selectable again; plans you disabled yourself stay disabled.
- **Codes:** `missing_scope` — the API key lacks a scope; grant it in PasarGuard (a missing
  `system.read` alone blocks nothing). `auth_configuration` — key rejected or server slot/URL
  mismatch (see above); on PasarGuard 5.6+ also check whether the key has an optional
  `max_requests` limit. `schema_incompatible` / `endpoint_not_found` / `unexpected_status` — the
  response does not match the contract (or a proxy answers instead of the panel); stored data stays
  unchanged. `rate_limited` — the panel or its proxy throttled; checks back off (honoring
  `Retry-After`). `panel_unreachable` — timeout, network, TLS/DNS or 5xx: unknown, not incompatible.
- **Rotated the API key in the same slot:** nothing to reset; the next automatic check (within about
  a minute of the restart) notices the new key and drops results observed with the old one.

## Updates, backups and removal

### Update failed
- `Build failed` / backup failed → nothing changed; the previous version keeps running.
- `The migration failed and PostgreSQL rolled it back; the schema is unchanged` → the previous
  version was restarted automatically; report the failure.
- `The migration stopped at revision X ... services stay stopped` or `The new version is not healthy`
  → do **not** start the old version on the new schema. Prefer a forward fix (a newer release).
  The pre-update backup can be restored only by your explicit `sudo flexvpn restore <id>`.
- `Could not reach the GitHub repository` → network or DNS from the server to `github.com`
  (the repository is public; no credentials are needed). Test with
  `GIT_TERMINAL_PROMPT=0 git -c credential.helper= ls-remote https://github.com/azumirax/flexvpn..git HEAD`.
- `No stable release has been published on GitHub yet` → expected until releases exist;
  `--channel main` follows the development branch on explicit request only.

### Backup or restore refused
- `Not enough free space` → free space or export old backups.
- `... is corrupted (checksum mismatch)` / `cannot be read by pg_restore` → do not restore that
  backup; use another one.
- `The backup's database schema ... is newer than or unknown` → update FlexVPN first.
- `This backup belongs to another instance` → only for a server migration:
  `--allow-other-instance` (the instance then takes over the backup's domains, owner and bot).
- After a restore, the previous database remains as `flexvpn_before_restore_<time>`; drop it only
  after verifying: `sudo flexvpn restore --drop-retained <name>`.

### Recovering after an uninstall
- Application removed (data kept): `sudo flexvpn repair` rebuilds and starts it.
- Purged: data is gone; restore from a backup you exported before
  (install again, `backup import`, `restore <id> --allow-other-instance` with the `...-imported` id
  that `backup import` prints).
- `SKIP ... ownership marker missing` → a file or container did not carry this instance's ID and
  was left for you to review manually.

### Several instances
- `Several instances are installed; choose one with --instance NAME` → add `--instance <name>`.
- Each instance needs its own bot, domains and loopback ports.
