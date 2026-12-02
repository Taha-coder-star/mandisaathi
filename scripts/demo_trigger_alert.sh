#!/bin/sh
# Task 16.1 (D-072): scenario 4's operator step, "the next-day row crosses the number" (file 10 sc. 4).
#   VM:     sudo sh scripts/demo_trigger_alert.sh <S-DEMO day YYYY-MM-DD> [threshold Rs fi mann, default 5500]
#   laptop: DC="docker compose -p <name>" sh scripts/demo_trigger_alert.sh <day>
# Loads one Lahore tomato row for the DEMO_AS_OF day (ingest → QC → alerts.evaluate); the running worker sends the alert.
# Run it again the same day: no second alert. Afterwards the row is the current Lahore tomato rate, so run demo_reset.sh
# (fresh restore, removes it) before rehearsing other scenarios again.
set -eu
DAY=${1:?usage: demo_trigger_alert.sh <S-DEMO day YYYY-MM-DD> [threshold] (the S-DEMO day: no default, CLAUDE.md)}
DC=${DC:-docker compose}
cd "$(dirname "$0")/.."
grep -q '^DEMO_AS_OF=..*' .env || { echo "demo_trigger_alert: DEMO_AS_OF is not set in .env (S-DEMO only)"; exit 1; }
set -- --day "$DAY" ${2:+--threshold "$2"}
$DC run --rm --no-deps --entrypoint python batch -m scripts.demo_trigger_alert "$@"
