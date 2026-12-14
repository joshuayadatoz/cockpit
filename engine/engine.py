"""Cockpit engine orchestration: load/save state, hourly cycle, auto-select, CLI.

Run from anywhere:
    python -m engine --once            (from cockpit/ dir, or pass --config)
    python -m engine --loop --interval 3600

State files (cockpit/data/): positions.json history.json watchlist.json
log.jsonl flame.json state.json. Schema: cockpit/data/SCHEMA.md.
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine import config as cfgmod
from engine import feeds as feedsmod
from engine import rules as rulesmod
from engine.feeds import Feeds, FeedError, normalise_pair, is_cex_pair

STATE_VERSION = 1


# ------------------------------------------------------------------ state I/O

def _read_json(path, default):
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            return default
    return default


def _write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1)
    os.replace(tmp, path)


def _append_log(path, entry):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


class State:
    def __init__(self, data_dir: str):
        self.dir = data_dir
        os.makedirs(data_dir, exist_ok=True)
        self.positions = _read_json(os.path.join(data_dir, "positions.json"),
                                    {"version": STATE_VERSION, "positions": []})
        self.history = _read_json(os.path.join(data_dir, "history.json"),
                                  {"version": STATE_VERSION, "closed": []})
        self.watchlist = _read_json(os.path.join(data_dir, "watchlist.json"),
                                    {"version": STATE_VERSION, "generated_ts": None,
                                     "candidates": [], "pending_manual": []})
        self.flame = _read_json(os.path.join(data_dir, "flame.json"),
                                {"version": STATE_VERSION, "bankroll": None,
                                 "sparkline": [], "stats": {}})
        if "positions" not in self.positions:
            self.positions["positions"] = []
        if "closed" not in self.history:
            self.history["closed"] = []

    @property
    def live(self):
        return self.positions["positions"]

    def save_all(self, cfg, cycle_meta):
        _write_json(os.path.join(self.dir, "positions.json"), self.positions)
        _write_json(os.path.join(self.dir, "history.json"), self.history)
        _write_json(os.path.join(self.dir, "watchlist.json"), self.watchlist)
        _write_json(os.path.join(self.dir, "flame.json"), self.flame)
        _write_json(os.path.join(self.dir, "state.json"), cycle_meta)
        _append_log(os.path.join(self.dir, "log.jsonl"), cycle_meta["log_entry"])

    def realised_total(self):
        return sum(r["plan_result"]["realised"] for r in self.history["closed"])


# ------------------------------------------------------------------ auto-select

def score_candidate(cand: dict, boosted: bool) -> tuple:
    """Deterministic score per RULES.md §7. Returns (score, reasons[])."""
    score = 0.0
    reasons = []
    if boosted:
        score += 2.0
        reasons.append("ds-boost")
    buys = cand.get("txns_h24_buys") or 0
    sells = cand.get("txns_h24_sells") or 0
    if buys and buys / max(sells, 1) >= 1.5:
        score += 1.0
        reasons.append(f"buy-skew {buys}/{sells}")
    if (cand.get("liquidity_usd") or 0) >= 100000:
        score += 1.0
        reasons.append("liq>=100k")
    if (cand.get("volume_h24") or 0) >= 250000:
        score += 1.0
        reasons.append("vol>=250k")
    created = cand.get("pairCreatedAt")
    if created:
        age_h = (time.time() - created) / 3600.0
        if age_h <= 12:
            score += 0.5
            reasons.append(f"fresh {age_h:.1f}h")
    if 0 < (cand.get("fdv") or 0) <= 10_000_000:
        score += 0.5
        reasons.append("fdv<=10M")
    return score, reasons


def auto_select_candidates(feeds_obj: Feeds, cfg: dict, live_ids: set,
                           filters_override: dict | None = None) -> list:
    """Pull DS profiles + boosts, enrich via batched /tokens/v1, filter + score.

    Returns list of candidate dicts (normalised pair + score/reason/feed info),
    sorted by score desc then tokenAddress (deterministic).

    filters_override: scalp mode passes cfg['scalp']['filters'] (merged over
    auto_select_filters) — the freshness loosening (1–24h default). Default
    None keeps the exact v1 ladder behaviour.
    """
    f = dict(cfg["auto_select_filters"])
    if filters_override:
        f.update(filters_override)
    profiles = feeds_obj.ds_token_profiles()
    boosts = feeds_obj.ds_token_boosts()
    boost_amounts = {}
    for b in boosts:
        key = (b.get("chainId"), b.get("tokenAddress"))
        if key[0] and key[1]:
            boost_amounts[key] = int(b.get("amount") or 0)
    # Group profiles by chain.
    by_chain = {}
    for p in profiles:
        ch, ta = p.get("chainId"), p.get("tokenAddress")
        if ch and ta:
            by_chain.setdefault(ch, []).append(ta)
    cands = []
    for chain, addrs in sorted(by_chain.items()):
        pairs = feeds_obj.ds_tokens(chain, addrs)
        for ta, pair in pairs.items():
            if pair.get("priceUsd", 0) <= 0:
                continue
            if f"{chain}:{ta}" in live_ids:
                continue
            boosted = (chain, ta) in boost_amounts
            liq = pair.get("liquidity_usd") or 0
            vol = pair.get("volume_h24") or 0
            buys = pair.get("txns_h24_buys") or 0
            sells = pair.get("txns_h24_sells") or 0
            created = pair.get("pairCreatedAt")
            age_h = (time.time() - created) / 3600.0 if created else None
            feed = "profiles" + ("+boosts" if boosted else "")
            fails = []
            if liq < f["liquidity_floor_usd"]:
                fails.append(f"liq {liq:.0f} < floor {f['liquidity_floor_usd']}")
            if liq > f["liquidity_cap_usd"]:
                fails.append(f"liq {liq:.0f} > cap {f['liquidity_cap_usd']}")
            if age_h is not None and (age_h < f["min_pair_age_hours"] or age_h > f["max_pair_age_hours"]):
                fails.append(f"age {age_h:.1f}h outside {f['min_pair_age_hours']}-{f['max_pair_age_hours']}h")
            if vol < f["min_vol_h24_usd"]:
                fails.append(f"vol24 {vol:.0f} < {f['min_vol_h24_usd']}")
            bs_ratio = (buys / sells) if sells else (99.0 if buys else 0.0)
            if bs_ratio < f["min_buy_sell_ratio_h24"]:
                fails.append(f"buy/sell {bs_ratio:.2f} < {f['min_buy_sell_ratio_h24']}")
            if f["require_boost"] and not boosted:
                fails.append("boost required")
            score, reasons = score_candidate(pair, boosted)
            cand = dict(pair)
            cand["id"] = f"{chain}:{ta}"
            cand["feed"] = feed
            cand["boost_amount"] = boost_amounts.get((chain, ta), 0)
            cand["score"] = score
            cand["reasons"] = reasons
            cand["passes"] = not fails
            cand["filter_fails"] = fails
            cands.append(cand)
    cands.sort(key=lambda c: (-c["score"], c["id"]))
    return cands


# ------------------------------------------------------------------ manual picks

def resolve_picks(feeds_obj: Feeds, cfg: dict, picks: list, live_ids: set):
    """Resolve picks.json entries → (tokens_by_chain_addr, pending list, log reasons).

    Each pick is either {chainId, tokenAddress} or {search: term}.
    """
    resolved = {}   # "chain:addr" -> normalised pair
    pending = []    # watchlist entries for manual picks not yet opened
    reasons = {}
    for i, pick in enumerate(picks):
        if pick.get("search"):
            pairs = feeds_obj.ds_search(pick["search"])
            pairs = [p for p in pairs if p.get("priceUsd", 0) > 0]
            if not pairs:
                reasons[f"pick[{i}]"] = f"search '{pick['search']}' → no pairs"
                pending.append({"search": pick["search"], "status": "unresolved",
                                "reason": reasons[f"pick[{i}]"]})
                continue
            best = max(pairs, key=lambda p: p.get("liquidity_usd") or 0)
            key = f"{best['chainId']}:{best['tokenAddress']}"
            resolved[key] = best
            reasons[key] = f"manual search '{pick['search']}' → highest-liq pair"
        elif pick.get("chainId") and pick.get("tokenAddress"):
            pairs = feeds_obj.ds_tokens(pick["chainId"], [pick["tokenAddress"]])
            best = pairs.get(pick["tokenAddress"])
            if not best or best.get("priceUsd", 0) <= 0:
                reasons[f"pick[{i}]"] = "token address unknown/delisted (DS pairs null)"
                pending.append({"chainId": pick["chainId"], "tokenAddress": pick["tokenAddress"],
                                "status": "unresolved", "reason": reasons[f"pick[{i}]"]})
                continue
            key = f"{best['chainId']}:{best['tokenAddress']}"
            resolved[key] = best
            reasons[key] = "manual pick (chainId+tokenAddress)"
        else:
            reasons[f"pick[{i}]"] = "malformed pick (needs search | chainId+tokenAddress)"
    return resolved, pending, reasons


# ------------------------------------------------------------------ scalp mode

def run_scalp_cycle(cfg: dict, feeds_obj: Feeds, now: float | None = None,
                    cycle_no: int = 1, prev_state: dict | None = None):
    """One SCALP MODE cycle: eval live scalp positions (metric history → dynamic
    exit → close+rotate) then intake fresh candidates into freed slots.

    Same state files/schema (positions/history/watchlist/flame/state/log) with
    scalp extensions documented in data/SCHEMA.md. Ladder mode is untouched —
    this branch only runs when cfg['mode'] == 'scalp'.
    """
    now = now or time.time()
    sc = cfg["scalp"]
    st = State(cfg["_data_dir"])
    log = {"ts": now, "iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
           "cycle": cycle_no, "mode": "scalp", "positions": [], "entries": [],
           "closes": [], "auto_select": [], "notes": []}

    live = st.live

    # ---------- 1. fetch prices for all live positions (DS batched per chain)
    by_chain = {}
    for p in live:
        by_chain.setdefault(p["chainId"], []).append(p)
    quotes = {}
    for chain in sorted(by_chain):
        plist = by_chain[chain]
        pairs = feeds_obj.ds_tokens(chain, [p["tokenAddress"] for p in plist])
        for p in plist:
            got = pairs.get(p["tokenAddress"])
            if got:
                quotes[p["id"]] = got

    # ---------- 2. evaluate each position: metrics → signals → dynamic exit
    closed_recs = []
    for p in sorted(live, key=lambda x: x["id"]):
        q = quotes.get(p["id"]) or {}
        obs = {"price": q.get("priceUsd") or None,
               "volume_h1": q.get("volume_h1"),
               "txns_h1_buys": q.get("txns_h1_buys"),
               "txns_h1_sells": q.get("txns_h1_sells"),
               "txns_h24_buys": q.get("txns_h24_buys"),
               "txns_h24_sells": q.get("txns_h24_sells"),
               "liquidity_usd": q.get("liquidity_usd")}
        # Accumulate per-position metric history (rate-of-rise + vol need it).
        rulesmod.scalp_push_metrics(p, obs, now, cfg)
        price = obs["price"]
        pos_log = {"id": p["id"], "symbol": p.get("symbol"), "price": price,
                   "mult": round(price / p["entry_price"], 4) if price and p["entry_price"] else None,
                   "peak": p["peak_price"],
                   "age_min": round((now - p["entry_ts"]) / 60.0, 1),
                   "trail_armed": p.get("trail_armed", False),
                   "evals": len(p["series"]["price"]),
                   "actions": []}
        if price is None or price <= 0:
            p["last_decision"] = {"ts": now, "action": "hold", "gain": 0.0,
                                  "reasoning": "no price this cycle — skipped",
                                  "signals": {}}
            pos_log["actions"].append("no price (skipped)")
            pos_log["target_pct"] = None
            pos_log["score"] = None
            log["positions"].append(pos_log)
            continue
        state = rulesmod.scalp_signals(p, now, cfg)
        state["ts"] = now
        decision = rulesmod.scalp_exit_decision(p, state, cfg)
        p["last_decision"] = decision
        p["events"].append({"ts": now, "type": "eval", "action": decision["action"],
                            "price": price, "reasoning": decision["reasoning"]})
        pos_log["actions"].append(decision["reasoning"])
        pos_log["target_pct"] = decision["target_pct"]
        pos_log["score"] = decision["score"]
        if (p["peak_price"] / p["entry_price"] - 1.0) >= float(sc["trail_arm_pct"]):
            if not p.get("trail_armed"):
                p["trail_armed"] = True
                p["events"].append({"ts": now, "type": "trail-armed",
                                    "detail": {"peak": p["peak_price"],
                                               "arm_pct": sc["trail_arm_pct"]}})
                pos_log["actions"].append("trail armed (peak gain crossed trail_arm_pct)")
            p["trail_armed"] = True
        pos_log["trail_armed"] = p.get("trail_armed", False)
        log["positions"].append(pos_log)
        if decision["action"] in ("take-profit", "stop-loss", "time-stop", "trail-close"):
            rec = rulesmod.scalp_close_position(p, price, decision, now, cfg)
            closed_recs.append(rec)
            st.history["closed"].append(rec)
            log["closes"].append({"id": p["id"], "symbol": p.get("symbol"),
                                  "reason": decision["action"],
                                  "close_price": price,
                                  "gain": round(price / p["entry_price"] - 1.0, 4),
                                  "hold_min": round((now - p["entry_ts"]) / 60.0, 1),
                                  "reasoning": decision["reasoning"],
                                  "pnl": rec["plan_result"]["pnl"],
                                  "fees_paid": rec["plan_result"]["fees_paid"],
                                  "cost_model": rec["cost_model"]})
    live = [p for p in st.live if p["id"] not in {r["id"] for r in closed_recs}]
    st.positions["positions"] = live

    # ---------- 3. intake (rotation): fill freed slots with fresh movers
    auto_entries = 0
    max_pos = int(sc.get("max_positions", cfg.get("max_positions", 4)))
    per_cycle = int(sc.get("max_entries_per_cycle", 2))
    if cfg.get("auto_select", True):
        prev_meta = prev_state or {}
        auto_hist = [t for t in prev_meta.get("auto_entry_ts", []) if now - t <= 3600]
        budget = int(sc.get("max_auto_entries_per_hour", 12)) - len(auto_hist)
        cands = auto_select_candidates(feeds_obj, cfg, {p["id"] for p in live},
                                       filters_override=sc.get("filters"))
        st.watchlist["candidates"] = [{
            "id": c["id"], "symbol": c.get("symbol"), "chainId": c.get("chainId"),
            "feed": c["feed"], "score": c["score"], "reasons": c["reasons"],
            "filter_fails": c["filter_fails"], "passes": c["passes"],
            "liquidity_usd": c.get("liquidity_usd"), "volume_h24": c.get("volume_h24"),
            "fdv": c.get("fdv"), "pairCreatedAt": c.get("pairCreatedAt"),
            "boost_amount": c.get("boost_amount"),
            "priceUsd": c.get("priceUsd"), "url": c.get("url"),
        } for c in cands[:25]]
        min_score = float(sc.get("min_score", 0.0))
        for c in cands[:25]:
            if auto_entries >= min(per_cycle, max(0, max_pos - len(live))) or budget <= 0:
                break
            if not c["passes"]:
                log["auto_select"].append({"id": c["id"], "symbol": c.get("symbol"),
                                           "entered": False, "why": c["filter_fails"]})
                continue
            if c["score"] < min_score:
                log["auto_select"].append({"id": c["id"], "symbol": c.get("symbol"),
                                           "entered": False, "why": [f"score {c['score']} < scalp min_score {min_score}"]})
                continue
            if len(live) >= max_pos:
                log["auto_select"].append({"id": c["id"], "symbol": c.get("symbol"),
                                           "entered": False, "why": ["scalp book full"]})
                continue
            gt_info = feeds_obj.gt_token_info(c["chainId"], c["tokenAddress"])
            why = (f"scalp feed={c['feed']} score={c['score']} reasons={c['reasons']} "
                   f"liq=${c.get('liquidity_usd', 0):.0f} vol24=${c.get('volume_h24', 0):.0f} "
                   f"buys/sells={c.get('txns_h24_buys')}/{c.get('txns_h24_sells')}")
            pos = rulesmod.make_scalp_position(c, cfg, now, source="auto", reason=why,
                                               gt_info=gt_info)
            live.append(pos)
            auto_entries += 1
            auto_hist.append(now)
            log["entries"].append({"id": c["id"], "symbol": c.get("symbol"),
                                   "source": "auto", "reason": why,
                                   "entry_price": c.get("priceUsd"),
                                   "cost_model": pos["entry_cost_model"]})
            log["auto_select"].append({"id": c["id"], "symbol": c.get("symbol"),
                                       "entered": True, "why": c["reasons"]})
        st.positions["positions"] = live
        st.watchlist["generated_ts"] = now
    else:
        auto_hist = (prev_state or {}).get("auto_entry_ts", [])

    # ---------- 4. flame scoreboard (scalp stats)
    closed = st.history["closed"]
    # Scalp ledger: every closed rotation banks its NET pnl (costs included);
    # live positions sit at stake_net (stake + entry-side costs) until closed.
    # bankroll = start + Σclosed pnl − Σstake_net(live)  (ties to the penny).
    realised = sum(r["plan_result"]["pnl"] for r in closed)
    open_cost = sum(p.get("stake_net", p.get("stake_remaining", p.get("stake", 25.0)))
                    for p in live)
    br = float(cfg["bankroll_start"]) + realised - open_cost
    wins = [r for r in closed if r["plan_result"]["win"]]
    losses = [r for r in closed if not r["plan_result"]["win"]]
    hold_mins = [(r["close_ts"] - r["entry_ts"]) / 60.0 for r in closed]
    fee_drag = sum(r.get("cost_model", {}).get("total_paid",
                   r["plan_result"].get("fees_paid", 0.0)) for r in closed)
    fee_drag_live = sum(p.get("cost_paid", 0.0) for p in live)
    reason_counts = {}
    for r in closed:
        reason_counts[r["close_reason"]] = reason_counts.get(r["close_reason"], 0) + 1
    stats = {
        "positions_open": len(live),
        "positions_closed": len(closed),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(len(wins) / len(closed), 4) if closed else None,
        "rotation_count": len(closed),
        "avg_hold_minutes": round(sum(hold_mins) / len(hold_mins), 2) if hold_mins else None,
        "fee_drag_total": round(fee_drag, 4),
        "fee_drag_open": round(fee_drag_live, 4),
        "fee_drag_cumulative": round(fee_drag + fee_drag_live, 4),
        "avg_multiple_won": round(sum(r["plan_result"]["multiple"] for r in wins) / len(wins), 4) if wins else None,
        "avg_loss_pnl": round(sum(r["plan_result"]["pnl"] for r in losses) / len(losses), 4) if losses else None,
        "biggest_catch": {"symbol": max(closed, key=lambda r: r["plan_result"]["multiple"])["symbol"],
                          "multiple": round(max((r["plan_result"]["multiple"] for r in closed), default=0), 4)} if closed else None,
        "close_reason_counts": reason_counts,
        "plan_vs_hold": {
            "plan_total_pnl": round(sum(r["plan_result"]["pnl"] for r in closed), 4),
            "hold_total_pnl": round(sum(r["hold_result"]["pnl"] for r in closed), 4),
        },
    }
    spark = st.flame.get("sparkline") or []
    spark.append({"ts": now, "bankroll": round(br, 2)})
    st.flame["sparkline"] = spark[-500:]
    st.flame["bankroll"] = round(br, 2)
    st.flame["stats"] = stats

    # ---------- 5. cycle meta + save
    cycle_meta = {
        "version": STATE_VERSION,
        "mode": "scalp",
        "last_cycle_ts": now,
        "cycle_count": cycle_no,
        "feed_health": feeds_obj.health,
        "gt_pro_key_present": bool(cfg.get("_gt_pro_key")),
        "lamps_mode": "LIVE" if cfg.get("_gt_pro_key") else "LAMP1 grey / LAMP3 APPROX",
        "config_echo": {k: v for k, v in cfg.items() if not k.startswith("_")},
        "bankroll": round(br, 2),
        "auto_entry_ts": auto_hist,
        "log_entry": log,
    }
    st.save_all(cfg, cycle_meta)
    return cycle_meta


# ------------------------------------------------------------------ the cycle

def run_cycle(cfg: dict, feeds_obj: Feeds, now: float | None = None,
              cycle_no: int = 1, prev_state: dict | None = None):
    """One full evaluation cycle. Returns cycle_meta (echoed to state.json/log)."""
    now = now or time.time()
    if str(cfg.get("mode", "ladder")).lower() == "scalp":
        return run_scalp_cycle(cfg, feeds_obj, now=now, cycle_no=cycle_no,
                               prev_state=prev_state)
    st = State(cfg["_data_dir"])
    picks_path = os.path.join(cfg["_cockpit_dir"], "picks.json")
    picks_file = _read_json(picks_path, {"picks": []})
    picks = picks_file.get("picks") or []
    log = {"ts": now, "iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
           "cycle": cycle_no, "positions": [], "entries": [], "closes": [],
           "auto_select": [], "notes": []}
    feed_notes = []

    live = st.live
    live_ids = {p["id"] for p in live}

    # ---------- 1. manual picks → new positions (entry at this poll's price)
    if picks:
        resolved, pending, reasons = resolve_picks(feeds_obj, cfg, picks, live_ids)
        for key, rsn in reasons.items():
            if ":" in key:
                log["notes"].append({"pick": key, "detail": rsn})
        st.watchlist["pending_manual"] = pending
        consumed_keys = set()   # pick keys we "buy" THIS cycle (evaluated below)
        for key, pair in sorted(resolved.items()):
            if key in live_ids:
                log["notes"].append({"pick": key, "detail": "already live — skipped"})
                consumed_keys.add(key)
                continue
            if len(live) >= cfg["max_positions"]:
                log["notes"].append({"pick": key, "detail": "book full — deferred"})
                st.watchlist["candidates"].append({
                    "id": key, "symbol": pair.get("symbol"), "feed": "manual",
                    "score": None, "reasons": ["book full — deferred"], "entered": False})
                continue
            gt_info = feeds_obj.gt_token_info(pair["chainId"], pair["tokenAddress"])
            pos = rulesmod.make_position(pair, cfg, now, source="manual",
                                         reason=reasons.get(key, "manual"))
            # Entry snapshot is THIS cycle's search/batch data — stash it so the
            # evaluation step below uses the same liq baseline (no same-cycle
            # lamp-2 false positive from comparing the snapshot against itself).
            pos["_entry_obs"] = {"priceUsd": pair.get("priceUsd"),
                                 "liquidity_usd": pair.get("liquidity_usd"),
                                 "txns_h24_buys": pair.get("txns_h24_buys"),
                                 "txns_h24_sells": pair.get("txns_h24_sells")}
            live.append(pos)
            live_ids.add(key)
            consumed_keys.add(key)
            log["entries"].append({"id": key, "symbol": pair.get("symbol"),
                                   "source": "manual", "reason": reasons.get(key),
                                   "entry_price": pair.get("priceUsd")})
        if consumed_keys:
            # Rewrite picks.json without consumed picks (keep unresolved ones).
            unresolved_terms = {p.get("search") for p in pending if p.get("status") == "unresolved"}
            remaining = [p for p in picks
                         if (p.get("search") in unresolved_terms)
                         or (not p.get("search")
                             and f"{p.get('chainId')}:{p.get('tokenAddress')}" not in consumed_keys)]
            _write_json(picks_path, {**picks_file, "picks": remaining})

    # ---------- 2. fetch prices for all live positions (DS batched per chain)
    by_chain = {}
    for p in live:
        by_chain.setdefault(p["chainId"], []).append(p)
    quotes = {}  # id -> normalised pair
    for chain in sorted(by_chain):
        plist = by_chain[chain]
        pairs = feeds_obj.ds_tokens(chain, [p["tokenAddress"] for p in plist])
        for p in plist:
            got = pairs.get(p["tokenAddress"])
            if got:
                quotes[p["id"]] = got
            else:
                feed_notes.append(f"no price for {p['id']} this cycle")

    # ---------- 3. evaluate each position
    closed_recs = []
    for p in sorted(live, key=lambda x: x["id"]):
        q = quotes.get(p["id"])
        entry_obs = p.pop("_entry_obs", None)  # positions entered THIS cycle
        if entry_obs is not None:
            # First cycle after entry: evaluate against the entry snapshot so
            # lamp-2's hourly diff has no same-cycle baseline (RULES.md §4).
            obs = {
                "price": entry_obs.get("priceUsd"),
                "liquidity_usd": entry_obs.get("liquidity_usd"),
                "txns_h24_buys": entry_obs.get("txns_h24_buys"),
                "txns_h24_sells": entry_obs.get("txns_h24_sells"),
                "gt_info": feeds_obj.gt_token_info(p["chainId"], p["tokenAddress"]),
            }
        else:
            obs = {
                "price": (q or {}).get("priceUsd") or None,
                "liquidity_usd": (q or {}).get("liquidity_usd"),
                "txns_h24_buys": (q or {}).get("txns_h24_buys"),
                "txns_h24_sells": (q or {}).get("txns_h24_sells"),
                "gt_info": feeds_obj.gt_token_info(p["chainId"], p["tokenAddress"]),
            }
        # Positions entered THIS cycle also skip lamp-3 APPROX for their first
        # evaluation (the entry txns/liq snapshot is the baseline, not a signal).
        skip_lamp3_first_cycle = entry_obs is not None
        # CEX heuristic (rough, v1): search the symbol once per position per cycle.
        cex_ev = None
        if obs["price"] and q and (q.get("quoteSymbol") or "").upper() not in feedsmod.CEX_QUOTE_SYMBOLS:
            try:
                for sp in feeds_obj.ds_search(q.get("symbol") or ""):
                    if is_cex_pair(sp) and (sp.get("baseToken") or sp.get("tokenAddress")) == p["tokenAddress"]:
                        cex_ev = sp
                        break
            except Exception:
                pass
        res = rulesmod.evaluate_position(p, obs, now, cfg, cex_evidence=cex_ev,
                                         suppress_lamp3=skip_lamp3_first_cycle)
        pos_log = {"id": p["id"], "symbol": p.get("symbol"),
                   "price": obs["price"],
                   "mult": round((obs["price"] / p["entry_price"]), 4) if obs["price"] and p["entry_price"] else None,
                   "peak": p["peak_price"], "day": round(p["day_counter"], 2),
                   "next_rung": p["next_rung"],
                   "lamps": {k: v["status"] for k, v in p["lamps"].items()},
                   "actions": res["actions"]}
        log["positions"].append(pos_log)
        if res["closed"]:
            closed_recs.append(res["closed"])
            st.history["closed"].append(res["closed"])
            log["closes"].append({"id": p["id"], "symbol": p.get("symbol"),
                                  "reason": res["closed"]["close_reason"],
                                  "close_price": obs["price"],
                                  "plan_pnl": res["closed"]["plan_result"]["pnl"],
                                  "hold_pnl": res["closed"]["hold_result"]["pnl"]})
    live = [p for p in st.live if p["id"] not in {r["id"] for r in closed_recs}]
    st.positions["positions"] = live

    # ---------- 4. auto-select (after exits free slots)
    auto_entries = 0
    if cfg.get("auto_select"):
        hour_ts = [e["ts"] for e in getattr(st, "_auto_hist", [])]
        # persist auto-entry history inside state.json across cycles
        prev_meta = prev_state or {}
        auto_hist = [t for t in prev_meta.get("auto_entry_ts", []) if now - t <= 3600]
        budget = int(cfg.get("max_auto_entries_per_hour", 2)) - len(auto_hist)
        cands = auto_select_candidates(feeds_obj, cfg, {p["id"] for p in live})
        max_cyc = int(cfg["auto_select_filters"].get("max_per_cycle", 3))
        for c in cands[:25]:  # keep watchlist bounded
            st.watchlist["candidates"] = [{
                "id": c["id"], "symbol": c.get("symbol"), "chainId": c.get("chainId"),
                "feed": c["feed"], "score": c["score"], "reasons": c["reasons"],
                "filter_fails": c["filter_fails"], "passes": c["passes"],
                "liquidity_usd": c.get("liquidity_usd"), "volume_h24": c.get("volume_h24"),
                "fdv": c.get("fdv"), "pairCreatedAt": c.get("pairCreatedAt"),
                "boost_amount": c.get("boost_amount"),
                "priceUsd": c.get("priceUsd"), "url": c.get("url"),
            } for c in cands[:25]]
        for c in cands:
            if auto_entries >= min(budget, max_cyc) or budget <= 0:
                break
            if not c["passes"]:
                log["auto_select"].append({"id": c["id"], "symbol": c.get("symbol"),
                                           "entered": False, "why": c["filter_fails"]})
                continue
            if len(live) >= cfg["max_positions"]:
                log["auto_select"].append({"id": c["id"], "symbol": c.get("symbol"),
                                           "entered": False, "why": ["book full"]})
                continue
            gt_info = feeds_obj.gt_token_info(c["chainId"], c["tokenAddress"])
            why = (f"feed={c['feed']} score={c['score']} reasons={c['reasons']} "
                   f"liq=${c.get('liquidity_usd', 0):.0f} vol24=${c.get('volume_h24', 0):.0f} "
                   f"buys/sells={c.get('txns_h24_buys')}/{c.get('txns_h24_sells')}")
            pos = rulesmod.make_position(c, cfg, now, source="auto", reason=why,
                                         gt_info=gt_info)
            pos["_entry_obs"] = {"priceUsd": c.get("priceUsd"),
                                 "liquidity_usd": c.get("liquidity_usd"),
                                 "txns_h24_buys": c.get("txns_h24_buys"),
                                 "txns_h24_sells": c.get("txns_h24_sells")}
            live.append(pos)
            auto_entries += 1
            auto_hist.append(now)
            log["entries"].append({"id": c["id"], "symbol": c.get("symbol"),
                                   "source": "auto", "reason": why,
                                   "entry_price": c.get("priceUsd")})
            log["auto_select"].append({"id": c["id"], "symbol": c.get("symbol"),
                                       "entered": True, "why": c["reasons"]})
        st.positions["positions"] = live
        st.watchlist["generated_ts"] = now
    else:
        auto_hist = (prev_state or {}).get("auto_entry_ts", [])

    # ---------- 5. flame scoreboard
    # realised_total counts closed history; live positions may have fired rungs
    # THIS cycle (not yet in history) — their realised must count too so that
    # bankroll = start + Σrealised(all) − Σstake_remaining(live) ties out.
    realised = st.realised_total() + sum(p["realised"] for p in live)
    br = rulesmod.bankroll(cfg, realised, live)
    closed = st.history["closed"]
    wins = [r for r in closed if r["plan_result"]["win"]]
    losses = [r for r in closed if not r["plan_result"]["win"]]
    stats = {
        "positions_open": len(live),
        "positions_closed": len(closed),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(len(wins) / len(closed), 4) if closed else None,
        "avg_multiple_won": round(sum(r["plan_result"]["multiple"] for r in wins) / len(wins), 4) if wins else None,
        "avg_loss_pnl": round(sum(r["plan_result"]["pnl"] for r in losses) / len(losses), 4) if losses else None,
        "biggest_catch": {"symbol": max(closed, key=lambda r: r["plan_result"]["multiple"])["symbol"],
                          "multiple": round(max((r["plan_result"]["multiple"] for r in closed), default=0), 4)} if closed else None,
        "plan_vs_hold": {
            "plan_total_pnl": round(sum(r["plan_result"]["pnl"] for r in closed), 4),
            "hold_total_pnl": round(sum(r["hold_result"]["pnl"] for r in closed), 4),
        },
    }
    spark = st.flame.get("sparkline") or []
    spark.append({"ts": now, "bankroll": round(br, 2)})
    st.flame["sparkline"] = spark[-500:]
    st.flame["bankroll"] = round(br, 2)
    st.flame["stats"] = stats

    # ---------- 6. cycle meta + save
    cycle_meta = {
        "version": STATE_VERSION,
        "last_cycle_ts": now,
        "cycle_count": cycle_no,
        "feed_health": feeds_obj.health,
        "gt_pro_key_present": bool(cfg.get("_gt_pro_key")),
        "lamps_mode": "LIVE" if cfg.get("_gt_pro_key") else "LAMP1 grey / LAMP3 APPROX",
        "config_echo": {k: v for k, v in cfg.items() if not k.startswith("_")},
        "bankroll": round(br, 2),
        "auto_entry_ts": auto_hist,
        "log_entry": log,
    }
    st.save_all(cfg, cycle_meta)
    return cycle_meta


# ------------------------------------------------------------------ CLI

def main(argv=None):
    ap = argparse.ArgumentParser(description="COCKPIT v1 paper-trading engine")
    default_cfg = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.json")
    ap.add_argument("--config", default=default_cfg, help="path to cockpit/config.json")
    ap.add_argument("--once", action="store_true", help="run a single cycle (cron/Actions)")
    ap.add_argument("--loop", action="store_true", help="run forever")
    ap.add_argument("--interval", type=int, default=None, help="seconds between cycles in --loop (default: config poll_interval_sec)")
    ap.add_argument("--data-dir", default=None, help="override data dir (tests/smoke)")
    ap.add_argument("--no-auto", action="store_true", help="disable auto-select for this run")
    args = ap.parse_args(argv)

    cfg = cfgmod.load_config(args.config)
    if args.data_dir:
        cfg["_data_dir"] = os.path.abspath(args.data_dir)
        cfg["data_dir"] = cfg["_data_dir"]
    if args.no_auto:
        cfg["auto_select"] = False
    feeds_obj = Feeds(cfg)

    if args.interval:
        interval = args.interval
    elif str(cfg.get("mode", "ladder")).lower() == "scalp":
        interval = int(cfg.get("scalp", {}).get("cycle_seconds", 300))
    else:
        interval = cfg.get("poll_interval_sec", 3600)
    cycle_no = 1
    prev_state = None
    if args.loop:
        while True:
            prev_state = _read_json(os.path.join(cfg["_data_dir"], "state.json"), None)
            t0 = time.time()
            try:
                meta = run_cycle(cfg, feeds_obj, cycle_no=cycle_no, prev_state=prev_state)
                print(f"[cycle {cycle_no}] bankroll=£{meta['bankroll']} "
                      f"open={len(meta['log_entry']['positions'])} "
                      f"closes={len(meta['log_entry']['closes'])} "
                      f"entries={len(meta['log_entry']['entries'])}")
            except Exception as e:
                print(f"[cycle {cycle_no}] ERROR: {e}", file=sys.stderr)
                import traceback
                traceback.print_exc()
            cycle_no += 1
            time.sleep(max(1, interval - (time.time() - t0)))
    else:
        prev_state = _read_json(os.path.join(cfg["_data_dir"], "state.json"), None)
        meta = run_cycle(cfg, feeds_obj, cycle_no=cycle_no, prev_state=prev_state)
        print(f"[cycle {cycle_no}] bankroll=£{meta['bankroll']} "
              f"open={len(meta['log_entry']['positions'])} "
              f"closes={len(meta['log_entry']['closes'])} "
              f"entries={len(meta['log_entry']['entries'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())