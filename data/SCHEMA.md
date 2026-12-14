# SCHEMA.md — COCKPIT v1 state files (BUILD-3 codes against this)

All files in `cockpit/data/`, written atomically (tmp + rename) at the end of every
cycle. All JSON UTF-8. Timestamps are **epoch seconds (float)** unless suffixed `_iso`
(ISO-8601 UTC). Prices in USD floats; stakes/P&L in £ (virtual). Field names are STABLE —
treat as the API contract.

Engine meta lives in `state.json`; per-cycle decision log appends to `log.jsonl`
(one JSON object per line, one line per cycle).

---

## positions.json — live positions

```jsonc
{
  "version": 1,
  "positions": [ {
    "id": "solana:EKpQ...",            // chainId:tokenAddress — stable key
    "entry_ts": 1797260000.0,
    "entry_price": 0.1138,             // USD at buy
    "chainId": "solana",
    "tokenAddress": "EKpQ...",
    "pairAddress": "EP2ib...",
    "symbol": "$WIF", "tokenName": "dogwifhat", "dexId": "raydium",
    "url": "https://dexscreener.com/solana/...",
    "stake": 25.0,                     // £ virtual stake
    "units": 0.5,                      // fraction of position remaining (1.0 → 0)
    "stake_remaining": 12.5,           // £ cost basis still open (0 after 5x stake-out)
    "realised": 12.5,                  // £ realised from rungs so far (this position)
    "peak_price": 0.30,                // max price seen since entry (USD)
    "fired_rungs": ["r1-at-2x"],       // labels fired (each once)
    "stake_out": false,                // true once 5x stake-out pulled the stake
    "trail_armed": false,              // true once 10x rung fired (moonbag trail live)
    "ladder": [ {"mult": 2.0, "fraction": 0.5, "label": "r1-at-2x"}, ... ],
    "moonbag_fraction": 0.1,
    "trail_stop_pct": 0.4,
    "stake_out_mult": 5.0,
    "no_2x_hours": 72.0,
    "expiry_days": 14.0,
    "day_counter": 1.2,                // days since entry_ts (expiry clock)
    "next_rung": "r2-at-4x",           // or "moonbag" when all fired — frontend headline
    "events": [ {"ts", "type": "entry|rung|stake-out|trail-armed|close|...", ...} ],
    "lamps": {
      "1-dev":      {"status": "green|red|grey", "mode": "LIVE|GREY",
                     "value": {"developer_address": "...", "developer_holding_percentage": "..."} | null,
                     "dev_source": "gt-pro|unknown"},
      "2-lp":       {"status": "green|red", "mode": "LIVE",
                     "value": 51234.5,      // current liquidity.usd
                     "prev": 55000.0,       // previous hourly snapshot (baseline)
                     "delta": -0.068},      // (value-prev)/prev, present when both known
      "3-holders":  {"status": "green|red", "mode": "LIVE|APPROX",
                     "value": 31.2,          // top-10 % (LIVE) — may be null in APPROX
                     "entry_value": 28.0,
                     "rise_pts": 3.2,        // LIVE only
                     "approx": {"sell_imbalance": 1.4, "liq_shrink_vs_entry": -0.03}}  // APPROX only
    },
    "entry_snapshot": {"priceUsd", "liquidity_usd", "fdv", "volume_h24",
                       "txns_h24_buys", "txns_h24_sells", "pairCreatedAt"},
    "lp_baseline": 55000.0, "liq_entry": 52000.0,
    "top10_entry": 28.0, "dev_baseline": {...} | null, "dev_source": "unknown|gt-pro",
    "source": "manual|auto",
    "source_reason": "manual search 'dogwifhat' → highest-liq pair"
                   | "feed=profiles+boosts score=5.0 reasons=[...] liq=$.. vol24=$.. buys/sells=../.."
  } ]
}
```

Frontend notes: current multiple = live price / entry_price (frontend can poll DexScreener
client-side or use last-cycle data in state.json's `log_entry`); "next sell: 50% at 4x"
label derivable from `next_rung` + `ladder`; days-held colour from `day_counter`
(green→amber day 10→14); lamp strip from `lamps` — render an APPROX/LIVE/GREY badge on
lamp 3 and lamp 1.

## history.json — closed positions

```jsonc
{
  "version": 1,
  "closed": [ {
    ...everything the position had at close (same fields as above)...
    "close_ts": 1797300000.0,
    "close_price": 0.22,               // USD at close
    "close_reason": "trail-stop|72h-no-2x|day-14-expiry|lamp-1|lamp-2|lamp-3|cex-listing",
    "close_mult": 1.93,                // close_price / entry_price
    "residual_value": 11.0,            // £ value of remaining units at close
    "plan_result": {
      "realised": 12.5, "residual_value": 11.0, "cost": 25.0,
      "pnl": -1.5,                     // realised + residual − cost
      "multiple": 1.93, "stake_out": false,
      "rungs_fired": ["r1-at-2x"], "win": false
    },
    "hold_result": {                   // would-have-held: same entry, no plan, 1 unit
      "hold_value": 48.25,             // cost * close_mult
      "cost": 25.0, "pnl": 23.25, "multiple": 1.93, "win": true
    }
  } ]
}
```

## watchlist.json — auto-select candidates + pending manual picks

```jsonc
{
  "version": 1,
  "generated_ts": 1797260000.0,
  "candidates": [ {                    // top 25 by score, deterministic tie-break
    "id": "solana:AUTO1", "symbol": "AUT", "chainId": "solana",
    "feed": "profiles" | "profiles+boosts",
    "score": 5.0, "reasons": ["ds-boost", "buy-skew 900/200", ...],
    "filter_fails": [], "passes": true,
    "liquidity_usd": 200000, "volume_h24": 50000, "fdv": 1000000,
    "pairCreatedAt": 1797237200.0, "boost_amount": 5,
    "priceUsd": 0.5, "url": "https://dexscreener.com/..."
  } ],
  "pending_manual": [                  // manual picks that didn't resolve into entries
    {"search": "term", "status": "unresolved", "reason": "..."}
  ]
}
```

## log.jsonl — append-only decision log (one object per line per cycle)

```jsonc
{
  "ts": 1797260000.0, "iso": "2026-12-14T15:00:00Z", "cycle": 12,
  "positions": [ {
    "id": "...", "symbol": "...", "price": 0.12, "mult": 1.05, "peak": 0.13,
    "day": 1.2, "next_rung": "r1-at-2x",
    "lamps": {"1-dev": "grey", "2-lp": "green", "3-holders": "green"},
    "actions": ["no action (1.05x, next rung: r1-at-2x)"]   // human-readable reason codes
  } ],
  "entries": [ {"id", "symbol", "source": "manual|auto", "reason", "entry_price"} ],
  "closes":  [ {"id", "symbol", "reason", "close_price", "plan_pnl", "hold_pnl"} ],
  "auto_select": [ {"id", "symbol", "entered": true|false, "why": [...] | [...fails]} ],
  "notes": [ {"pick", "detail"} ]
}
```

## flame.json — derived scoreboard (Page 1)

```jsonc
{
  "version": 1,
  "bankroll": 1012.5,               // 1000 + Σrealised(all incl live in-cycle) − Σstake_remaining(live)
  "sparkline": [ {"ts": 1797260000.0, "bankroll": 1012.5}, ... ],  // appended per cycle, last 500
  "stats": {
    "positions_open": 2, "positions_closed": 7,
    "wins": 3, "losses": 4, "win_rate": 0.4286,
    "avg_multiple_won": 3.21, "avg_loss_pnl": -14.2,
    "biggest_catch": {"symbol": "$XYZ", "multiple": 8.4},
    "plan_vs_hold": {"plan_total_pnl": 120.5, "hold_total_pnl": 310.0}
  }
}
```

## state.json — engine meta

```jsonc
{
  "version": 1,
  "last_cycle_ts": 1797260000.0,
  "cycle_count": 12,
  "feed_health": {
    "ds":     {"calls": 34, "errors": 0, "last_ok_ts": ..., "last_error": null},
    "gt_pro": {"calls": 2, "errors": 0, "last_ok_ts": ..., "last_error": null, "key_present": false}
  },
  "gt_pro_key_present": false,
  "lamps_mode": "LAMP1 grey / LAMP3 APPROX" | "LIVE",
  "config_echo": { ...full config minus internal keys... },
  "bankroll": 1012.5,
  "auto_entry_ts": [1797256400.0],   // rolling-1h auto-entry budget tracker
  "log_entry": { ...same object appended to log.jsonl... }
}
```

## cockpit/picks.json (input, engine-managed)

```jsonc
{ "picks": [ {"search": "dogwifhat"} | {"chainId": "solana", "tokenAddress": "EKpQ..."} ] }
```
Consumed picks are rewritten out after the entry cycle; unresolved ones stay.

---

# SCALP MODE additions (SCALP-1, 2026-12-14)

Scalp mode (`config.json → "mode": "scalp"`, usually with `--data-dir data_scalp`)
reuses the SAME six state files. Fields below are ADDITIVE — ladder mode never
writes them, scalp mode writes them alongside the shared fields. Field names are
STABLE (frontend codes against this). Full rule set: `docs/SCALP_DESIGN.md`.

## positions.json — scalp position (extra/changed fields)

```jsonc
{ ..., 
  "mode": "scalp",
  "stake": 25.0,                     // £ play size (scalp.play_size)
  "stake_net": 26.0,                 // £ stake + round-trip cost model (bankroll ledger key)
  "stake_remaining": 26.0,           // == stake_net until close (no partial sells in scalp)
  "units": 1.0,
  "realised": 0.0,                   // always 0 in scalp v1 (pnl banks at close)
  "peak_price": 0.30,
  "trail_armed": false,              // true once peak gain ≥ scalp.trail_arm_pct
  "series": {                        // ⭐ per-position metric history (last N evals, N=history_len)
    "price": [1.0, 1.02, 1.05],      // price per eval (entry first)
    "vol":   [5000, 6500],           // volume.h1 per eval
    "buys":  [40, 38],               // txns.h1.buys per eval
    "sells": [15, 17],               // txns.h1.sells per eval
    "ts":    [1797260000.0, ...]     // eval timestamps
  },
  "entry_cost_model": { ... },       // scalp_cost_breakdown at entry (see cost_model below)
  "cost_paid": 1.0,                  // £ round-trip cost booked at entry
  "last_decision": {                 // ⭐ the dynamic exit's latest verdict (live view)
    "ts": 1797260300.0, "action": "hold|take-profit|stop-loss|time-stop|trail-close",
    "target_pct": 0.11,              // the score-derived take target at this eval
    "gain": 0.05, "score": 0.17,
    "signals": {"momentum": 0.39, "pressure": 0.4, "dist_from_peak": -0.07,
                 "volume_trend": 0.0, "age": -0.08},   // normalised [−1,+1] (age [−1,0])
    "reasoning": "HOLD: +5.0% vs dynamic target +11.0% (score +0.17; ...)"  // ⭐ the product
  },
  "events": [ {"ts", "type": "entry|eval|trail-armed|close", "action", "price",
                "reasoning", ...} ]  // eval events appended every cycle
  // ladder-only fields (ladder, fired_rungs, day_counter, next_rung, no_2x_hours,
  // expiry_days, moonbag_fraction, trail_stop_pct, stake_out_mult) ride along
  // unused in scalp v1 — ignore them.
}
```

## history.json — closed scalp record (extra fields)

```jsonc
{ ...
  "close_ts": 1797260600.0,
  "close_price": 0.80,
  "close_mult": 0.80,
  "close_reason": "take-profit|stop-loss|time-stop|trail-close",  // ⭐ decision action
  "exit_reasoning": "STOP-LOSS: -20.0% vs entry ≤ −15% (peak 1.0, age 10min) — cut and rotate",
  "exit_decision": {                 // full structured decision at close
    "action": "stop-loss", "target_pct": -0.15, "gain": -0.20, "score": -0.31,
    "signals": {...}, "components": {"ror", "atr", "pressure_ratio", "vol_trend",
      "dist_from_peak", "age_min", "peak", "round_trip_cost",
      "expected_remaining"?, "fee_hurdle"?, "remaining_to_target"?},
    "reasoning": "..."
  },
  "cost_model": {
    "round_trip": { "stake", "fee_per_leg", "slippage_per_leg", "tip_per_leg",
                     "legs", "fee_pct_total", "slippage_pct_total", "pct_cost_total",
                     "tip_total", "round_trip_total", "round_trip_pct_of_stake" },
    "entry_paid": 1.0,               // £ booked at entry
    "exit_paid": 0.62,               // £ booked at close (% share scales with value)
    "total_paid": 1.62               // ⭐ fee drag for this rotation
  },
  "plan_result": {                   // scalp net math (costs INCLUDED)
    "realised": 0.0, "gross_value": 20.0, "cost": 25.0,
    "fees_paid": 1.62,               // entry + exit
    "pnl": -6.62,                    // gross_value − cost − fees_paid
    "multiple": 0.80, "win": false
  },
  "hold_result": {                   // same trade, same round trip, held
    "hold_value": 20.0, "cost": 25.0, "fees_paid": 1.0, "pnl": -6.0,
    "multiple": 0.80, "win": false
  }
}
```

## log.jsonl — scalp cycle line (extra fields)

```jsonc
{ "ts", "iso", "cycle", "mode": "scalp",
  "positions": [ {
    "id", "symbol", "price", "mult", "peak",
    "age_min": 10.0, "trail_armed": false, "evals": 3,
    "target_pct": 0.11, "score": 0.17,          // null when no price
    "actions": ["HOLD: +5.0% vs dynamic target ..."]  // ⭐ the reasoning, human-readable
  } ],
  "entries": [ {"id", "symbol", "source": "auto", "reason", "entry_price",
                 "cost_model": { ...round_trip breakdown... }} ],
  "closes":  [ {"id", "symbol", "reason", "close_price", "gain", "hold_min",
                 "reasoning": "...",                // ⭐ WHY it exited
                 "pnl", "fees_paid", "cost_model": {...}} ],
  "auto_select": [ ...same as ladder... ], "notes": [] }
```

## flame.json — scalp stats (extra keys in `stats`)

```jsonc
"stats": {
  "positions_open", "positions_closed", "wins", "losses", "win_rate",
  "rotation_count": 12,             // == positions_closed (rotations completed)
  "avg_hold_minutes": 18.4,         // mean (close_ts − entry_ts) / 60
  "fee_drag_total": 13.2,           // £ total cost_model.total_paid, closed rotations
  "fee_drag_open": 3.0,             // £ entry-side cost booked on live positions
  "fee_drag_cumulative": 16.2,      // closed + open
  "avg_multiple_won", "avg_loss_pnl", "biggest_catch",
  "close_reason_counts": {"take-profit": 7, "stop-loss": 3, "time-stop": 2},
  "plan_vs_hold": {"plan_total_pnl", "hold_total_pnl"}
}
```

**Bankroll (scalp):** `bankroll = bankroll_start + Σclosed plan_result.pnl −
Σlive stake_net`. Ties to the penny (costs netted on both legs).

## state.json — scalp extra

`"mode": "scalp"` at the top level. `auto_entry_ts` budget uses
`scalp.max_auto_entries_per_hour` (default 12/hr). `--loop` interval defaults to
`scalp.cycle_seconds` (default 300).

## Config block (echoed in state.json config_echo)

`"mode": "ladder"|"scalp"` + the full `"scalp": {...}` block (play_size,
max_positions, cycle_seconds, filters, exit weights/norms, costs) — see
`docs/SCALP_DESIGN.md` §Config keys.

---

## Engine behaviour notes (matters for BUILD-3)

- **Entry cycle:** a position entered THIS cycle is evaluated against its entry snapshot
  (not the same-cycle batch quote) and lamp-3 APPROX is suppressed for that first cycle —
  it's baseline capture, not a signal. So day-0 positions always show green lamps.
- **`cycle_count` in state.json** counts `--once` invocations within one process run
  (always 1 for cron); `log.jsonl` line count is the true cycle counter for the frontend.
- **Sparkline** grows one point per cycle (max 500 kept).
- **close_reason values:** `trail-stop`, `72h-no-2x`, `day-14-expiry`, `lamp-1`, `lamp-2`,
  `lamp-3`, `cex-listing`.