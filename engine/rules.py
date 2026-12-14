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


# ================================================================== SCALP MODE
# SCALP MODE (Rung 1) — pure functions, no network/files. Engine supplies prices;
# tests supply synthetic series. Math documented in docs/SCALP_DESIGN.md.
#
# Position dict (scalp) carries, in addition to the shared fields above:
#   mode, stake_net (£ all-in incl entry cost), series {price[], vol[], buys[],
#   sells[], ts[]}, trail_armed, entry_cost_model, last_decision.


def _clip(x, lo=-1.0, hi=1.0):
    return max(lo, min(hi, x))


def scalp_play_size(cfg: dict) -> float:
    return float(cfg.get("scalp", {}).get("play_size", cfg.get("play_size", 25.0)))


def scalp_cost_breakdown(cfg: dict) -> dict:
    """One round-trip cost model at stake S (default: scalp play size).

    round_trip = (fee% + slip%) × S × 2 legs + tip £ × 2 legs.
    The % legs apply on BOTH entry and exit against the stake.
    """
    sc = cfg.get("scalp", {})
    c = sc.get("costs", {})
    s = scalp_play_size(cfg)
    fee = float(c.get("dex_fee_pct_per_leg", 0.003))
    slip = float(c.get("slippage_pct_per_leg", 0.005))
    tip = float(c.get("tip_gbp_per_leg", 0.30))
    pct_per_leg = (fee + slip) * s
    legs = 2
    total = pct_per_leg * legs + tip * legs
    return {
        "stake": round(s, 2),
        "fee_per_leg": round(s * fee, 6),
        "slippage_per_leg": round(s * slip, 6),
        "tip_per_leg": round(tip, 6),
        "legs": legs,
        "fee_pct_total": round(fee * legs, 6),
        "slippage_pct_total": round(slip * legs, 6),
        "pct_cost_total": round(pct_per_leg * legs, 6),
        "tip_total": round(tip * legs, 6),
        "round_trip_total": round(total, 6),
        "round_trip_pct_of_stake": round(total / s, 6) if s else 0.0,
    }


def make_scalp_position(token: dict, cfg: dict, now: float, source: str,
                        reason: str, gt_info: dict | None = None) -> dict:
    """Build a fresh scalp position. Buys £play_size at token['priceUsd'];
    entry cost model applied immediately (stake_net = stake + round-trip cost)."""
    sc = cfg["scalp"]
    base = make_position(token, cfg, now, source=source, reason=reason,
                         gt_info=gt_info)  # shared shape; ladder fields ride along unused
    entry_cost = scalp_cost_breakdown(cfg)
    pos = {
        "id": base["id"],
        "entry_ts": now,
        "entry_price": base["entry_price"],
        "chainId": token["chainId"],
        "tokenAddress": token["tokenAddress"],
        "pairAddress": token["pairAddress"],
        "symbol": token.get("symbol"),
        "tokenName": token.get("tokenName"),
        "dexId": token.get("dexId"),
        "url": token.get("url"),
        "mode": "scalp",
        "stake": float(sc["play_size"]),
        "stake_net": round(float(sc["play_size"]) + entry_cost["round_trip_total"], 6),
        "stake_remaining": round(float(sc["play_size"]) + entry_cost["round_trip_total"], 6),
        "realised": 0.0,
        "units": 1.0,
        "peak_price": base["entry_price"],
        "trail_armed": False,
        "series": {"price": [base["entry_price"]],
                   "vol": [], "buys": [], "sells": [], "ts": [now]},
        "entry_cost_model": entry_cost,
        "cost_paid": entry_cost["round_trip_total"],
        "last_decision": {"ts": now, "action": "hold", "gain": 0.0,
                          "reasoning": "entered; exit engine warms up", "signals": {}},
        "events": [{"ts": now, "type": "entry", "detail": {
            "source": source, "reason": reason, "entry_price": base["entry_price"],
            "stake": float(sc["play_size"]), "cost_model": entry_cost}}],
        "entry_snapshot": base["entry_snapshot"],
        "lp_baseline": token.get("liquidity_usd"),
        "liq_entry": token.get("liquidity_usd"),
        "top10_entry": base["top10_entry"],
        "dev_baseline": base["dev_baseline"],
        "dev_source": base["dev_source"],
        "lamps": base["lamps"],
        "source": source,
        "source_reason": reason,
        "cex_exit_checked": False,
    }
    return pos


def scalp_push_metrics(pos: dict, obs: dict, now: float, cfg: dict) -> dict:
    """Append this cycle's price/volume/txns observation to the position's
    metric series (bounded by scalp.history_len). Called EVERY eval, even
    no-price ones (price point skipped; ts/vol still pushed when known)."""
    sc = cfg["scalp"]
    n = int(sc.get("history_len", 20))
    s = pos["series"]
    price = obs.get("price")
    if price is not None and price > 0:
        if price > pos["peak_price"]:
            pos["peak_price"] = price
        s["price"].append(price)
        if len(s["price"]) > n:
            del s["price"][:-n]
        s["ts"].append(now)
        s["vol"].append(obs.get("volume_h1"))
        s["buys"].append(obs.get("txns_h1_buys"))
        s["sells"].append(obs.get("txns_h1_sells"))
        for k in ("vol", "buys", "sells", "ts"):
            if len(s[k]) > n:
                del s[k][:-n]
    return s["price"][-1] if s["price"] else None


def scalp_signals(pos: dict, now: float, cfg: dict) -> dict:
    """Compute the raw dynamic-exit signals from the accumulated series.

    All signals are normalised toward [−1, +1] (age toward [−1, 0]) unless
    noted. Returns the signals dict (also embedded in the decision).
    """
    sc = cfg["scalp"]
    norms = sc["norms"]
    k = max(1, int(sc.get("evals_per_signal", 2)))
    s = pos["series"]
    prices = s["price"]
    cur = prices[-1] if prices else None
    entry = pos["entry_price"]
    gain = (cur / entry - 1.0) if cur and entry else 0.0
    # rate-of-rise: % move over the LAST `k` steps (the fast window). The
    # window is capped at the available points so it always reflects the most
    # recent price action (entry→first-eval anchors are excluded once the
    # series is longer than the window). Works from the 2nd eval on.
    ror = None
    if len(prices) >= 2:
        span = min(k + 1, len(prices))  # k steps back needs k+1 points
        base_i = -span
        if prices[base_i]:
            ror = cur / prices[base_i] - 1.0
    # volatility: ATR-like — mean abs % step over the whole series (needs ≥3 pts).
    atr = None
    if len(prices) >= 3:
        steps = [abs(prices[i] / prices[i - 1] - 1.0) for i in range(1, len(prices))
                 if prices[i - 1]]
        if steps:
            atr = sum(steps) / len(steps)
    # pressure: buy/sell txns ratio over the same fast window.
    buys = [b for b in s["buys"][-k:] if b is not None]
    sells = [x for x in s["sells"][-k:] if x is not None]
    pressure_ratio = None
    if buys and sells:
        pressure_ratio = sum(buys) / float(sum(sells))
    # volume trend: last h1 volume vs mean of the prior evals (all but the
    # newest), so a flat series reads 0 and a genuine ramp reads positive.
    vol_trend = None
    vols = [v for v in s["vol"] if v is not None]
    if len(vols) >= 3:
        prior = vols[:-1]
        mean_prior = sum(prior) / len(prior)
        if mean_prior > 0:
            vol_trend = vols[-1] / mean_prior - 1.0
    # distance from recent peak (fraction below peak, 0..1). When the position
    # is AT its peak (dist ≈ 0) the signal is neutral 0 — not an automatic −1
    # (that would punish every riding position for being at the highs).
    peak = pos["peak_price"]
    dist = (peak - cur) / peak if (cur and peak and peak > 0) else 0.0
    # age of the move (minutes since entry).
    age_min = max(0.0, (now - pos["entry_ts"]) / 60.0)
    # normalise.
    mom = _clip(ror / float(norms["momentum"])) if ror is not None else 0.0
    if pressure_ratio is not None:
        skew = (pressure_ratio - 1.0) / max(1e-9, float(norms["pressure"]))
        pres = _clip(skew)
    else:
        pres = 0.0
    dp = _clip(dist / float(norms["dist_from_peak"]))
    dist_sig = 0.0 if dist <= 1e-9 else -dp  # at peak → 0; below peak → −1
    vt = _clip(vol_trend / float(norms["volume_trend"])) if vol_trend is not None else 0.0
    age_sig = -_clip(age_min / float(norms["age_minutes"]), 0.0, 1.0)
    return {
        "ror": ror, "atr": atr, "pressure_ratio": pressure_ratio,
        "vol_trend": vol_trend, "dist_from_peak": dist, "age_min": age_min,
        "gain": gain, "peak": peak,
        "signals": {"momentum": round(mom, 4), "pressure": round(pres, 4),
                    "dist_from_peak": round(dist_sig, 4),
                    "volume_trend": round(vt, 4), "age": round(age_sig, 4)},
        "raw": {"ror": ror, "atr": atr, "pressure_ratio": pressure_ratio,
                "vol_trend": vol_trend, "dist_from_peak": dist, "age_min": age_min},
    }


def scalp_exit_decision(pos: dict, market_state: dict, cfg: dict) -> dict:
    """⭐ THE DYNAMIC EXIT. Pure decision function (no mutation).

    market_state = scalp_signals() output for this position + eval:
        {'gain', 'peak', 'signals': {...}, 'raw': {...}, 'ror', 'atr', ...}
    pos must carry: entry_price, entry_ts, peak_price, trail_armed,
    series (for warm-up length), events (unused).

    Math (docs/SCALP_DESIGN.md):
      score  = Σ wᵢ·sᵢ / Σ wᵢ           (w default momentum 1.0, pressure 0.6,
                                         dist-from-peak 0.8, vol-trend 0.4, age 0.4)
      target = clamp(base + span·score, floor, ceiling)   (0.08 ± 0.22·score,
                                         bounds [0.03, 0.40])
      fee-drag veto: when gain < target, expected remaining move (recent
      rate-of-rise extrapolated over horizon evals) must beat round-trip cost
      × (1 + margin), else take now.
    Check order: stop-loss → time-stop → trail-close (armed) → take-profit →
    fee-drag veto → hold.

    Returns {'action', 'target_pct', 'reasoning', 'signals', 'components'}.
    """
    sc = cfg["scalp"]
    w = sc["weights"]
    sig = market_state.get("signals") or {}
    raw = market_state.get("raw") or {}
    gain = market_state.get("gain", 0.0)
    peak = market_state.get("peak", pos["peak_price"])
    prices = pos["series"].get("price") or []
    # Defensive: the trail compares against the series max (the engine tracks
    # peak_price on every push; this keeps the pure function self-contained).
    if prices:
        peak = max(peak, max(prices))
    n_evals = len(prices)
    age_min = raw.get("age_min") or (market_state.get("age_min", 0.0))
    ror = market_state.get("ror")
    cost = scalp_cost_breakdown(cfg)

    # ---- weighted composite score (weights sum-normalised).
    names = ("momentum", "pressure", "dist_from_peak", "volume_trend", "age")
    wsum = sum(float(w.get(nm, 0.0)) for nm in names) or 1.0
    score = sum(float(w.get(nm, 0.0)) * float(sig.get(nm, 0.0)) for nm in names) / wsum

    # ---- take-profit target from score.
    base = float(sc["target_base_pct"]) + float(sc["target_span_pct"]) * score
    target = max(float(sc["target_floor_pct"]),
                 min(float(sc["target_ceiling_pct"]), base))

    def dec(action, reasoning, target_pct=None, extra=None):
        out = {"ts": market_state.get("ts"), "action": action,
               "target_pct": round(target_pct if target_pct is not None else target, 6),
               "gain": round(gain, 6), "score": round(score, 4),
               "signals": dict(sig),
               "components": {
                   "ror": ror, "atr": market_state.get("atr"),
                   "pressure_ratio": market_state.get("pressure_ratio"),
                   "vol_trend": market_state.get("vol_trend"),
                   "dist_from_peak": market_state.get("dist_from_peak"),
                   "age_min": age_min, "peak": peak,
                   "round_trip_cost": cost["round_trip_total"],
               }}
        if extra:
            out["components"].update(extra)
        out["reasoning"] = reasoning
        return out

    # ---- 0. warm-up: too few evals to judge (entry cycle etc.).
    if n_evals < max(2, int(sc.get("min_evals", 2))):
        return dec("hold", f"warm-up: only {n_evals} eval(s) recorded "
                           f"(need {int(sc.get('min_evals', 2))}) — holding, target {target*100:.1f}%")

    # ---- 1. trail-close: armed (peak gain ≥ trail_arm_pct) and price fell
    # trail_drawdown_pct off the peak. Checked FIRST so a collapse from an
    # armed peak trails out on its MERITS ("rode to +20%, gave back 35%")
    # instead of being mislabelled a stop-loss — the give-back story is the
    # product, and it outranks the time-stop and the fee-drag veto below.
    arm = float(sc["trail_arm_pct"])
    dd = float(sc["trail_drawdown_pct"])
    peak_gain = (peak / pos["entry_price"] - 1.0) if pos["entry_price"] else 0.0
    armed = bool(pos.get("trail_armed")) or peak_gain >= arm
    cur_price = prices[-1] if prices else None
    trail_floor = peak * (1.0 - dd) if peak > 0 else None
    if armed and trail_floor is not None and cur_price is not None \
            and cur_price <= trail_floor:
        return dec("trail-close",
                   f"TRAIL-CLOSE: peak was {peak_gain*100:+.1f}% (armed ≥ +{arm*100:.0f}%), "
                   f"price {cur_price:g} ≤ peak {peak:g}×(1−{dd*100:.0f}%)={trail_floor:g} — "
                   f"give-back {((peak-cur_price)/peak)*100:.1f}%, take {gain*100:+.1f}%", gain)

    # ---- 2. stop-loss: gain <= −stop_loss_pct (and the trail didn't claim it).
    sl = float(sc["stop_loss_pct"])
    if gain <= -sl:
        return dec("stop-loss",
                   f"STOP-LOSS: {gain*100:+.1f}% vs entry ≤ −{sl*100:.0f}% "
                   f"(peak {peak:g}, age {age_min:.0f}min) — cut and rotate", sl)

    # ---- 3. time-stop: no progress after N minutes.
    tsm = float(sc["time_stop_minutes"]) * 60.0
    flat = float(sc["time_stop_flat_pct"])
    if age_min >= tsm / 60.0 and gain < flat:
        return dec("time-stop",
                   f"TIME-STOP: age {age_min:.0f}min ≥ {tsm/60.0:.0f}min with gain "
                   f"{gain*100:+.1f}% < +{flat*100:.0f}% (no progress) — rotate out", flat)

    # ---- 4. take-profit: gain ≥ score-derived target.
    if gain >= target:
        return dec("take-profit",
                   f"TAKE-PROFIT: gain {gain*100:+.1f}% ≥ dynamic target "
                   f"{target*100:+.1f}% (score {score:+.2f} — mom {sig.get('momentum', 0):+.2f}, "
                   f"press {sig.get('pressure', 0):+.2f}, dist {sig.get('dist_from_peak', 0):+.2f}, "
                   f"vol {sig.get('volume_trend', 0):+.2f}, age {sig.get('age', 0):+.2f}) — take it",
                   target)

    # ---- 5. fee-drag veto: still below target, but the expected remaining move
    # won't cover the round-trip toll → take now anyway.
    k = max(1, int(sc.get("evals_per_signal", 2)))
    horizon = max(1, int(sc.get("fee_drag_horizon_evals", 4)))
    margin = float(sc.get("fee_drag_margin", 0.5))
    expected = None
    if ror is not None:
        # ror spans `span` steps (the last min(k, n−1) evals); scale the recent
        # drift to the horizon in evals, linearly.
        prices_now = pos["series"].get("price") or []
        span = float(max(1, min(k, len(prices_now) - 1)))
        expected = ror * (float(horizon) / span)  # linear extrapolation of recent drift
    if expected is not None:
        hurdle = cost["round_trip_total"] / float(sc["play_size"]) * (1.0 + margin)
        remaining = target - gain
        if remaining > 0 and expected < hurdle:
            return dec("take-profit",
                       f"FEE-DRAG VETO: expected remaining move ~{expected*100:+.1f}% "
                       f"(recent {ror*100:+.1f}%/{k} evals × horizon {horizon}) < round-trip "
                       f"toll {hurdle*100:.1f}% (cost {cost['round_trip_total']:.2f} on £"
                       f"{sc['play_size']:.0f} +{margin*100:.0f}% margin) — remaining upside "
                       f"doesn't pay the toll, take {gain*100:+.1f}% vs target {target*100:+.1f}%",
                       target, {"expected_remaining": expected, "fee_hurdle": hurdle,
                                "remaining_to_target": remaining})

    # ---- 6. hold.
    ror_txt = f"{ror*100:+.1f}%" if ror is not None else "n/a"
    return dec("hold",
               f"HOLD: {gain*100:+.1f}% vs dynamic target {target*100:+.1f}% "
               f"(score {score:+.2f}; rate-of-rise {ror_txt}) — "
               f"momentum intact, cost {cost['round_trip_total']:.2f}/rotation")


def scalp_close_position(pos: dict, price: float, decision: dict, now: float,
                         cfg: dict) -> dict:
    """Close a scalp position at `price`. Net math:

      gross_value = stake × (price / entry_price)
      exit_cost   = round_trip_total × (fee+slip share) scaled on gross value
                    + tips  (tips are FIXED £; the % share rides the value)
      pnl         = gross_value − stake − exit_cost − pos['cost_paid']
    where cost_paid is the entry-side share of the round trip booked at entry
    (stake_net = stake + entry share). plan_result is the FLAME record;
    hold_result would have been: hold 1 unit, pay the same costs.
    """
    sc = cfg["scalp"]
    stake = float(pos["stake"])
    close_mult = price / pos["entry_price"] if pos["entry_price"] else 0.0
    gross_value = stake * close_mult
    rt = scalp_cost_breakdown(cfg)
    # Exit leg costs: the % components scale with the exit value; tips are fixed.
    exit_pct_cost = rt["pct_cost_total"] * close_mult
    exit_tip = rt["tip_total"] / 2.0  # exit leg tips only
    exit_cost = exit_pct_cost + exit_tip
    # Entry-side share already paid (booked at entry into cost_paid).
    entry_share = rt["pct_cost_total"] / 2.0 + rt["tip_total"] / 2.0
    pnl = gross_value - stake - exit_cost - pos.get("cost_paid", entry_share)
    hold_value = gross_value
    hold_pnl = hold_value - stake - rt["round_trip_total"]  # same round trip, held
    rec = dict(pos)
    rec["close_ts"] = now
    rec["close_price"] = price
    rec["close_reason"] = decision["action"]  # take-profit|stop-loss|time-stop|trail-close
    rec["close_mult"] = close_mult
    rec["exit_reasoning"] = decision.get("reasoning")
    rec["exit_decision"] = decision
    rec["cost_model"] = {
        "round_trip": rt,
        "entry_paid": round(pos.get("cost_paid", entry_share), 6),
        "exit_paid": round(exit_cost, 6),
        "total_paid": round(pos.get("cost_paid", entry_share) + exit_cost, 6),
    }
    rec["plan_result"] = {
        "realised": round(pos.get("realised", 0.0), 6),
        "gross_value": round(gross_value, 6),
        "cost": round(stake, 6),
        "fees_paid": round(pos.get("cost_paid", entry_share) + exit_cost, 6),
        "pnl": round(pnl, 6),
        "multiple": round(close_mult, 6),
        "win": pnl > 0,
    }
    rec["hold_result"] = {
        "hold_value": round(hold_value, 6),
        "cost": round(stake, 6),
        "fees_paid": rt["round_trip_total"],
        "pnl": round(hold_pnl, 6),
        "multiple": round(close_mult, 6),
        "win": hold_pnl > 0,
    }
    rec["events"] = list(pos.get("events", [])) + [
        {"ts": now, "type": "close", "reason": decision["action"],
         "price": price, "reasoning": decision.get("reasoning"),
         "decision": decision}]
    rec.pop("cex_exit_checked", None)
    rec.pop("last_decision", None)
    return rec