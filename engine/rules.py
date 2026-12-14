"""Pure rule engine: exit-plan state machine. No network, no files.

Encodes RULES.md §1–§6 (ladder, 5x stake-out, 72h no-2x, day-14 expiry,
3 lamps, moonbag trail, CEX exit) as pure functions over a position dict.
The engine (engine.py) supplies prices/observations; tests supply synthetic series.

Position dict (mutated in place by these functions):
    entry_ts, entry_price, chainId, tokenAddress, pairAddress, symbol,
    stake, units (1.0 → 0), stake_remaining, realised, peak_price,
    fired_rungs [labels], stake_out (bool), trail_armed (bool),
    ladder (list of {mult, fraction, label}), moonbag_fraction, trail_stop_pct,
    day_counter, next_rung, events [], lamps {}, entry_snapshot {},
    lp_baseline (prev-cycle liq), liq_entry, top10_entry, dev_baseline, dev_source

All times are epoch SECONDS. All prices USD floats.
"""
import copy

RUNG_LABELS = ["r1-2x", "r2-4x", "r3-10x"]  # position i ↔ ladder[i]; labels by index


def rung_label(i: int) -> str:
    return f"r{i + 1}"


# ------------------------------------------------------------------ construction

def make_position(token: dict, cfg: dict, now: float, source: str, reason: str,
                  gt_info: dict | None = None) -> dict:
    """Build a fresh position from a normalised DS pair + config. Buys £stake at
    token['priceUsd']. Lamp baselines captured here (RULES.md §4)."""
    rules = cfg["rules"]
    lamps_cfg = rules["lamps"]
    stake = float(cfg["play_size"])
    entry_price = float(token["priceUsd"])
    dev_source = "unknown"
    dev_baseline = None
    top10_entry = None
    if gt_info:
        dev_source = "gt-pro"
        dev_baseline = {"developer_address": gt_info.get("developer_address"),
                        "developer_holding_percentage": gt_info.get("developer_holding_percentage")}
        holders = gt_info.get("holders") or {}
        dist = holders.get("distribution_percentage") or {}
        t10 = dist.get("top_10")
        if t10 is not None:
            top10_entry = float(t10)
    ladder = [
        {"mult": float(r["mult"]), "fraction": float(r["fraction"]),
         "label": f"r{i + 1}-at-{r['mult']:g}x"}
        for i, r in enumerate(rules["ladder"])
    ]
    pos = {
        "id": f"{token['chainId']}:{token['tokenAddress']}",
        "entry_ts": now,
        "entry_price": entry_price,
        "chainId": token["chainId"],
        "tokenAddress": token["tokenAddress"],
        "pairAddress": token["pairAddress"],
        "symbol": token.get("symbol"),
        "tokenName": token.get("tokenName"),
        "dexId": token.get("dexId"),
        "url": token.get("url"),
        "stake": stake,
        "units": 1.0,
        "stake_remaining": stake,
        "realised": 0.0,
        "peak_price": entry_price,
        "fired_rungs": [],
        "stake_out": False,
        "trail_armed": False,
        "ladder": ladder,
        "moonbag_fraction": float(rules["moonbag_fraction"]),
        "trail_stop_pct": float(rules["trail_stop_pct"]),
        "stake_out_mult": float(rules["stake_out_mult"]),
        "no_2x_hours": float(rules["no_2x_hours"]),
        "expiry_days": float(rules["expiry_days"]),
        "day_counter": 0.0,
        "next_rung": ladder[0]["label"] if ladder else None,
        "events": [{"ts": now, "type": "entry", "detail": {
            "source": source, "reason": reason, "entry_price": entry_price,
            "stake": stake}}],
        "lamps": {
            "1-dev": {"status": "grey" if dev_source != "gt-pro" else "green",
                      "mode": "LIVE" if dev_source == "gt-pro" else "GREY",
                      "value": dev_baseline, "dev_source": dev_source},
            "2-lp": {"status": "green", "mode": "LIVE",
                     "value": token.get("liquidity_usd"), "prev": None},
            "3-holders": {"status": "green" if top10_entry is not None else "green",
                          "mode": "LIVE" if top10_entry is not None else "APPROX",
                          "value": top10_entry, "entry_value": top10_entry},
        },
        "entry_snapshot": {
            "priceUsd": entry_price,
            "liquidity_usd": token.get("liquidity_usd"),
            "fdv": token.get("fdv"),
            "volume_h24": token.get("volume_h24"),
            "txns_h24_buys": token.get("txns_h24_buys"),
            "txns_h24_sells": token.get("txns_h24_sells"),
            "pairCreatedAt": token.get("pairCreatedAt"),
        },
        "lp_baseline": token.get("liquidity_usd"),  # prev-hour liq for lamp 2
        "liq_entry": token.get("liquidity_usd"),
        "top10_entry": top10_entry,
        "dev_baseline": dev_baseline,
        "dev_source": dev_source,
        "source": source,
        "source_reason": reason,
        "cex_exit_checked": False,  # per-cycle flag set by engine
    }
    return pos


def next_rung_label(pos: dict):
    """Label of the next unfired rung (lowest mult not yet fired), else 'moonbag'."""
    for r in pos["ladder"]:
        if r["label"] not in pos["fired_rungs"]:
            return r["label"]
    return "moonbag"


# ------------------------------------------------------------------- per-cycle

def update_price(pos: dict, price: float, now: float) -> list:
    """Update peak + day counter. Returns list of event dicts (rung fires etc.).

    Fires every rung whose multiple the price has reached, ascending (gap-safe).
    Arming the moonbag trail happens when the 10x (last) rung fires.
    """
    events = []
    if price > pos["peak_price"]:
        pos["peak_price"] = price
    pos["day_counter"] = (now - pos["entry_ts"]) / 86400.0
    mult = price / pos["entry_price"] if pos["entry_price"] else 0.0
    for i, r in enumerate(pos["ladder"]):
        if r["label"] in pos["fired_rungs"]:
            continue
        if mult >= r["mult"]:
            fired = fire_rung(pos, r, price, now)
            events.append(fired)
    pos["next_rung"] = next_rung_label(pos)
    return events


def fire_rung(pos: dict, rung: dict, price: float, now: float) -> dict:
    """Sell `fraction` of the stake at `rung.mult`. realised += fraction*stake*(mult-1)."""
    frac = float(rung["fraction"])
    proceeds_gain = frac * pos["stake"] * (rung["mult"] - 1.0)
    pos["realised"] += proceeds_gain
    pos["units"] = round(pos["units"] - frac, 10)
    pos["stake_remaining"] = round(pos["stake_remaining"] - frac * pos["stake"], 10)
    pos["fired_rungs"].append(rung["label"])
    ev = {"ts": now, "type": "rung", "rung": rung["label"], "mult": rung["mult"],
          "fraction": frac, "price": price, "gain": proceeds_gain}
    pos["events"].append(ev)
    # Moonbag trail arms when the LAST ladder rung fires (RULES.md §1).
    if rung is pos["ladder"][-1] and not pos["trail_armed"]:
        pos["trail_armed"] = True
        pos["events"].append({"ts": now, "type": "trail-armed",
                              "detail": {"trail_stop_pct": pos["trail_stop_pct"],
                                         "peak": pos["peak_price"]}})
    return ev


def check_stake_out(pos: dict, price: float, now: float) -> dict | None:
    """5x stake-out (RULES.md §2): bookkeeping event, once. Cost basis → 0."""
    if pos["stake_out"]:
        return None
    if pos["entry_price"] and price / pos["entry_price"] >= pos["stake_out_mult"]:
        pos["stake_out"] = True
        pulled = pos["stake_remaining"]  # whatever is left is the stake being pulled
        pos["stake_remaining"] = 0.0
        ev = {"ts": now, "type": "stake-out", "mult": pos["stake_out_mult"],
              "price": price, "stake_pulled": pulled}
        pos["events"].append(ev)
        return ev
    return None


def check_trail_stop(pos: dict, price: float, now: float) -> dict | None:
    """Moonbag trailing stop: only when armed. close if price <= peak*(1-trail%)."""
    if not pos["trail_armed"]:
        return None
    floor = pos["peak_price"] * (1.0 - pos["trail_stop_pct"])
    if price <= floor:
        return {"ts": now, "type": "trail-stop", "price": price,
                "peak": pos["peak_price"], "floor": floor}
    return None


def check_time_rules(pos: dict, now: float) -> dict | None:
    """72h no-2x rule then day-14 expiry (RULES.md §3). Returns close-reason dict."""
    age_h = (now - pos["entry_ts"]) / 3600.0
    if age_h > pos["no_2x_hours"] and not pos["fired_rungs"]:
        return {"ts": now, "reason": "72h-no-2x"}
    if (now - pos["entry_ts"]) / 86400.0 > pos["expiry_days"]:
        return {"ts": now, "reason": "day-14-expiry"}
    return None


def check_lamps(pos: dict, obs: dict, now: float, cfg: dict,
                suppress_lamp3: bool = False) -> list:
    """Evaluate all 3 lamps against this cycle's observations.

    obs = {
      'liquidity_usd': float|None,           # current DS liq
      'txns_h24_buys': int|None, 'txns_h24_sells': int|None,
      'gt_info': dict|None,                  # CG Pro /info attrs (or None)
    }
    Returns list of red-lamp close-reason dicts (first red wins downstream,
    but ALL reds are recorded on the lamp state).
    """
    lamps_cfg = cfg["rules"]["lamps"]
    reds = []

    # ---- Lamp 1: dev movement (GT Pro). Keyless → grey/unknown.
    lamp1 = pos["lamps"]["1-dev"]
    if obs.get("gt_info") is not None:
        info = obs["gt_info"]
        dev_addr = info.get("developer_address")
        dev_pct = info.get("developer_holding_percentage")
        dev_pct_f = float(dev_pct) if dev_pct is not None else None
        base = pos.get("dev_baseline")
        lamp1["mode"] = "LIVE"
        lamp1["value"] = {"developer_address": dev_addr,
                          "developer_holding_percentage": dev_pct}
        if not base or not base.get("developer_address"):
            # First LIVE read → capture baseline, green.
            pos["dev_baseline"] = lamp1["value"]
            pos["top10_dev_resolved"] = True
            lamp1["status"] = "green"
        else:
            moved = False
            if dev_addr and base.get("developer_address") and dev_addr != base["developer_address"]:
                moved = True  # creator rotated
            if dev_pct_f is not None and base.get("developer_holding_percentage") is not None:
                try:
                    if dev_pct_f < float(base["developer_holding_percentage"]):
                        moved = True  # dev selling
                except (TypeError, ValueError):
                    pass
            lamp1["status"] = "red" if moved else "green"
            if moved:
                reds.append({"ts": now, "reason": "lamp-1"})
    # else: stays grey.

    # ---- Lamp 2: LP drain ≥20% vs previous hourly snapshot.
    lamp2 = pos["lamps"]["2-lp"]
    liq_now = obs.get("liquidity_usd")
    liq_prev = pos.get("lp_baseline")
    lamp2["value"] = liq_now
    lamp2["prev"] = liq_prev
    if liq_now is not None and liq_prev:
        delta = (liq_now - liq_prev) / liq_prev
        lamp2["delta"] = delta
        if delta <= float(lamps_cfg["lp_drain_pct"]):
            lamp2["status"] = "red"
            reds.append({"ts": now, "reason": "lamp-2"})
        else:
            lamp2["status"] = "green"
    # Roll the baseline forward AFTER the check (hourly snapshot semantics).
    if liq_now is not None:
        pos["lp_baseline"] = liq_now

    # ---- Lamp 3: holder concentration. LIVE via GT Pro top_10; APPROX keyless.
    lamp3 = pos["lamps"]["3-holders"]
    t10_now = None
    if obs.get("gt_info") is not None:
        dist = ((obs["gt_info"].get("holders") or {}).get("distribution_percentage") or {})
        t10_now = dist.get("top_10")
    if t10_now is not None:
        t10_f = float(t10_now)
        lamp3["mode"] = "LIVE"
        lamp3["value"] = t10_f
        base = pos.get("top10_entry")
        if base is not None:
            rise = t10_f - float(base)  # percentage points
            lamp3["rise_pts"] = rise
            if rise >= float(lamps_cfg["top10_rise_pts"]):
                lamp3["status"] = "red"
                reds.append({"ts": now, "reason": "lamp-3"})
            else:
                lamp3["status"] = "green"
        else:
            # First LIVE read → capture baseline.
            pos["top10_entry"] = t10_f
            lamp3["entry_value"] = t10_f
            lamp3["status"] = "green"
    elif suppress_lamp3:
        # Entry cycle (engine flag): the APPROX inputs ARE the entry baseline —
        # capture, don't judge. First real evaluation is the NEXT cycle.
        lamp3["mode"] = "APPROX"
        lamp3["status"] = "green"
        lamp3["approx"] = {"note": "entry-cycle baseline, not judged"}
    else:
        # APPROX: sell imbalance OR liq shrink vs ENTRY snapshot.
        lamp3["mode"] = "APPROX"
        buys = obs.get("txns_h24_buys")
        sells = obs.get("txns_h24_sells")
        imb_ratio = None
        if buys is not None and sells is not None:
            imb_ratio = (sells / buys) if buys else (999.0 if sells else 0.0)
        liq_entry = pos.get("liq_entry")
        shrink = None
        if liq_now is not None and liq_entry:
            shrink = (liq_now - liq_entry) / liq_entry
        lamp3["approx"] = {"sell_imbalance": imb_ratio, "liq_shrink_vs_entry": shrink}
        red = False
        if imb_ratio is not None and imb_ratio >= float(lamps_cfg["approx_sell_imbalance"]):
            red = True
        if shrink is not None and shrink <= float(lamps_cfg["approx_liq_shrink_pct"]):
            red = True
        if red:
            lamp3["status"] = "red"
            reds.append({"ts": now, "reason": "lamp-3"})
        else:
            lamp3["status"] = "green"
    return reds


# ------------------------------------------------------------------- closing

def close_position(pos: dict, price: float, reason: str, now: float,
                   cfg: dict) -> dict:
    """Close a position at `price`. Returns the HISTORY record including
    plan_result and hold_result (would-have-held comparison, RULES.md §8)."""
    cost = float(cfg["play_size"])
    close_mult = price / pos["entry_price"] if pos["entry_price"] else 0.0
    residual_value = pos["units"] * pos["stake"] * close_mult
    plan_pnl = pos["realised"] + residual_value - cost
    # Would-have-held: same entry, no ladder/stake-out/lamp; 1.0 unit throughout.
    hold_value = 1.0 * cost * close_mult
    hold_pnl = hold_value - cost
    rec = dict(pos)  # shallow copy of position state
    rec["close_ts"] = now
    rec["close_price"] = price
    rec["close_reason"] = reason
    rec["close_mult"] = close_mult
    rec["residual_value"] = residual_value
    rec["plan_result"] = {
        "realised": round(pos["realised"], 6),
        "residual_value": round(residual_value, 6),
        "cost": cost,
        "pnl": round(plan_pnl, 6),
        "multiple": round(close_mult, 6),
        "stake_out": pos["stake_out"],
        "rungs_fired": list(pos["fired_rungs"]),
        "win": plan_pnl > 0,
    }
    rec["hold_result"] = {
        "hold_value": round(hold_value, 6),
        "cost": cost,
        "pnl": round(hold_pnl, 6),
        "multiple": round(close_mult, 6),
        "win": hold_pnl > 0,
    }
    rec["events"].append({"ts": now, "type": "close", "reason": reason, "price": price})
    # Strip volatile per-cycle keys the frontend doesn't need in history.
    rec.pop("cex_exit_checked", None)
    return rec


def bankroll(cfg: dict, realised_total: float, live_positions: list) -> float:
    """bankroll = start + Σrealised − Σstake_remaining(live). RULES.md §8."""
    open_cost = sum(p["stake_remaining"] for p in live_positions)
    return float(cfg["bankroll_start"]) + realised_total - open_cost


def evaluate_position(pos: dict, obs: dict, now: float, cfg: dict,
                      cex_evidence: dict | None = None,
                      suppress_lamp3: bool = False) -> dict:
    """Full per-cycle evaluation for ONE position (RULES.md §6 check order).

    obs = {'price': float|None, 'liquidity_usd': ..., 'txns_h24_buys': ...,
           'txns_h24_sells': ..., 'gt_info': dict|None}
    cex_evidence = normalised DS pair from the CEX heuristic search, or None.

    Returns {"position": pos (mutated, live), "closed": history-record|None,
             "actions": [str], "events": [dict]}.
    """
    actions = []
    events_before = len(pos["events"])
    price = obs.get("price")
    if price is None or price <= 0:
        actions.append("no-price (skipped)")
        return {"position": pos, "closed": None, "actions": actions, "events": []}

    # 2. peak + day counter + rungs
    rung_events = update_price(pos, price, now)
    for ev in rung_events:
        actions.append(f"rung {ev['rung']} fired @ {price:g} ({ev['mult']:g}x)")
    pos["next_rung"] = next_rung_label(pos)

    close_reason = None

    # 3. stake-out 5x (bookkeeping — never closes)
    so = check_stake_out(pos, price, now)
    if so:
        actions.append(f"stake-out @ {price:g} (5x touched, cost basis -> 0)")

    # 5. trail stop
    if close_reason is None:
        ts_ev = check_trail_stop(pos, price, now)
        if ts_ev:
            close_reason = {"ts": now, "reason": "trail-stop"}
            actions.append(f"trail-stop close @ {price:g} (peak {ts_ev['peak']:g}, floor {ts_ev['floor']:g})")

    # 6/7. time rules
    if close_reason is None:
        tr = check_time_rules(pos, now)
        if tr:
            close_reason = tr
            actions.append(f"time close: {tr['reason']}")

    # 8. lamps
    lamp_reds = check_lamps(pos, obs, now, cfg, suppress_lamp3=suppress_lamp3)
    for r in lamp_reds:
        if r["reason"] not in [a for a in actions if a.startswith("lamp close")]:
            pass
    if lamp_reds and close_reason is None:
        close_reason = lamp_reds[0]
        actions.append(f"lamp close: {close_reason['reason']}")
    elif lamp_reds:
        actions.append(f"lamp(s) red ({', '.join(r['reason'] for r in lamp_reds)}) but earlier close wins")

    # 9. CEX listing exit (best-effort; engine supplies evidence)
    if close_reason is None and cex_evidence:
        close_reason = {"ts": now, "reason": "cex-listing"}
        actions.append(f"cex-listing close @ {price:g} (evidence: {cex_evidence.get('dexId')}/{cex_evidence.get('quoteSymbol')})")

    events = pos["events"][events_before:]

    if close_reason:
        rec = close_position(pos, price, close_reason["reason"], now, cfg)
        return {"position": pos, "closed": rec, "actions": actions, "events": events}
    if not actions:
        mult = price / pos["entry_price"] if pos["entry_price"] else 0.0
        actions.append(f"no action ({mult:.2f}x, next rung: {pos['next_rung']})")
    return {"position": pos, "closed": None, "actions": actions, "events": events}