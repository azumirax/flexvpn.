# SMS phone connectivity (Issue #44) and Ping cost (owner condition 4) — 2026-10-21

Branch `fix/payment-sms-40-44`. Covers the owner's approval conditions 3 (thresholds against latency,
Ping reception and the 30 s worker) and 4 (cost of about 1,920 Pings per phone per day). All
figures below come from commands in this repository. The test database is PostgreSQL 17 (local
container); the phone and its key are synthetic.

## 1. What the server infers, and from what

* **Contact** is the server's own receive time of any authenticated event from an enabled phone:
  a Ping, an SMS or an app start. The phone's clock (signed heartbeat time) and its Ping
  `warn`/`fail` checks (battery, outgoing messages) are shown, but never decide connectivity.
  Connectivity never decides a payment (#40).
* **States**, live at the moment the admin page reads them:
  `CONNECTED` · `SUSPECT` (no contact for `heartbeat_stale_seconds`, initial value 70) ·
  `INFERRED_OFFLINE` (none for `heartbeat_offline_seconds`, initial value 115) · `NO_CONTACT` ·
  `DISABLED`. Both thresholds are configurable in Admin → تنظیمات مالی, now in seconds.
* **Refresh** («تازه‌سازی وضعیت اتصال») re-reads the server snapshot and shows the server's
  observation time and the page refresh time (Tehran). It never asks the phone to Ping: the
  stock app v1.77.0 reads its fixed interval once, and there is no server-to-phone Ping request.
* **No phone change.** The Ping interval is only *observed* (smoothed, outage gaps excluded) and
  displayed; it is never set. A panel warning appears when the offline threshold is shorter than
  two observed intervals plus 25 s.

## 2. Outage episodes and Telegram messages

* One incident per phone: opened at the first inferred outage. Every later outage or reconnection
  edits the same Telegram message of each admin with SMS read access. The message shows the last
  contact before the outage, the time the threshold passed, the reconnection time (Tehran,
  with seconds) and the number of outages. It states that the physical disconnect time is unknown,
  and that payment approval does not depend on connectivity.
* The incident closes after **60 minutes of contact without any gap of the offline threshold**,
  with one final edit. The next outage opens a new incident and a new message. Disabling the phone
  closes the incident.
* An outage that ends between two worker cycles (a gap between 115 and 145 s, or worker downtime)
  is detected when the next contact arrives (ingest compares it with the previous contact). The
  outage still counts, and the 60-minute stability clock restarts.
* `SUSPECT` and `warn`/`fail` Pings (for example a low battery) are shown in the panel only; they
  never produce a message.
* Delivery ledger `sms_incident_notices`, one row per incident and admin:
  * The first send is claimed before the network call. A crash before Telegram answers leaves
    the row `uncertain`: it is never resent for the same revision, and is replaced at most once,
    on a later revision.
  * A message the admin deleted gets one replacement; after that the copy ends as `failed`.
  * `message is not modified` counts as delivered. Flood waits pause both delivery lanes and
    retry later.
  * An admin who loses SMS read access is `revoked`.
  * An older revision never overwrites a newer one: each edit renders the incident's current
    revision under a claim token.
  * These messages are not tracked by chat retention, so they are kept for the whole episode.
* `sms.device_unhealthy` / `sms.device_recovered` are no longer emitted; their templates remain
  only for notices queued before the upgrade.

## 3. Thresholds against latency, Ping reception and the 30 s worker (condition 3)

`tests/test_sms_connectivity.py::test_timing_margins_for_a_45_second_ping_and_30_second_worker`
simulates one day (1,920 Pings at 45 s) per case. Every Ping gets 0.2–8 s of latency, every 20th
Ping is delayed further, and the worker runs every 30 s at a random phase:

| Case | Largest gap between contacts | Worker sees |
|---|---|---|
| Extra delay 15 s, no loss | < 70 s | always `CONNECTED` |
| Extra delay 60 s, no loss | < 115 s | at most `SUSPECT`, never offline |
| One lost Ping, next delayed ≤ 15 s | < 115 s | never offline |
| Two lost Pings in a row (20 seeds) | ≥ 115 s | inferred outage (worker or next contact) |

Derived margins for 70/115 s with a fixed 45 s Ping:

* A delay of up to about 25 s on one Ping stays `CONNECTED`. Up to about 70 s, the phone is
  at most `SUSPECT` (panel only).
* After **one lost Ping**, the next Ping may arrive up to about 25 s late before a false outage is
  inferred (90 + 25 = 115 s). This is the tightest margin. If live tests show longer delays
  after a missed Ping (Doze, poor coverage), raise the offline threshold (for example to 135 s,
  about three intervals).
* Two lost Pings in a row are always an inferred outage.
* Detection delay with the 30 s worker:
  * `SUSPECT` is visible 70–100 s after the last contact.
  * A continuing outage is announced 115–145 s after the last contact.
  * A shorter outage is announced at the reconnecting contact.

These are synthetic simulations of the stated latencies. They are not a measurement of the live
phone's network, and the live values are still to be confirmed during the owner's acceptance test.

## 4. Ping volume and cost (condition 4)

Command (synthetic device, real gateway path, one worker pass):

    TEST_DATABASE_URL=…/flexvpn_bench_test BENCH_OUT=<dir> uv run pytest -q -s tests/bench_ping_volume.py

Raw output: `docs/payment-auto-approval-benchmark/2026-10-21/ping-volume/{before,after}.json`.
"Before" is the code at commit `b72dc6a`; "after" is the #44 commit.

| Per phone per day (1,920 Pings) | Before | After |
|---|---|---|
| Raw evidence files (private storage) | 1,920 files, 361 KB data, 7.5 MiB allocated (4 KiB blocks) | unchanged |
| `sms_events` + `stored_files` (heap + indexes) | 1.27 + 0.63 MiB | 1.24 + 0.64 MiB |
| `outbox_events` | +0.78 MiB queued, +1.51 MiB after the worker (row versions) | 0 |
| Worker jobs | 1,920 `sms.process` | 0 |
| Worker time spent on Ping jobs | 19.0 s, 1,920 extra holds of the payment pipeline lock | 0 |
| Ingest latency p50 / p95 | 12.8 / 15.5 ms | 14.9 / 18.6 ms |
| Worker maintenance pass | 13.7 ms | 14.2 ms |

Findings:

* **Ping jobs did nothing useful.** A Ping or app-start job only refreshed device health, which
  the 30 s maintenance cycle already does. Each job still took the global payment pipeline
  lock. Jobs are claimed 50 per 30 s cycle, so after a worker outage, queued Pings were
  competing with real bank SMS for those slots.
* **Change made (minimal and safe):** Pings and app starts no longer queue `sms.process`.
  Ingest still stores the raw file and the immutable `sms_events` row, and nothing is
  deleted. SMS processing is unchanged; the remaining connectivity work runs inside ingest
  (about 2 ms).
* **Remaining cost, with nothing deleted:**
  * **Disk:** about 7.5 MiB a day of allocated space per phone (about 2.7 GiB a year), from
    the 4 KiB block of each tiny raw file. Backups also grow by about 700,000 small files per
    phone per year.
  * **Database:** about 1.9 MiB a day (about 0.7 GiB a year).
  * This is manageable for one or two phones. Reducing it further needs an owner decision,
    for example archiving old Ping evidence into compressed daily bundles, or a longer phone
    Ping interval. Neither is implemented, because each changes evidence storage or the
    phone's settings.

## 5. Release notes for this part

* Migration `0030` adds `sms_device_pings`, `sms_connectivity_incidents` and
  `sms_incident_notices` (additive; `sms_devices` unchanged).
* New installations default to 70/115 s. An installation that already published an SMS policy
  keeps its stored thresholds (previously 300/900 s by default). After deploying, the owner
  publishes 70/115 s (or chosen values) in Admin → تنظیمات مالی → تأیید پرداخت با پیامک. No
  migration rewrites stored configuration.
* No phone setting, Ping interval or Android app is changed.
