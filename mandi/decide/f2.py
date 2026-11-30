"""F2 where-to-sell engine v0 (task 11.3, file 04 §3.2, RFC §6, D-055). Deterministic, no LLM.

Net(m) = Q*P(m, t+l)*(1 - c) - T(km, Q) - fees*Q - Q*P*spoilage*l   (Q in 100 kg, P = forecast on the arrival day)
Risk rule (ps_v1 f2.risk_rule): a mandi other than the nearest is advised only if its net with its P10 still beats the
nearest's net with its P50; otherwise the nearest is on top ('Nazdeeki mandi theek hai'). Constants = ps_v1 f2
(tests/test_ps_v1.py keeps them equal). Output = the dict app.render.where_to_sell takes.
"""
import math

RADIUS_KM = 150
DELAY_OVER_KM, DELAY_DAYS = 80, 1
COMMISSION = 0.06
SPOILAGE_PER_DAY = {"TOMATO": 0.04, "ONION": 0.01, "POTATO": 0.01, "WHEAT": 0.0}
FEES_PKR_PER_100KG = 50
VEHICLES = (("pickup", 25, 90), ("mazda", 125, 160), ("truck", 375, 260))  # (name, max_mann, PKR per road km)
TOP_N = 3
MANN_KG = 40


def delay_days(km: float) -> int:
    return DELAY_DAYS if km > DELAY_OVER_KM else 0


def transport(km: float, mann: float, scale: float = 1.0) -> float:
    """Smallest vehicle that carries the load; above the largest, ceil(Q / max) trucks (D-055)."""
    for _, cap, rate in VEHICLES:
        if mann <= cap:
            return km * rate * scale
    _, cap, rate = VEHICLES[-1]
    return math.ceil(mann / cap) * km * rate * scale


def net(crop_id: str, price: float, km: float, mann: float, commission: float = COMMISSION,
        transport_scale: float = 1.0, spoilage_scale: float = 1.0) -> float:
    """Rupees for the whole load at one mandi; price in PKR/100 kg on the arrival day."""
    q = mann * MANN_KG / 100
    spoil = SPOILAGE_PER_DAY[crop_id] * spoilage_scale * delay_days(km)
    return (q * price * (1 - commission) - transport(km, mann, transport_scale) - FEES_PKR_PER_100KG * q
            - q * price * spoil)


def detail(crop_id: str, origin_id: str, mandi_id: str, mann: float, km: float, forecast: tuple, run_id: str | None = None,
           *, commission: float = COMMISSION, transport_scale: float = 1.0, spoilage_scale: float = 1.0) -> dict | None:
    """One mandi's take-home breakdown ("2 number wali ki tafseel", D-045; 14.2, D-064): the terms of `net` at P50 in
    rupees, each rounded; `net` is round(net(...)), the same figure as the F2 list line. forecast = (p10, p50, p90)
    PKR/100 kg for the arrival day. None beyond RADIUS_KM (not a candidate)."""
    km = float(km)
    if km > RADIUS_KM:
        return None
    p10, p50, p90 = (float(v) for v in forecast)
    q = mann * MANN_KG / 100
    gross = q * p50
    c = commission * 100
    return {"crop_id": crop_id, "origin_id": origin_id, "mandi_id": mandi_id, "quantity_mann": mann, "km": round(km),
            "p10": p10, "p50": p50, "p90": p90, "gross": round(gross), "commission": round(gross * commission),
            "transport": round(transport(km, mann, transport_scale)), "fees": round(FEES_PKR_PER_100KG * q),
            "spoilage": round(gross * SPOILAGE_PER_DAY[crop_id] * spoilage_scale * delay_days(km)),
            "net": round(net(crop_id, p50, km, mann, commission, transport_scale, spoilage_scale)),
            "commission_pct": int(c) if c == int(c) else c, "run_id": run_id}


def where_to_sell(crop_id: str, origin_id: str, mann: float, road_km: dict[str, float],
                  forecasts: dict[tuple[str, int], tuple], run_id: str | None = None, *,
                  commission: float = COMMISSION, transport_scale: float = 1.0, spoilage_scale: float = 1.0) -> dict | None:
    """road_km: mandi_id -> road km from the origin (coverage-eligible mandis only).
    forecasts: (mandi_id, delay_days) -> (p10, p50, p90) PKR/100 kg for the arrival day (sell day + delay).
    A mandi beyond RADIUS_KM or with no forecast for its arrival day is not a candidate. None = no candidate."""
    kw = {"commission": commission, "transport_scale": transport_scale, "spoilage_scale": spoilage_scale}
    rows = []
    for m, km in road_km.items():
        km = float(km)
        f = forecasts.get((m, delay_days(km)))
        if km > RADIUS_KM or f is None:
            continue
        p10, p50, p90 = (float(v) for v in f)  # numeric columns arrive as Decimal
        rows.append({"mandi_id": m, "km": km, "p10": p10, "p50": p50, "p90": p90,
                     "net": net(crop_id, p50, km, mann, **kw), "net_p10": net(crop_id, p10, km, mann, **kw)})
    if not rows:
        return None
    near = min(rows, key=lambda r: (r["km"], r["mandi_id"]))
    passing = [r for r in rows if r is not near and r["net_p10"] > near["net"]]
    top = max(passing, key=lambda r: r["net"]) if passing else near
    rest = sorted((r for r in rows if r is not top), key=lambda r: (-r["net"], r["km"]))
    shown = [top, *rest][:TOP_N]
    for r in shown:
        r["gain_vs_nearest"] = round(r["net"] - near["net"])  # at P50 for every row
        r["net"], r["net_p10"] = round(r["net"]), round(r["net_p10"])
    c = commission * 100
    return {"crop_id": crop_id, "origin_id": origin_id, "quantity_mann": mann, "nearest_id": near["mandi_id"],
            "transport_per_mann": round(transport(top["km"], mann, transport_scale) / mann), "km": round(top["km"]),
            "commission_pct": int(c) if c == int(c) else c, "rows": shown, "run_id": run_id}
