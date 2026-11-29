#!/usr/bin/env bash
# One benchmark pass for one image tag (see README.md). Restores the seeded database and an
# empty Redis first, so every pass starts from identical data.
#   BENCH_TAG=before ./run.sh <name> [loadgen options...]
set -euo pipefail
: "${BENCH_TAG:?}" "${BENCH_DATA:?}" "${BENCH_RESULTS:?}" "${BENCH_HARNESS:?}"
name=$1; shift
here=$(cd "$(dirname "$0")" && pwd)
dc() { docker compose -p fvbench -f "$here/../../compose.yaml" -f "$here/compose.bench.yaml" "$@"; }
dump=${BENCH_DUMP:-$BENCH_DATA/seed-1000.dump}
dc stop bot api worker ops admin payment >/dev/null 2>&1 || true
dc up -d --wait db redis >/dev/null
dc exec -T db dropdb -U flexvpn --if-exists --force flexvpn_test
dc exec -T db createdb -U flexvpn flexvpn_test
dc exec -T db pg_restore -U flexvpn -d flexvpn_test --no-owner < "$dump"
dc exec -T db psql -U flexvpn -d flexvpn_test -qc "VACUUM ANALYZE" >/dev/null
dc exec -T redis redis-cli FLUSHALL >/dev/null
rm -f "$BENCH_RESULTS"/counters/*.json
pkill -f "loadgen.py" 2>/dev/null || true
dc up -d --no-build --force-recreate migrate api worker ops bot admin payment >/dev/null 2>&1
dc up -d --wait --no-build api worker ops admin payment >/dev/null
sleep 20  # bot reconnect and first scheduled tasks settle
taskset -c "${BENCH_LOADGEN_CPU:-3}" "${BENCH_PYTHON:-python3}" "$here/loadgen.py" \
  --data "$BENCH_DATA" --counters "$BENCH_RESULTS/counters" \
  --out "$BENCH_RESULTS/$name.json" "$@"
