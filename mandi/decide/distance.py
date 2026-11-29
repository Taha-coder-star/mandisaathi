"""Road distance cache for F2 (task 11.3, file 03 §2/§3, RFC §6, D-055): table `distance`, OSRM on a miss.

Lookup is DB first; missing (origin, mandi) pairs come from one OSRM /table call and are upserted. If OSRM fails the
missing mandis are simply not candidates this turn and nothing is cached (haversine is never a fallback). A farmer pin
is rounded to 2 dp (~1 km) before it is used as a key or sent to OSRM, so the exact pin never leaves the server.
Road data (c) OpenStreetMap contributors, ODbL; routed by OSRM.

CLI:  python -m mandi.decide.distance seed   # OSRM for the seed origins x covered mandis -> DB + data/distance_cache.csv
      python -m mandi.decide.distance load   # data/distance_cache.csv -> DB (no network; demo reset, E5, CI)
"""
import csv
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

import psycopg

SEED_ORIGINS = ("OKARA", "SAHIWAL", "KASUR", "LAHORE")  # file 11 task 11.3, S-DEMO origins
CACHE_CSV = Path(__file__).resolve().parents[2] / "data" / "distance_cache.csv"
ATTRIBUTION = "# Road distances (c) OpenStreetMap contributors, ODbL 1.0; routed by OSRM (router.project-osrm.org)."
TIMEOUT_S = 4  # runs inside the 8 s / 12 s turn budget


def pin_key(lat: float, lon: float) -> tuple[str, float, float]:
    """(origin_key, lat, lon) rounded to ~1 km; use the rounded point for routing too."""
    lat, lon = round(lat, 2), round(lon, 2)
    return f"PIN:{lat:.2f},{lon:.2f}", lat, lon


def osrm_table(origin: tuple[float, float], dests: list[tuple[float, float]]) -> list[tuple[float, float] | None]:
    """One OSRM table call; (lat, lon) in, [(road_km, drive_min) or None per dest] out. Raises on network errors."""
    base = os.environ.get("OSRM_URL", "https://router.project-osrm.org")
    pts = ";".join(f"{lon},{lat}" for lat, lon in [origin, *dests])
    req = urllib.request.Request(f"{base}/table/v1/driving/{pts}?sources=0&annotations=distance,duration",
                                 headers={"User-Agent": "mandisaathi-f2/0.1"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
        body = json.load(r)
    if body.get("code") != "Ok":
        raise ValueError(f"OSRM: {body.get('code')}")
    dist, dur = body["distances"][0][1:], body["durations"][0][1:]
    return [None if d is None else (d / 1000, (t or 0) / 60) for d, t in zip(dist, dur, strict=True)]


def _upsert(conn, rows) -> None:
    conn.cursor().executemany(
        "INSERT INTO distance (origin_key, mandi_id, road_km, drive_min) VALUES (%s, %s, %s, %s)"
        " ON CONFLICT (origin_key, mandi_id) DO UPDATE SET road_km = EXCLUDED.road_km,"
        " drive_min = EXCLUDED.drive_min, computed_at = now()", rows)


def road_km(conn, origin_key: str, origin: tuple[float, float], mandi_ids: list[str], fetch=osrm_table) -> dict[str, float]:
    """mandi_id -> road km from the origin, for every mandi we can get a distance for."""
    got = dict(conn.execute("SELECT mandi_id, road_km FROM distance WHERE origin_key = %s AND mandi_id = ANY(%s)",
                            (origin_key, list(mandi_ids))).fetchall())
    missing = [m for m in mandi_ids if m not in got]
    if missing:
        coords = dict((m, (la, lo)) for m, la, lo in conn.execute(
            "SELECT mandi_id, lat, lon FROM mandi WHERE mandi_id = ANY(%s)", (missing,)).fetchall())
        missing = [m for m in missing if m in coords]
        try:
            res = fetch(origin, [coords[m] for m in missing]) if missing else []
        except (OSError, ValueError, KeyError) as e:
            print(f"distance: OSRM failed for {origin_key}: {e}", file=sys.stderr)
            res = []
        new = [(origin_key, m, r[0], r[1]) for m, r in zip(missing, res, strict=False) if r is not None]
        _upsert(conn, new)
        got.update((m, km) for _, m, km, _ in new)
    return {m: float(km) for m, km in got.items()}


def candidates(conn, crop_id: str, origin_key: str, origin: tuple[float, float], fetch=osrm_table) -> dict[str, float]:
    """Coverage-eligible mandis for the crop with their road km (the 150 km radius is applied by f2.where_to_sell)."""
    ids = [m for (m,) in conn.execute("SELECT mandi_id FROM series_coverage WHERE crop_id = %s AND eligible_f1"
                                      " ORDER BY mandi_id", (crop_id,)).fetchall()]
    return road_km(conn, origin_key, origin, ids, fetch) if ids else {}


def seed(conn, fetch=osrm_table, path: Path = CACHE_CSV) -> int:
    mandis = [m for (m,) in conn.execute("SELECT mandi_id FROM mandi WHERE covered ORDER BY mandi_id").fetchall()]
    for i, o in enumerate(SEED_ORIGINS):
        if i and fetch is osrm_table:
            time.sleep(1.1)  # public OSRM demo server: at most 1 request per second
        lat, lon = conn.execute("SELECT lat, lon FROM place WHERE place_id = %s", (o,)).fetchone()
        road_km(conn, o, (lat, lon), mandis, fetch)
    rows = conn.execute("SELECT origin_key, mandi_id, round(road_km, 1), round(drive_min, 1) FROM distance"
                        " WHERE origin_key = ANY(%s) ORDER BY 1, 2", (list(SEED_ORIGINS),)).fetchall()
    with path.open("w", newline="", encoding="utf-8") as f:
        f.write(ATTRIBUTION + "\n")
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["origin_key", "mandi_id", "road_km", "drive_min"])
        w.writerows(rows)
    return len(rows)


def load(conn, path: Path = CACHE_CSV) -> int:
    with path.open(encoding="utf-8") as f:
        rows = [(r["origin_key"], r["mandi_id"], float(r["road_km"]), float(r["drive_min"]) if r["drive_min"] else None)
                for r in csv.DictReader(line for line in f if not line.startswith("#"))]
    _upsert(conn, rows)
    return len(rows)


def main() -> int:
    if sys.argv[1:] not in (["seed"], ["load"]):
        print(__doc__)
        return 2
    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as conn:
        n = (seed if sys.argv[1] == "seed" else load)(conn)
    print(f"distance {sys.argv[1]}: {n} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
