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

## Engine behaviour notes (matters for BUILD-3)

- **Entry cycle:** a position entered THIS cycle is evaluated against its entry snapshot
  (not the same-cycle batch quote) and lamp-3 APPROX is suppressed for that first cycle —
  it's baseline capture, not a signal. So day-0 positions always show green lamps.
- **`cycle_count` in state.json** counts `--once` invocations within one process run
  (always 1 for cron); `log.jsonl` line count is the true cycle counter for the frontend.
- **Sparkline** grows one point per cycle (max 500 kept).
- **close_reason values:** `trail-stop`, `72h-no-2x`, `day-14-expiry`, `lamp-1`, `lamp-2`,
  `lamp-3`, `cex-listing`.