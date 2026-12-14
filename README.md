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
  config.json      # bankroll, play size, filters, ladder, intervals, data_dir
  picks.json       # manual picks: append {"search": "tokenname"} — consumed on entry
  RULES.md         # plain-English source of truth for every rule
  run_engine.bat   # wrapper the scheduler calls (one cycle, logs to data/run.log)
  engine/          # config.py feeds.py rules.py engine.py __main__.py  (stdlib + requests)
  data/            # LIVE STATE (tracked): positions/history/watchlist/flame/state.json, log.jsonl, SCHEMA.md
  web/             # static frontend (index.html + css/ + js/), no build step
  tests/           # 37 offline tests (no network)
  docs/            # ENGINE_REPORT.md, FRONTEND_REPORT.md, DEPLOY_REPORT.md, DATA_SOURCES.md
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

Registered task **CockpitEngine** runs `run_engine.bat` hourly:

```bat
schtasks /create /f /tn "CockpitEngine" /tr "C:\Work\cockpit\run_engine.bat" /sc hourly
schtasks /run /tn "CockpitEngine"     :: trigger now (verify)
schtasks /query /tn "CockpitEngine" /v /fo list
schtasks /end /tn "CockpitEngine"     :: stop a running instance
schtasks /delete /tn "CockpitEngine" /f
```

### Env key (optional)

`CG_PRO_API_KEY` (Coingecko Demo key, free) lights up lamp 1 (dev, LIVE) and lamp 3
(holder concentration, LIVE). Keyless the engine degrades gracefully: lamp 1 GREY,
lamp 3 APPROX. Slot: edit `run_engine.bat` (between quotes) or set a user env var.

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
`data/*.json` are tracked (they're the live dashboard state); `run.log`,
`__pycache__/`, and `_emptytest_*/` scratch dirs are ignored.
