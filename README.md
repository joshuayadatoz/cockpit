# COCKPIT — paper-trading memecoin exit dashboard (DEMO MODE)

A demo-mode trading cockpit for memecoin exits. A rule engine runs hourly against
DexScreener data, takes **£1,000 virtual** bankroll in **£25 plays** (max 8 positions),
manages a ladder out (2x/4x/10x + 5x stake-out + 10x moonbag trail), and a static
dashboard renders 4 pages: 🔥 FLAME, 📈 POSITIONS, 👀 WATCHLIST, 📜 LOG.

**All money is virtual.** £ = virtual (bankroll, stakes, P&L). $ = USD feed prices
(entry/peak/current, liq, vol, fdv). No exchange, no wallet — paper fills at polled price.

## Layout

```
cockpit/
  picks.json       # manual picks: append {"search": "tokenname"} — consumed on entry
  RULES.md         # plain-English source of truth for every rule
  run_engine.bat   # scheduler wrapper: LADDER cycle (logs to data/run.log)
  run_engine_scalp.bat # scheduler wrapper: SCALP cycle (logs to data_scalp/run.log)
  config.json      # ladder instance config (mode: ladder, data/)
  config_scalp.json # scalp instance config (mode: scalp, data_scalp/)
  engine/          # config.py feeds.py rules.py engine.py __main__.py  (stdlib + requests)
  data/            # LADDER LIVE STATE (tracked): positions/history/watchlist/flame/state.json, log.jsonl, SCHEMA.md
  data_scalp/      # SCALP LIVE STATE (tracked, same 6 files)
  web/             # static frontend (index.html + scalp.html + css/ + js/), no build step
  tests/           # 64 offline tests (no network): 37 ladder + 27 scalp
  docs/            # ENGINE_REPORT.md, FRONTEND_REPORT.md, DEPLOY_REPORT.md, DATA_SOURCES.md, SCALP_DESIGN.md
```

## Run the engine

```bat
cd /d C:\Work\cockpit

:: one cycle (what the scheduler runs)
"C:\Program Files\Python312\python.exe" -m engine --once

:: local daemon, hourly
"C:\Program Files\Python312\python.exe" -m engine --loop --interval 3600

:: flags
--config <path>    default: config.json next to engine/
--data-dir <path>  override data dir (smoke/parallel instances)
--no-auto          disable auto-select for this run
```

`--once` exits 0 per cycle. State files are NOT locked — don't run two instances
against the same data dir.

### Scheduler (Windows Task Scheduler)

Two scheduled tasks (both interactive-only — the box must be logged on):

- **CockpitEngine** — ladder, every 15 min → `run_engine.bat` → `data/`
- **CockpitScalp** — scalp, every 5 min → `run_engine_scalp.bat` → `data_scalp/`

```bat
schtasks /create /f /tn "CockpitEngine" /tr "C:\Work\cockpit\run_engine.bat" ^
  /sc minute /mo 15 /ru Joshua /rl limited /it
schtasks /create /f /tn "CockpitScalp" /tr "C:\Work\cockpit\run_engine_scalp.bat" ^
  /sc minute /mo 5 /ru Joshua /rl limited /it
schtasks /run /tn "CockpitScalp"      :: trigger now (verify)
schtasks /query /tn "CockpitScalp" /v /fo list
schtasks /end /tn "CockpitScalp"      :: stop a running instance
schtasks /delete /tn "CockpitScalp" /f
```

DexScreener politeness: call spacing (1.1s) is enforced **per process**, so the
two instances don't coordinate. Worst case they overlap ~9 DS calls within a few
seconds of each other; the ladder's 15-min cycle is one burst, scalp's is another
(~108 calls/hr combined, well under any sane rate limit). Fine at this scale.

### Env key (optional)

`CG_PRO_API_KEY` (Coingecko Demo key, free) lights up lamp 1 (dev, LIVE) and lamp 3
(holder concentration, LIVE). Keyless the engine degrades gracefully: lamp 1 GREY,
lamp 3 APPROX. Slot: edit `run_engine.bat` (between quotes) or set a user env var.

## ⚡ SCALP MODE

A second strategy running **in parallel** with the ladder — its own config
(`config_scalp.json`), its own data dir (`data_scalp/`), its own 5-min scheduled
task. Full rule set in **`docs/SCALP_DESIGN.md`**; field contract in
`data/SCHEMA.md` §SCALP MODE additions.

The idea: £25 fresh entry on young movers (1–24h) → a **dynamic exit** decides
when to take. The bot scores live market state (rate-of-rise, buy/sell pressure,
distance from peak, volume trend, move age) and targets
`clamp(8% + 22%×score, 3%, 40%)` — fading moves get taken at ~+5%, rockets ride
toward +30%. Backstops: −15% stop, 30-min no-progress time-stop, +10%-armed
trail (close at 35% off peak). Exits free slots → intake rotates in new entries.
Every decision logs **why** in plain English (the reasoning is the product), and
a round-trip **cost model** (DEX fee ×2 legs + slippage + tips ≈ £1.00 on £25)
is applied and tracked per trade — the fee-drag veto closes positions when the
remaining move can't pay the toll.

```bat
:: manual scalp cycle (what the scheduler runs)
cd /d C:\Work\cockpit
"C:\Program Files\Python312\python.exe" -m engine --once --config config_scalp.json --data-dir data_scalp

:: local daemon (interval defaults to scalp.cycle_seconds = 300)
"C:\Program Files\Python312\python.exe" -m engine --config config_scalp.json --data-dir data_scalp --loop
```

**Scoreboard:** `http://100.65.239.116:8090/web/scalp.html` — compounding
bankroll + sparkline, rotations, avg hold, win rate, THE TOLL fee-drag panel,
how rotations end, plan-vs-hold, live positions + rotation history with the
🤖 "why the bot decided" block per trade. The ladder dashboard gets a ⚡ SCALP
tab too; scalp.html has a LADDER button back over.

### Tuning knobs (config_scalp.json → "scalp")

- **`min_evals` (default 2) — first thing to touch.** At 5-min spacing the
  fee-drag veto can fire on the 2nd eval using a 2-point extrapolation —
  works as designed (cuts losses on fading entries) but is a bit
  trigger-happy. Suggested: **3–4** so it needs a longer read before vetoing.
- **`fee_drag_margin` (0.5)** — raise to make the veto stricter (more upside
  needed to keep holding); lower to make it fire sooner.
- **`cycle_seconds` (300)** — scalp cadence. Also update the CockpitScalp task
  repeat interval if you change it here (`--loop` honours this key; the task
  runs `--once` on its own schedule).
- Wipe-or-keep the flame: `data_scalp/` ships with the smoke-run history
  (bankroll £946.30, 4 closed rotations) as the starting flame. To start
  clean, delete the 6 JSON files in `data_scalp/` (next cycle recreates them).
- Everything else (stops, targets, trail, weights, costs, filters) is in
  `docs/SCALP_DESIGN.md` §5.

## Serve the frontend

```bat
cd /d C:\Work\cockpit
"C:\Program Files\Python312\python.exe" -m http.server 8090
:: open http://127.0.0.1:8090/web/
```

### Data-path convention (critical)

The page fetches the 6 data files from a data dir resolved in this order:

1. `?data=<path>` URL param (persisted to localStorage)
2. `../data/` — the DEFAULT: serve the repo root, open `/web/`, data sits next to web/ ✅
3. auto-fallback `./data/` — data folder copied inside web/ (alternative layout)

Hosting = serve **this folder as web root** → site at `/web/`, data at `/data/`. Zero copy.

## Demo-mode rules (summary — full detail in RULES.md)

- £25/play, max 8 positions; manual picks (picks.json) + hourly auto-select (≤2/hr,
  scored watchlist filters: liq $30k–$5M, age 1–72h, vol24 ≥$50k, buys/sells ≥1.1).
- **Ladder out:** sell 50% at 2x, 25% at 4x, 15% at 10x (rungs fire once, gap-safe).
- **5x stake-out:** first touch of 5x → stake returns to bankroll (free roll, bookkeeping).
- **Moonbag:** 10% rides; trail arms after 10x — close at 40% below peak.
- **Time rules:** close if no 2x within 72h; expire at day 14 (from entry).
- **Death lamps:** ① dev wallet moves/drops (needs key, else GREY) ② LP drains ≥20%
  (hourly snapshot diff) ③ holders concentration (LIVE with key / APPROX sells≥2×buys
  or liq shrinks ≥15% keyless) → close. CEX listing heuristic closes.
- **Proof metric:** every closed position records `plan_result` (what the machine did)
  vs `hold_result` (what holding 1 unit would have done) — the FLAME scoreboard.

## Tests

```bat
cd /d C:\Work\cockpit
"C:\Program Files\Python312\python.exe" -m unittest discover -s tests -v
:: Ran 37 tests — OK (all offline)
```

## Git

Repo: `github.com/joshuayadatoz/cockpit` (public — product demo, shareable).
`data/*.json` and `data_scalp/*.json` are tracked (they're the live dashboard
state — both flames ship with the repo); `run.log` (both data dirs),
`__pycache__/`, and `_emptytest_*/` scratch dirs are ignored.
