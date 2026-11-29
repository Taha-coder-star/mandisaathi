#!/bin/sh
# Task 1.4 DONE check: all 3 roles start from the same image. Used by CI; runs locally in Git Bash too.
set -eu
IMG=${1:-mandisaathi}
trap 'docker rm -f smoke-web smoke-worker >/dev/null 2>&1 || true' EXIT

echo "== batch"
docker run --rm "$IMG" python -m mandi.batch

echo "== gazetteer in image"
docker run --rm "$IMG" python -c "from mandi.gazetteer import read, rows; rows(read())"
docker run --rm "$IMG" python -c "import datetime; from mandi.price import is_trading_day; assert not is_trading_day(datetime.date(2026, 11, 9))"  # spec.yaml calendar (8.2)
docker run --rm "$IMG" python -c "from mandi.decide.distance import CACHE_CSV; assert CACHE_CSV.is_file()"  # F2 distance snapshot (11.3)
docker run --rm "$IMG" python -c "from mandi import batch; from mandi.models.f1_lgbm import LGBMQuantile as M; M.loads(batch.MODEL_FILE.read_text()); from scripts.make_synthetic import day_rows"  # 12.1: model + feed

echo "== web"
docker run -d --name smoke-web -p 8000:8000 "$IMG" >/dev/null
# No Postgres here, so /health answers 503 (db down); any 200/503 proves the web role is serving.
ok=
for _ in $(seq 20); do
  code=$(curl -s -o /dev/null -w '%{http_code}' localhost:8000/health || true)
  case $code in 200|503) ok=1; break ;; esac
  sleep 1
done
[ -n "$ok" ] || { docker logs smoke-web; echo "web: /health never answered"; exit 1; }
echo "/health -> $code"
echo

echo "== worker"
docker run -d --name smoke-worker "$IMG" python -m app.worker >/dev/null
sleep 5
docker logs smoke-worker | grep -q "worker ready" || { docker logs smoke-worker; echo "worker: no ready line"; exit 1; }
[ "$(docker inspect -f '{{.State.Running}}' smoke-worker)" = true ] || { echo "worker: exited"; exit 1; }

echo "all 3 roles OK from image $IMG"
