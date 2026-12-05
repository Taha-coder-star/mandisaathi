#!/bin/sh
# Task 14.3 (D-065): restore the S-DEMO dump into the compose DB, ready for the demo, in < 2 min (file 10 §4).
#   VM:     sudo sh scripts/demo_reset.sh <sdemo.dump> <last-load-day YYYY-MM-DD>
#   laptop: DC="docker compose -p <name>" sh scripts/demo_reset.sh <dump> <last-load-day>   (a separate project: never your dev volumes)
# Overwrites the whole `mandi` database. Demo phones start fresh: every per-user row is cleared, consent included.
set -eu
DUMP=${1:?usage: demo_reset.sh <dump> <last-load-day>}
DAY=${2:?usage: demo_reset.sh <dump> <last-load-day YYYY-MM-DD> (the S-DEMO day: no default, CLAUDE.md)}
DC=${DC:-docker compose}
[ -f "$DUMP" ] || { echo "demo_reset: no dump at $DUMP"; exit 1; }
DUMP="$(cd "$(dirname "$DUMP")" && pwd)/$(basename "$DUMP")"  # absolute: the cd below must not lose it
cd "$(dirname "$0")/.."
grep -q '^DEMO_AS_OF=..*' .env || echo "demo_reset: WARNING DEMO_AS_OF is not set in .env; replies will use the real date (D-065)"
t0=$(date +%s)

$DC up -d --wait postgres
# read the whole archive before anything is dropped: a truncated or wrong file stops here, the DB untouched
$DC exec -T postgres pg_restore -f /dev/null < "$DUMP" || { echo "demo_reset: $DUMP is not a whole pg_dump -Fc file"; exit 1; }

echo "== 1. stop web, worker"
$DC stop web worker

echo "== 2. recreate the database, restore $DUMP"
# a fresh DB, not pg_restore --clean: --clean leaves tables the dump lacks (a newer migration), and migrate then fails
$DC exec -T postgres psql -U mandi -d postgres -v ON_ERROR_STOP=1 \
  -c "DROP DATABASE IF EXISTS mandi WITH (FORCE)" -c "CREATE DATABASE mandi OWNER mandi"
$DC exec -T postgres pg_restore -U mandi -d mandi --no-owner --exit-on-error < "$DUMP"

echo "== 3. migrate (the dump may predate a migration)"
$DC run --rm migrate

echo "== 4. distance cache, 5. clear per-user tables, 6. coverage check"
$DC exec -T postgres psql -U mandi -d mandi -v ON_ERROR_STOP=1 \
  -c "TRUNCATE wa_user, inbound_event, job, outbound_message CASCADE"  # CASCADE: query_state, patches, answer_shown, clarification, message_log
$DC run --rm --no-deps --entrypoint sh batch -c \
  "python -m mandi.decide.distance load && python -m scripts.check_demo_coverage $DAY"

echo "== 7. start web, worker"
$DC up -d --no-deps web worker

# after web/worker: the market demo never waits on the KB; with the flag off nothing reads it, so it is not loaded
if grep -q '^CROP_QA=1' .env; then
  echo "== 8. crop knowledge base (CROP_QA=1, D-088): the dump has no KB rows"
  $DC run --rm --no-deps --entrypoint python batch -m mandi.kb.load \
    || { echo "demo_reset: KB NOT LOADED; knowledge questions get 'maloomat nahi'. Fix it or set CROP_QA=0 and restart web worker"; exit 1; }
fi

t=$(( $(date +%s) - t0 ))
echo "demo_reset: done in ${t} s (limit 120 s)"
[ "$t" -le 120 ] || { echo "demo_reset: over 2 min"; exit 1; }
