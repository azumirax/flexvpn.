# 3x-ui v2.8.11 contract (Issue #101, stage A)

VERIFIED CONTRACT: official tag `v2.8.11`, commit
`52fdf5d4296b4534e25d6221d82ec7d819a9b952` (released 2026-03-04). Source links below point to
that immutable tree.
Lab: the official release archive `x-ui-linux-amd64.tar.gz` of that tag (SHA-256
`0abee91c…0f52`, bundled Xray 26.2.6), run unmodified in a disposable container with synthetic
data. No owner server, panel or customer data was used. Adapter:
`backend/src/flexvpn/providers/xui.py`; tests: `backend/tests/test_xui.py`. Stage A adds no
sales path. Stage B (below) connects it to FlexVPN's existing sales, renewal, test and link
flows.

**Owner decision (2026-12-01):** stay on 3x-ui **2.8.11** with Shadowsocks **`aes-256-gcm`**
only; Shadowsocks-2022 stays disabled; FlexVPN never restarts Xray automatically; fixing the
panel's own bugs (below) waits until the bot is fully running. No version re-comparison or panel
upgrade before then.

## Authentication and session

| Item | Contract | Source |
| --- | --- | --- |
| URL | Every route is under `webBasePath` (e.g. `/abc/`); the configured panel URL is the full HTTPS address including it | `web/web.go` `engine.Group(basePath)` |
| Login | `POST {base}/login`, form `username`, `password` (`twoFactorCode` unused: no TOTP); always HTTP 200 JSON `{success,msg,obj}` | [index.go#L58](https://github.com/MHSanaei/3x-ui/blob/52fdf5d4296b4534e25d6221d82ec7d819a9b952/web/controller/index.go#L58) |
| Session | Cookie `3x-ui` (gin cookie store signed with the panel secret kept in its DB; survives restarts), `Max-Age` = `sessionMaxAge` minutes (default 360) | [web.go#L216](https://github.com/MHSanaei/3x-ui/blob/52fdf5d4296b4534e25d6221d82ec7d819a9b952/web/web.go#L216) |
| Expired session | `/panel/api/*` → **HTTP 404, empty body** (`checkAPIAuth`); `/panel/*` with `X-Requested-With: XMLHttpRequest` → HTTP 401 JSON | [api.go#L29](https://github.com/MHSanaei/3x-ui/blob/52fdf5d4296b4534e25d6221d82ec7d819a9b952/web/controller/api.go#L29), [base.go#L19](https://github.com/MHSanaei/3x-ui/blob/52fdf5d4296b4534e25d6221d82ec7d819a9b952/web/controller/base.go#L19) |
| Response | `{"success": bool, "msg": str, "obj": any}` with HTTP 200 also for failures; `msg` is localized text | `web/controller/util.go` |

Security facts: a failed login writes the **submitted password** into the panel log
([index.go#L80](https://github.com/MHSanaei/3x-ui/blob/52fdf5d4296b4534e25d6221d82ec7d819a9b952/web/controller/index.go#L80); seen in the lab log). The cookie value carries
the admin's bcrypt hash (gob-encoded user), so it is a secret. The panel discards Gin's error
output ([web.go#L179](https://github.com/MHSanaei/3x-ui/blob/52fdf5d4296b4534e25d6221d82ec7d819a9b952/web/web.go#L179)), so an HTTP 500 leaves no log line.

Adapter: one login per process and credential, cookie only in memory and sent only to the
panel URL (as an explicit header; the subscription is fetched by a separate client with an
empty cookie jar, so even a shared client's jar never carries it there); re-login once after a 404-with-empty-body / 401, then fail; a rejected password is not
tried again for 300 s (no retry storm, no repeated password in the panel log); a changed
secret is a new session. TLS is always verified (system trust store; no opt-out).

## Endpoints used (exactly the requests the official web UI sends)

| Operation | Request | Notes |
| --- | --- | --- |
| Destination list | `GET /panel/api/inbounds/list` | Whole list incl. every client's JSON; admin choice only, paged locally |
| One inbound | `GET /panel/api/inbounds/get/{id}` | `settings` (client JSON) as a string; `clientStats` is null here |
| Usage of one client | `GET /panel/api/inbounds/getClientTraffics/{email}` | `client_traffics` row; `success=false` when unknown |
| Create | `POST /panel/api/inbounds/addClient`, form `id`, `settings={"clients":[client]}` | [inbound.go#L561](https://github.com/MHSanaei/3x-ui/blob/52fdf5d4296b4534e25d6221d82ec7d819a9b952/web/service/inbound.go#L561) |
| Renew, enable, rotate | `POST /panel/api/inbounds/updateClient/{email}`, same form | **replaces the whole client** ([#L767](https://github.com/MHSanaei/3x-ui/blob/52fdf5d4296b4534e25d6221d82ec7d819a9b952/web/service/inbound.go#L767)); Shadowsocks client id = email |
| Delete | `POST /panel/api/inbounds/{id}/delClient/{email}` | success even for an unknown id; refused for the last client of an inbound |
| Subscription settings | `POST /panel/setting/defaultSettings` → `subEnable`, `subURI` | as `inbounds.html` `getDefaultSettings` |
| Subscription | `GET {subURI}{subId}` on the subscription server, no cookie | plain lines or base64 (`subEncrypt`); 400 `Error!` when no enabled client |

Not used: inbound add/update/delete, `updateClientTraffic`, any reset, `resetAllTraffics`,
`delDepletedClients`, settings updates, Xray restart, the database, `x-ui` CLI.

## Client fields, units and Shadowsocks rules

Client JSON (from `Inbound.ShadowsocksSettings.Shadowsocks.toJson`, `web/assets/js/model/inbound.js`):
`method, password, email, limitIp, totalGB, expiryTime, enable, tgId, subId, comment, reset`
(+ `created_at`, `updated_at` set by the panel).

- `totalGB` is **bytes**; `expiryTime` is **milliseconds**: `>0` absolute, `0` none, **`<0` a
  waiting duration** that `adjustTraffics` ([#L1068](https://github.com/MHSanaei/3x-ui/blob/52fdf5d4296b4534e25d6221d82ec7d819a9b952/web/service/inbound.go#L1068)) turns
  into `now + duration` when the 10 s traffic job first records bytes for the client.
- The panel round-trips client JSON through float64 maps: quotas and times are kept ≤ 2^53.
- Email is the panel-wide, case-insensitive unique key (`checkEmailsExistForClients`), so a
  repeated create with the same email cannot make a second client.
- `method` per client: the inbound method for legacy ciphers, `""` for 2022 ciphers
  (`inbound_modal.html`). A legacy client without it makes Xray refuse to start (*all* users
  down) — reproduced in the lab.
- Client key: random 32 bytes base64 (16 for `2022-blake3-aes-128-gcm`); subId: 16 of `[a-z0-9]`.
- `reset` = 0 (no panel auto-renewal; FlexVPN renews only after payment).

Eligible destination (`_eligibility`): protocol `shadowsocks`, inbound enabled, method
**`aes-256-gcm`** (owner decision; other legacy ciphers `method_not_approved`), TCP without TLS,
no inbound-wide quota, expiry or `trafficReset`. `externalProxy` is allowed: v2.8.11 deletes it
before writing the Xray config (`web/service/xray.go`), so client writes, renewal, traffic and
validity are unaffected; it only replaces address and port (and `security` per `forceTls`) in
generated links.
`2022-blake3-chacha20-poly1305` is single-user (one shared key) and refused; other
**Shadowsocks-2022 methods are refused (`ss2022_restarts_xray`)** — see bugs. Identity of a
destination: id + fingerprint (HMAC-SHA-256 of tag and method keyed by the inbound's random
server key). In the lab a deleted and re-added inbound got a new id; the fingerprint still
refuses any reuse. Eligibility is checked again on every write that keeps the user in Xray
(create, renew, enable, rotate); disable and delete stay possible on a no longer sellable
inbound.

## State, renewal, links

- State from `getClientTraffics`: `disabled` (JSON enable false), `limited` (`total>0`,
  `up+down ≥ total`), `on_hold` (`expiryTime<0`), `expired`, else `active`. v2.8.11 replaces the
  row's enable with the JSON flag ([#L2027](https://github.com/MHSanaei/3x-ui/blob/52fdf5d4296b4534e25d6221d82ec7d819a9b952/web/service/inbound.go#L2027)), so depleted and
  expired clients are derived from counters and times.
- Renewal sends absolute values decided by `paid_provider_contract` (quota = used + remaining +
  purchased; validity = the new plan duration; active → absolute expiry, waiting → negative
  duration) and keeps every other field. `updateClient` never touches `up/down/allTime`.
  **Renewal never changes `enable`:** a disabled client gets the quota and a waiting validity
  and stays disabled (validity starts at first use after an authorized re-enable); a plan made
  while the client looked enabled is refused once it is disabled (`enable_state_changed`).
- Retries: the caller persists `operation_started` (and, for renewals, the planned-from
  `previous_limit_bytes`/`previous_expiry_ms`) before the first attempt. A retry sends nothing
  when the client already holds the wanted values, also when first traffic has since turned the
  waiting expiry into `first use + duration` (no second renewal, no validity reset). A client
  that changed since the plan otherwise is a `CONFLICT` (`changed_since_plan`) to re-plan.
- Ownership: every operation on a sold service names its whole binding (inbound id, fingerprint,
  email, marker); the marker must be on that client and on no other one.
- Links: subscription = `subURI + subId` (as `inbound_info_modal.html`), only when `subURI` is
  HTTPS to a host name or public IP (no loopback, private, link-local or `localhost`), without
  credentials, query, fragment, `%`, `..` or unusual path characters; config = the single
  `ss://` line the panel generates, accepted only when its decoded `method:key` is this client's
  and its port is the inbound's, or with `externalProxy` one of its entries' ports (the panel
  writes one line per entry, `sub/subService.go` `genShadowsocksLink`). Several lines, another
  client's key or an unknown format are
  not delivered; the subscription link stays deliverable. Fetching it reads only the panel DB
  (`GetSubs`): no traffic, no validity start (lab: 3 fetches, still `on_hold`, 0 bytes).

## Writes, locking and SQLite

`AddInboundClient`/`UpdateInboundClient` read the inbound **outside** their transaction, edit
the whole client JSON and save it; the traffic job saves whole `client_traffics` rows and
rewrites inbound JSON on first use. SQLite runs in `delete` journal mode, 5 s busy timeout.
Lab: 20 parallel raw `addClient` calls → 10 HTTP 500 (empty), 10 success, **2 "successful"
clients missing**, 20 usage rows written (12 orphans). Therefore:

- the adapter serializes its writes per panel with one asyncio lock, and **only an adapter built
  with `writer=True` may write** (`CAPABILITY_RESTRICTED` otherwise, before any request).
  Stage B creates the writer only inside the ops executor, the single process that holds the
  executor advisory lock (`ops.py`, `EXECUTOR_LOCK`), so no two processes write to the panel;
  every other process reads only;
- any write whose result is unknown (timeout, connection loss, 5xx, `success=false`, non-JSON)
  is `UNCERTAIN_MUTATION`, never resent; the caller re-runs the same absolute operation, which
  reads first and verifies by read-back (JSON fields + usage row). Only a session rejection
  (404 empty / 401, before any handler) is resent after re-login;
- FlexVPN cannot lock the panel's own job or an admin's manual edit: read-back detects a lost
  write; an admin changing or copying the ownership comment makes later writes refuse
  (`CONFLICT`). FlexVPN never restarts Xray.

## Lab evidence (official v2.8.11 + Xray 26.2.6, real Shadowsocks traffic through an Xray client)

| Check | Result |
| --- | --- |
| Create (4 requests, ~20–25 ms), retry with same identity, lost `addClient` reply | one client, verified, no duplicate |
| First use: 8 MB download | `on_hold` → `active`, expiry = job tick + exact duration (≈1.6–8 s after the connection) |
| Usage | up/down/allTime recorded; kept on renewal, rotation, enable/disable, panel restart |
| Active renewal with remaining quota; repeat | absolute quota/expiry set, usage kept; repeat sends no write |
| Quota exhausted | `limited` after ≤10 s; new connections refused; **overrun** (8.0 MB on a 5 MiB quota) |
| Renewal of limited / expired | re-enabled / back to On Hold, usage kept; next first use starts the new duration |
| Disable / enable | new connections refused / restored; subscription returns no config while disabled |
| Rotation (key + subId) | old config refused, new works, quota/usage/expiry kept |
| Already open connection after disable or rotation | **kept running** until it ended (no Xray restart) |
| Delete, repeat delete | client and usage row gone; old config refused; repeat is a no-op |
| Rejected session, panel restart, wrong password, wrong base path, panel down | 1 re-login; restart keeps session; 1 login then blocked; `not_found`; fails closed, applies once after restart |
| 20 concurrent adapter creates during traffic + 6 renewals of streaming clients | all present and verified, quotas kept, no `database is locked`, 0.025 s/create |
| SQLite after all tests and after restart (`integrity_check`, duplicates, JSON vs usage rows) | ok; 0 duplicates, 0 mismatches; only the 12+12 orphans of the raw parallel test |

## Bugs and risks found

| # | Finding | Versions | Effect | FlexVPN handling |
| --- | --- | --- | --- | --- |
| 1 | Shadowsocks-2022 user cannot be added live: `Unknown account type: xray.proxy.shadowsocks_2022.ServerConfig` ([api.go#L165](https://github.com/MHSanaei/3x-ui/blob/52fdf5d4296b4534e25d6221d82ec7d819a9b952/xray/api.go#L165)) → panel restarts the whole Xray (≤30 s later) | 2.8.11 lab; **2.9.4 lab: same error** | every create/renew/enable on a 2022 inbound drops all connections of the panel; new client works only after the restart | 2022 inbounds not sellable (owner decision 2026-12-01) |
| 2 | Issue #4046: after an admin edits an inbound, expired clients work again; the job does not cut them again | 2.8.11 reproduced (Shadowsocks); `UpdateInbound` re-adds every JSON client | free service until Xray restarts (restart restored the cut-off in the lab) | not fixable from the adapter; the admin restarts Xray by hand after editing a sold inbound (FlexVPN never restarts it) |
| 3 | Lost updates / orphan usage rows under concurrent client writes | 2.8.11 lab; same code in 2.9.4 | lost clients, partial commits on HTTP 500 | serialized writes, read-back, uncertain → reconcile |
| 4 | Legacy client without `method` (or a broken client) stops Xray from starting | 2.8.11 lab | full outage at next restart | adapter sends the official field; no panel edits |
| 5 | Failed login logs the password; cookie holds the password hash | 2.8.11, 2.9.4 source | credential exposure in panel logs | single attempt, 300 s block, cookie memory-only |
| 6 | Enforcement delay ≤10 s; open connections not cut | 2.8.11 lab (Shadowsocks); #4119 reports it on 2.9.3 VLESS | quota overrun; disabled/rotated users keep an open session | report only (would need an Xray restart) |
| 7 | GHSA-jm48-m3rr-9hgg (CVE-2026-55477, High 7.2): authenticated admin arbitrary file write via DB import + Xray log path | `v2 ≤ 2.9.4`, no v2 fix; fixed in 3.3.1 | needs panel admin access | restrict the panel's admin URL to trusted IPs (incl. the bot server), never the client or subscription ports; strong unique password; not a fix |

Other reports checked: #4026 (undeletable clients, 2.8.11, no fix, protocol not stated — not
reproduced), #4119 (2.9.3 VLESS, see 6), #4310 (auto-renew re-enable, 2.9.4/3.x; FlexVPN uses
`reset=0`), #4112 (`x-ui update` 2.8.11→2.9.2 wiped data; FlexVPN never updates the panel),
#4414 (3.0.2 bulk Shadowsocks-2022 breaks Xray; not 2.x), #3989/#4040/#4005 (VLESS/Reality/mKCP
links, not Shadowsocks), #3895 (IP limit, fixed in 2.9.1; FlexVPN sets `limitIp` 0).
Several advisories published in Sept–Oct 2026 list no version range on the advisory page; their
effect on 2.8.11 is not established.

Rows 1–6 are the panel's own behavior. By owner decision they stay as known limitations until the
bot is fully running; the adapter only avoids or detects them.

## v2.8.11 vs v2.9.4 (tag `v2.9.4`, commit `50603fd43005e45f0cf56585f67708b9c5fb050c`, Xray 26.4.25)

Relevant changes (source diff, 112 commits): `getClientTraffics` keeps the row's enable
(7f7ae0c, v2.9.1); the job also writes `enable=false` into client JSON for depleted/expired
clients (so they read as `disabled` and the state mapping above would change — seen in the
2.9.4 lab); `updateClientTraffic` keeps `allTime`; `delClient` reports an unknown id; O(N)
traffic merge for large inbounds; SSRF protection; session cookie centralization; optional
Xray restart on auto-disable. Unchanged: unsynchronized client JSON writes (bug 3), the
Shadowsocks-2022 live-add failure (bug 1, lab-confirmed), password logging (bug 5),
GHSA-jm48 (bug 7). The 2.9.4 lab also showed its `inbounds/add` dropping the legacy client
`method`, breaking Xray the same way (bug 4). Conclusion: no evidence that 2.9.4 is more
reliable for this use; the target stays 2.8.11 (owner decision required to change it).

## Limits of these tests

Single host, loopback network, synthetic data; one panel and one inbound family; no reverse
proxy, separate subscription domain or custom paths beyond `webBasePath` (the adapter uses the
panel-announced `subURI` and rejects non-HTTPS or loopback addresses); no multi-day validity,
no Xray crash mid-request, no long soak or load test. A passing lab run is not live verification
on the owner's panel. FlexVPN backups do not include the panel database: back up `x-ui.db`
separately.


## Stage B: integration (Issue #101)

One shared financial and business logic; only real panel differences live in
`backend/src/flexvpn/xui_service.py`. Tests: `backend/tests/test_xui_integration.py` (real
PostgreSQL, synthetic v2.8.11 transport), `backend/tests/test_xui.py` (adapter).

| Rule | Implementation |
| --- | --- |
| Two panels at once | `provider_connections.provider_type IN ('pasarguard','xui')`; one connection **per type** takes new services (`uq_new_services_per_type`, migration 0048). Switching or losing one panel never stops the other; the ops executor gates writes per panel type (`ops.ready_types`). |
| Destination | An inbound is a provider group `<inbound id>:<fingerprint>`; only enabled Shadowsocks `aes-256-gcm` inbounds without inbound-wide limit/reset are sellable. A recreated inbound is a new group; the old one is removed and its plans stop selling. Changing a product's destination publishes the same terms as a new version (`catalog.change_destination`), so earlier orders, services and tests keep theirs. Telegram admin «مقصد فروش محصولات» and Flex OS (product page, provider page with the live inbound list) use this one path. |
| Writer | Only inside `xui_service.writer_scope()`, entered by the ops executor while it holds `ops.EXECUTOR_LOCK`; any other process gets `CAPABILITY_RESTRICTED` before any state change or request. Every write (create, renewal, link change, enable/disable, delete, refund) also holds a PostgreSQL session advisory lock per panel URL (`panel_write_lock`) from its first read to its read-back, so writes are one at a time across processes, also when an executor lost its control lock or a replaced process is still finishing a request. Polls, links, checks and PasarGuard never take it. |
| Create | Email (8 random characters), ownership marker, client key and subscription id are committed with the operation start before the first `addClient` (`xui_pending_identities`, deleted once settled). A retry reads first and resends exactly the stored values; the panel email is unique, so no duplicate client. Read-back: On Hold, quota, zero usage. |
| Before payment | A renewal is paid for only after `verify_renewal_target`: the client exists with its ownership marker on the recorded inbound identity, the inbound still sells, and the state is renewable (fresh, finite, disabled exactly when FlexVPN says so); otherwise no money is reserved. Fulfillment checks again before the write. |
| Before delivery | Links, config and QR exist only for a service whose create was verified and recorded (`provider_account_id`, On Hold or later); an uncertain create shows nothing until it is reconciled. |
| Refunds | `refunds._provider_intent` queues `xui.refund_reconcile` for an X-UI service (ops work class). A refunded purchase removes the owned client (proven absence is success). A refunded renewal restores, from its frozen intent, the previous quota and the previous validity (an On Hold renewal kept the same waiting duration, so only the quota); usage since the renewal counts against the earlier rights and counters are never reset; nothing is sent when the renewal never reached the panel or is already undone. `suspend`/`resume` (refund under review or rejected) never touch the panel; an event whose refund is not decided that way, or whose renewal was followed by a later one, is settled without any request. Until a decided refund's panel effect is settled (its outbox event completed; the money side is `RefundCase.state`), the service is not renewed (refused before payment) and no new X-UI write starts on it. Repeated failure notifies admins (`provider.refund_manual_review`) and keeps retrying. PasarGuard refunds are unchanged (their panel effect is still the earlier, unimplemented `refund.provider_reconcile`). |
| Renewal | The one policy (`paid_provider_contract.plan_reading`, shared with PasarGuard): quota = used + remaining + purchased; active → now + plan duration; unused On Hold keeps waiting; expired → On Hold; disabled stays disabled with a waiting validity (starts at the first use after an authorized re-enable); exhausted quota is `active` with nothing remaining. Intent, final revision and dispatch marker are committed before `updateClient`; an uncertain result is reconciled by reading (nothing sent when applied; resent only when the client still holds the planned-from values). Usage counters are never reset. Ownership and inbound identity are proven (`read_owned`) before planning. |
| First use | Status polls read one usage row (`getClientTraffics`); validity starts only when the panel recorded traffic (negative expiry turned absolute). Links, QR or subscription fetches never start it. |
| Links | Subscription (`subURI` + subId) and the panel's own `ss://` config, each proven on its own. Both come from the panel itself: the subscription link exactly as `inbounds.html` builds it from `POST /panel/setting/defaultSettings` (`subURI`, computed by `SettingService.GetDefaultSettings` when not set), and the config generated server-side by `SubService.genShadowsocksLink` and served by the panel's subscription server for this client's subId. v2.8.11 has **no other server-side way** to obtain a client config: the admin UI builds it in browser JavaScript (`web/assets/js/model/inbound.js` `genSSLink`) and no API returns it; FlexVPN therefore never generates a config itself. A disabled subscription service means no config either (reported to the admin by the compatibility check); the subscription host must resolve only to public unicast addresses and the fetch connects to that checked address (TLS still verified for the host name). A missing link never hides the other; «دریافت دوباره» only reads again. |
| Tests | `test_offers.product_id`: one optional test per product (set once), default destination = the product's; grants per offer and reset history as before. |
| Not offered for X-UI | FlexVPN automatic renewal (until its own financial/retry tests; manual renewal works), PasarGuard next-plan staging, plan copy between panels. Link change, disable/enable, deletion, gifts, manual free services and refunds use the same flows as PasarGuard. A separate traffic top-up order does not exist in the current order model (purchase and renewal only); renewal carries the remaining traffic. |

### Connecting the panel (setup guide)

1. In the X-UI panel: an inbound Shadowsocks `aes-256-gcm`, TCP without TLS, no inbound quota,
   expiry or periodic reset; Subscription service on with an HTTPS public address (`subURI`).
   Restrict the panel's admin port to trusted IPs (including the bot server), never the client or
   subscription ports. Back up `x-ui.db` separately: FlexVPN backups do not include it.
2. On the bot server: `sudo flexvpn config set-xui` (full panel URL with its base path, username,
   hidden password; letters, digits and `._~+/=:@%,-`). The values stay in the private
   `instance.env`, are included in the FlexVPN server backup (owner-only files) like the PasarGuard keys, and are
   passed only to the API, bot, worker and ops containers.
3. Flex OS → سرویس‌دهنده‌ها → «افزودن اتصال» → نوع پنل X-UI, the same URL → «بررسی سازگاری API»
   → «همگام‌سازی اینباندها».
4. Product page → «مقصد فروش» (or Telegram admin «مقصد فروش محصولات») → the inbound. Optional:
   پلن‌های تست → «پلن تست جدید» with the product.
5. Writes start automatically once the check and the synchronization succeeded
   (`FLEXVPN_PROVIDER_MUTATIONS_ENABLED=0` stays the emergency stop for both panels).

### Stage B verification status

Synthetic transport with real PostgreSQL (CI): purchase, links, first use, renewal of active,
On Hold, expired, disabled and exhausted services, lost create and renewal replies, writer
restriction, rotation, deletion, product test, destination change and both panels selling while
the X-UI panel is down. The stage B real-panel lab (official v2.8.11 binary) was **not run** in
this stage: the agent sandbox refused configuring a local panel. The stage A lab results above
cover the adapter's requests on the real panel; owner-side pre-launch validation on a disposable
panel remains required.

## Issue #110: adding a client sold outside the bot

Read-only, only when a customer adds a service (`backend/src/flexvpn/service_import.py`; tests
`backend/tests/test_service_import.py`, synthetic v2.8.11 transport, real PostgreSQL):

| Step | Request | Rule |
| --- | --- | --- |
| Find | `GET /panel/api/inbounds/list` (one request, existing 16 MiB bound) | v2.8.11 has no client search API. A subscription link's id matches `subId` (exactly one client across all inbounds, else ambiguous: one subscription with several configs is not one service); an `ss://` config matches the Shadowsocks client whose inbound `method` and client `password` equal it (several: narrowed by port, else ambiguous). The server address and `#name` are never used or contacted. |
| State | `GET /panel/api/inbounds/getClientTraffics/{email}` | the same usage row the poll reads |

- Accepted only on an inbound that sells (`_eligibility`: Shadowsocks `aes-256-gcm`, TCP, …),
  with a finite quota and validity, enabled, and a synchronized destination.
- Identity: inbound id + fingerprint, email and the panel's own `created_at` (ms; set at
  `addClient`, kept by `updateClient`, backfilled by the v2.8.11 migration). The binding stores
  `imported:<created_at>` instead of an ownership comment; `_owned` then requires that exact
  creation time, so a deleted and recreated client with the same email is never taken for it.
  Nothing is written to the panel to register it (no comment, no key or link change).
- Admin-typed emails and subscription ids are read and managed only when path-safe
  (`ANY_EMAIL` `[A-Za-z0-9_@-][A-Za-z0-9._@-]{0,31}`, `ANY_SUB_ID` `[A-Za-z0-9_-]{1,64}`); new
  clients keep the 8-character email and 16-character subscription id.
- `ss://` accepted as `genShadowsocksLink` builds it (SIP002: standard base64 of
  `method:key`, `/` percent-encoded in the user part, `@host:port?type=tcp#remark`); URL-safe or
  unpadded base64 is also read. Shadowsocks-2022 (`method:server key:user key`), other ciphers, a
  plugin or a non-TCP `type`, and the old whole-base64 form are refused.
- After adding, every later operation (poll, links, renewal, link change, enable/disable,
  delete, refund) is the existing one on this binding, under the existing writer and lock rules.
