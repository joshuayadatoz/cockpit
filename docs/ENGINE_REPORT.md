# ENGINE_REPORT.md — COCKPIT v1 BUILD-2 (the engine)

> BUILD-2, 2026-12-14. Paper-trading (DEMO MODE) memecoin exit dashboard engine.
> £1,000 virtual bankroll, £25 plays, max 8 positions. Engine + state files + tests only.
> Frontend (BUILD-3) and deploy (BUILD-4) come after.
> Feed spec: `DATA_SOURCES.md` (BUILD-1). Rules source: `coin_J_exit_fix.md` §1.4 + (a).

---

## 1. File layout

```
C:\Work\projectsearch\cockpit\
  config.json              # bankroll, play size, max positions, auto-select, filters, intervals
  picks.json               # manual picks (engine consumes resolved picks automatically)
  RULES.md                 # plain-English encoding of every rule — the source of truth
  engine\
    __init__.py
    config.py              # config.json loader (defaults + deep merge), CG_PRO_API_KEY env slot
    feeds.py               # DexScreener (primary, keyless) + CG Pro /info + GT list; pair normaliser; CEX heuristic
    rules.py               # PURE rule engine: ladder, stake-out, trail, time rules, lamps, close math
    engine.py              # orchestration: cycle, picks resolution, auto-select, state I/O, flame, CLI
    __main__.py            # `python -m engine` entry
  data\
    positions.json  history.json  watchlist.json  flame.json  state.json  log.jsonl
    SCHEMA.md              # stable field contract — BUILD-3 codes against this
  tests\
    test_rules.py          # 33 offline rule-engine unit tests (synthetic series)
    test_engine.py         # 4 offline integration tests (fake fetcher, full cycle, no network)
C:\Work\projectsearch\
  ENGINE_REPORT.md         # this file
  STATE_ORCH_BUILD.md      # relay checkpoint (BUILD-1 + BUILD-2 sections)
```

Pure stdlib + `requests` only. No framework.

## 2. How to run

```bat
cd /d C:\Work\projectsearch\cockpit

:: single cycle (cron / GitHub Actions friendly)
"C:\Program Files\Python312\python.exe" -m engine --once

:: local daemon, hourly
"C:\Program Files\Python312\python.exe" -m engine --loop --interval 3600

:: flags
--config <path>        (default: cockpit/config.json next to engine/)
--data-dir <path>      (override data dir — tests/smoke/parallel instances)
--no-auto              (disable auto-select for this run)

:: tests (offline, no network)
"C:\Program Files\Python312\python.exe" -m unittest discover -s tests -v

:: optional GT Pro key (lamps 1 LIVE + 3 LIVE; engine degrades gracefully without)
set CG_PRO_API_KEY=<demo key>
```

- `--once` runs one full cycle and exits 0. `--loop` sleeps `interval − cycle_time`.
- Adding a manual pick: append `{"search": "tokenname"}` or `{"chainId": "...", "tokenAddress": "..."}`
  to `picks.json`. Consumed picks are rewritten out after the entry cycle.

## 3. State-file schema summary (full detail in cockpit/data/SCHEMA.md)

| File | Contents |
|---|---|
| `positions.json` | live positions: entry record, units/stake_remaining/realised, peak_price, fired_rungs, stake_out, trail_armed, day_counter, next_rung, full lamp states (status+mode+values), entry_snapshot, source+reason |
| `history.json` | closed positions: everything at close + close_ts/price/reason/mult + **plan_result vs hold_result** (the FLAME proof metric) + full decision trail in `events` |
| `watchlist.json` | top-25 auto-select candidates (score, reasons, filter_fails, passes, metrics) + pending manual picks |
| `log.jsonl` | append-only per-cycle decision log: per-position actions (incl "no action" with reason codes), entries, closes, auto-select why-lists |
| `flame.json` | bankroll, sparkline (1 point/cycle, last 500), stats: win rate, avg multiple won, avg loss, biggest catch, plan-vs-hold totals |
| `state.json` | engine meta: last_cycle_ts, cycle_count, feed health (ds/gt_pro calls+errors), key-present flags, config echo, auto_entry_ts budget tracker, log_entry |

Key stable IDs: position `id` = `chainId:tokenAddress`. Close reasons:
`trail-stop | 72h-no-2x | day-14-expiry | lamp-1 | lamp-2 | lamp-3 | cex-listing`.

## 4. Rule reconciliation decisions (documented in RULES.md)

1. **5x stake-out = bookkeeping event, not a unit sale.** On first touch of 5x, `stake_out=true`,
   position cost basis → £0 (free roll), its own logged event. The 2x/4x rungs still sell units
   per the ladder — selling another fraction at 5x would double-count the same price zone.
   Gap-jump 1x→5.1x in one cycle fires r1, r2, then stake-out, in order.
2. **Rungs fire on current price ≥ mult×entry, ascending, gap-safe, once each** (stored in
   `fired_rungs`). A drop below a fired rung never re-fires.
3. **Moonbag trail arms only after the 10x rung fires.** Before that the moonbag has no stop
   (the trail protects the jackpot tail only). Trail close at `price ≤ peak × (1 − 0.40)`
   (inclusive boundary).
4. **Day counter measures from entry_ts** (engine buy time), not pairCreatedAt. Pair age is
   stored on the position and used by the auto-select freshness filter instead.
5. **Check order per cycle:** price/peak → rungs → stake-out → trail → 72h → day-14 → lamps
   (1→2→3) → CEX. First close wins; all lamp reds recorded, only the first closes.
6. **Lamp 2 baseline rolls forward hourly** (now vs previous snapshot), per the spec's
   "hourly snapshot" wording — not vs entry.
7. **Lamp 3 keyless APPROX:** red when sells ≥ 2× buys (h24) OR liq shrinks ≥15% vs entry.
   Lamp carries `mode: LIVE|APPROX` for the frontend badge.
8. **Entry-cycle protection:** a position entered THIS cycle is evaluated against its entry
   snapshot and lamp-3 APPROX is suppressed that first cycle (baseline capture, not signal).
   This was found in live smoke — WIF "closed" on its entry cycle from a same-cycle liq diff.
9. **CEX heuristic (rough, v1):** DS symbol search per live position; flag on canonical CEX
   stable quote address (0x-prefixed matched both ways) or CEX-ish quote symbol on a known
   CEX dexId. Can false-positive on lookalike symbols — logged with evidence.
10. **Bankroll = 1000 + Σrealised (closed + live in-cycle) − Σstake_remaining(live).**
    Stake-out positions cost 0. Ties verified to the penny in smoke + unit tests.
11. **hold_result** = same entry, 1.0 unit, no ladder/stake-out/lamp, valued at the SAME close
    price. Recorded on every closed position.
12. **Auto-select budget** persists in state.json (`auto_entry_ts`, rolling 1h, default 2/hr);
    deterministic scoring (RULES.md §7), ties broken by tokenAddress.

## 5. Test results

```
Ran 37 tests in 0.066s — OK   (33 rule unit tests + 4 engine integration tests, all offline)
```
Coverage: each rung fires once at right multiple + gap-jump ordering; full ladder math
(12.5/18.75/33.75 → 65.0 realised, units → 0.10); peak tracking; 5x stake-out once +
precedence with 4x rung; trail armed-only-after-10x + 40% floor + boundary; 72h rule +
spared-if-rung-fired; day-14 expiry + boundary; lamp-2 −20% + rolling baseline; lamp-3 LIVE
+5pts (4.9 green / 5.0 red) + APPROX imbalance + APPROX shrink + entry-cycle suppression;
lamp-1 dev drop / rotation / stable / keyless grey; plan-vs-hold math; free-roll framing;
bankroll arithmetic incl stake-out; close priority (expiry > lamp); no-price skip;
no-action logging; pair normalisation (string casts, ms→s); CEX heuristic; full fake-feed
engine cycles (entry, picks consumption, lamp-2 close → history, flame ties, auto-select
with reason, all-files-valid-JSON).

## 6. Live smoke result (real DexScreener, 2 cycles, 2026-12-14)

Picks: `dogwifhat` + `popcat`; auto-select ON.

- **Cycle 1:** 3 entries — POPCAT (manual search, $0.0531), $WIF (manual search, $0.1115),
  Punch (auto, base chain, score 2.0, reason logged: vol≥250k/fresh 1.5h/fdv≤10M,
  liq $83.8k, buys/sells 1444/1029). Bankroll £925 (3×£25 at cost). 0 closes (entry-cycle
  protection held — no false same-cycle lamp close). DS: 13 calls, 0 errors.
- **Cycle 2:** WIF closed `lamp-2` (hourly liq snapshot diff ≤ −20% — genuine DS liquidity
  move between cycles), plan_pnl +£0.02 / hold_pnl +£0.02 (flat coin, both tie). Bankroll
  £950. POPCAT + Punch "no action (1.00x, next rung: r1-at-2x)". Watchlist: 25 scored
  candidates with pass/fail reasons. Sparkline: 2 points.
- **Tie check:** realised 0.00 + open cost 50.00 → calc £950.00 = flame file £950.00. ✓
- All 6 state files + SCHEMA.md well-formed JSON; picks.json consumed correctly.
- Keyless degradation confirmed: lamp 1 grey (`dev_source: unknown`), lamp 3 APPROX,
  `state.json` says `lamps_mode: "LAMP1 grey / LAMP3 APPROX"`, gt_pro calls 0.

(Note: WIF's entry-cycle lamp-3 false-close in the first smoke run is what motivated
decision #8; the final smoke run is post-fix and clean.)

## 7. What BUILD-3 (frontend) needs to know

1. **Code against `cockpit/data/SCHEMA.md`** — field names are the contract.
2. Bankroll headline: `flame.json → bankroll`. Sparkline: `flame.json → sparkline[]`.
3. Position card: `next_rung` + `ladder[]` for the "next sell" label; `day_counter` for the
   expiry colour (green→amber day 10→14); `peak_price` + `trail_armed` for the
   "🤖 ARMED: trailing 40% from X" line; multiple = live price / `entry_price` (poll DS
   client-side or lag one cycle behind state.json).
4. Lamp strip: `lamps["1-dev"|"2-lp"|"3-holders"]` — render mode badges: lamp 1 GREY when
   keyless, lamp 3 APPROX vs LIVE. `lamps["3-holders"].approx` has the proxy numbers.
5. FLAME page proof metric: history entries carry both `plan_result` and `hold_result`;
   `flame.stats.plan_vs_hold` has the running totals.
6. Watchlist page: `watchlist.candidates` (sorted by score desc) with `reasons` /
   `filter_fails` — show WHY each surfaced.
7. Decision trail: `log.jsonl` last N lines = per-cycle human-readable actions.
8. Feed health / key status for a status row: `state.json → feed_health`,
   `gt_pro_key_present`, `lamps_mode`.

## 8. Open items for BUILD-4 (deploy)

- **Scheduling:** `--once` per hour via cron/Task Scheduler/GitHub Actions; or `--loop
  --interval 3600` as a daemon. `--once` is idempotent-safe per cycle but state files are
  NOT locked — don't run two instances on the same data dir.
- **CG_PRO_API_KEY:** set as env var for the scheduled job to light up lamps 1+3 LIVE
  (Coingecko Demo key, free). Engine picks it up automatically; no code change.
- **Static hosting:** data/ is plain JSON — BUILD-3 can fetch relatively if the page is
  served from cockpit/ (or copy data/ next to the HTML).
- **Log rotation:** `log.jsonl` grows ~1 line/hour (~8.8k lines/yr, small); sparkline caps
  at 500 points; watchlist capped at 25. Fine for v1; trim log.jsonl yearly if desired.
- **Windows quirks honoured:** scripts are file-based, no `tail`, output redirect-friendly.
- **First-run bootstrap:** empty data dir works — files are created on cycle 1.

## 9. Known rough edges (honest, also in RULES.md §9)

- CEX heuristic is symbol-based → lookalike collisions possible (logged with evidence).
- Lamp-3 APPROX is a flow/liquidity proxy for holder concentration.
- Paper fills at polled price, no slippage/fees (demo mode; £25 caps damage).
- `state.json → cycle_count` counts per-process invocations (cron = always 1); true cycle
  count = log.jsonl line count.
- GT list endpoints (secondary feed) are implemented in feeds.py (`gt_search_pools`) but
  not wired into the hourly cycle — DS covers everything v1 needs; GT list is available
  for BUILD-4/future cross-checks.