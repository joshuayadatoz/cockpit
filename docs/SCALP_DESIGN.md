# SCALP_DESIGN.md — SCALP MODE (Rung 1): the rule set in plain English

> SCALP-1, 2026-12-14. Adds a scalp strategy to the existing cockpit engine
> (extend, not rebuild). Ladder mode STAYS — `"mode": "ladder"` is the default
> and the ladder path is byte-for-byte behaviour-compatible (37 tests green).
> The #1 requirement (Josh's corrective): **the exit is DYNAMIC, not a fixed
> +20%** — the bot reads live market conditions and DECIDES when to take, and
> logs WHY. Fixed 20% is only a sanity ceiling. This file is the source of
> truth; the code is `engine/rules.py` (pure scalp functions) +
> `engine/engine.py` (`run_scalp_cycle`). Field contract: `data/SCHEMA.md`
> §"SCALP MODE additions".

---

## 0. How to run both modes

```bat
:: LADDER (unchanged) — repo root config, data/ dir, 15-min Task Scheduler
cd /d C:\Work\cockpit
"C:\Program Files\Python312\python.exe" -m engine --once

:: SCALP (parallel instance) — scalp config + separate data dir
"C:\Program Files\Python312\python.exe" -m engine --config config_scalp.json --data-dir data_scalp --once
"C:\Program Files\Python312\python.exe" -m engine --config config_scalp.json --data-dir data_scalp --loop
```

- `"mode": "ladder" | "scalp"` is a top-level config key. `run_cycle`
  dispatches to `run_scalp_cycle` when mode is scalp; everything else (state
  I/O, feeds, auto-select scan, flame sparkline) is shared.
- **Parallel-instance layout:** engine files are NOT locked per data dir — run
  one instance per data dir. `config_scalp.json` = the root config with
  `"mode": "scalp"` + `"data_dir": "data_scalp"` (the `scalp` block merges over
  the defaults in `engine/config.py`, so you only need to override what you
  tune). Don't run two instances on the same data dir (no file locks).
- `--loop` interval: `--interval N` wins; else scalp mode uses
  `scalp.cycle_seconds` (default 300 = 5 min); else `poll_interval_sec`.
- Feed politeness unchanged: DS calls spaced 1.1s; a 5-min cycle ≈ 3,700
  calls/day worst case — fine.

### 0.1 Production layout (SCALP-3, deployed)

Two Task Scheduler tasks, both **interactive-only** (box must be logged on):

| Task | Cadence | Wrapper | Config | Data dir |
|---|---|---|---|---|
| `CockpitEngine` | every 15 min | `run_engine.bat` | `config.json` (mode: ladder) | `data/` |
| `CockpitScalp` | every 5 min | `run_engine_scalp.bat` | `config_scalp.json` (mode: scalp) | `data_scalp/` |

- The 1.1s DexScreener spacing is **per process** (`feeds.Feeds` instance state)
  — the two instances don't coordinate. Worst case they overlap ~9 calls within
  a few seconds; combined ≈108 DS calls/hr across both instances. Polite enough
  at this scale (the ladder task alone was already accepted).
- `data_scalp/` is **tracked in git** like `data/` (the JSON state files are the
  live dashboard/flame); only `data_scalp/run.log` is ignored.
- Scoreboard: `http://100.65.239.116:8090/web/scalp.html` (reads `../data_scalp/`
  via `SCALP_DATA_DIR_DEFAULT` in `web/js/scalp.js`; override with `?data=<dir>`).
- Front tuning knob from the smoke run: `min_evals` 2 → 3–4 (the fee-drag veto
  is slightly trigger-happy on 2-point extrapolation at 5-min spacing).
- Recreate the tasks (from a command prompt):
  `schtasks /create /f /tn "CockpitScalp" /tr "C:\Work\cockpit\run_engine_scalp.bat" /sc minute /mo 5 /ru Joshua /rl limited /it`

## 1. Entry (rotation intake)

Reuses the auto-select scan (DS token-profiles + boosts → batched
`/tokens/v1` enrichment → deterministic score, RULES.md §7). Scalp differences:

- **Freshness:** `scalp.filters` merges OVER `auto_select_filters`. Default age
  window **1–24h** (vs ladder's 1–72h) — scalp wants FRESH movers.
  Liq cap lowered to $2M default. All filter keys configurable.
- **Score floor:** `scalp.min_score` (default 2.0) — below it the candidate is
  logged with the reason but not entered.
- **Intake rate:** `scalp.max_entries_per_cycle` (default 2) and
  `scalp.max_auto_entries_per_hour` (default 12, rolling 1h, persisted in
  state.json `auto_entry_ts`). Intake runs AFTER exits each cycle, so a
  rotation frees a slot and refills it the same cycle.
- **Book size:** `scalp.max_positions` (default 4; 3–5 suggested — rotation
  means most cycles hold 1–2). `scalp.play_size` £25 per rotation.
- Entry record: `make_scalp_position` — shared shape + `mode`, `stake_net`
  (stake + round-trip cost), `series` (metric history seed), `entry_cost_model`,
  `cost_paid`, `last_decision`. WHY is logged per entry (feed, score, metrics).

## 2. ⭐ The dynamic exit (the core)

### 2.1 What the bot accumulates

Every cycle, per position, `scalp_push_metrics` appends to `pos.series`
(bounded, `scalp.history_len` = 20): **price, volume.h1, txns.h1.buys,
txns.h1.sells, ts**. This is what makes rate-of-rise and volatility computable
across cycles instead of snapshot-blind.

### 2.2 Signals (all normalised toward [−1, +1]; age toward [−1, 0])

| Signal | Raw input | Normalisation (default `norms`) | Reads |
|---|---|---|---|
| momentum | rate-of-rise: % move over the last `evals_per_signal` (2) steps | ÷ 0.05 (±5% per window = full ±1) | accelerating vs fading |
| pressure | buy/sell txns ratio over the same window: (buys−sells)/sells ÷ 1.0 | ratio 2:1 → +1, 1:1 → 0, sellers win → −1 | demand skew |
| dist_from_peak | fraction below `peak_price`; **neutral 0 when AT peak** | ÷ 0.25 (25% below peak = full −1) | how much of the move is intact |
| volume_trend | last h1 volume vs mean of prior evals (needs ≥3 evals; flat = 0) | ÷ 2.0 | crowd arriving vs leaving |
| age | minutes since entry ÷ 120, clamped [0,1], negated | 120 min old = full −1 | move wear |

Volatility (ATR-like): mean absolute % step across the series (needs ≥3
points). Reported in the decision `components` for the log; not in the score
(v1 keeps the math simple — it's available for tuning later).

### 2.3 The math (deterministic, unit-tested)

```
score  = Σ wᵢ·sᵢ / Σ wᵢ            weights: momentum 1.0, pressure 0.6,
                                     dist_from_peak 0.8, volume_trend 0.4, age 0.4
target = clamp(target_base + target_span × score, floor, ceiling)
       = clamp(0.08 + 0.22 × score, 0.03, 0.40)
```

- score −1 (everything fading) → target = floor +3%; score 0 → +8% (base);
  score +1 (rocket) → +30%; ceiling +40% hard cap. **A fading move gets taken
  at ~+5%; a strong one rides toward +25–30%.** Same engine, different
  situations — that's Josh's corrective.
- Warm-up: < 2 evals recorded → hold (entry cycle).

### 2.4 Check order (first close wins; ALL logged with reasoning)

1. **trail-close** — armed once peak gain ≥ `trail_arm_pct` (+10%); closes when
   price ≤ peak × (1 − `trail_drawdown_pct` 35%). Checked FIRST so an armed
   collapse reports its give-back story ("rode to +20%, gave back 35%")
   instead of being mislabelled a stop-loss.
2. **stop-loss** — gain ≤ −`stop_loss_pct` (−15%) → cut and rotate.
3. **time-stop** — age ≥ `time_stop_minutes` (30) with gain < `time_stop_flat_pct`
   (+1%) → no progress, rotate out.
4. **take-profit** — gain ≥ dynamic target → take it.
5. **fee-drag veto** — still below target, but the expected remaining move
   (recent rate-of-rise extrapolated linearly over `fee_drag_horizon_evals` = 4
   evals) is less than the round-trip toll × (1 + `fee_drag_margin` 50%):
   the upside doesn't pay the toll → **take now anyway**. This is the "don't
   hold past the point the toll eats it" rule.
6. **hold** — momentum intact, target not reached, toll payable.

Every decision returns `{action, target_pct, gain, score, signals, components,
reasoning}` — the reasoning string is human-readable and lands in
`positions.json → last_decision`, `history.json → exit_reasoning/exit_decision`,
and the per-cycle `log.jsonl` line. **The reasoning is the product.**

## 3. Cost model (the honesty layer)

Per rotation, at stake S (£25 default):

```
round_trip = (dex_fee% + slippage%) × S × 2 legs + tip £ × 2 legs
           = (0.30% + 0.50%) × 25 × 2 + 0.30 × 2  =  £1.00  (4% of stake)
```

- Applied on **entry AND exit**: entry side (£0.50 + £0.30 tips = booked into
  `cost_paid`, `stake_net` = stake + round_trip) at entry; exit side
  (`pct_cost_total × close_mult + exit-leg tips`) at close. The % share scales
  with the exit value; tips are fixed £.
- `plan_result.pnl = gross_value − stake − entry_share − exit_share` — realised
  P&L and the flame bankroll **net it**:
  `bankroll = bankroll_start + Σclosed pnl − Σlive stake_net` (ties to the penny).
- Logged per trade: `cost_model {round_trip breakdown, entry_paid, exit_paid,
  total_paid}` on every closed record + every entry log line. Cumulative
  fee-drag totals in `flame.stats` (`fee_drag_total` closed, `fee_drag_open`
  live, `fee_drag_cumulative`).
- Configurable: `scalp.costs.dex_fee_pct_per_leg / slippage_pct_per_leg /
  tip_gbp_per_leg`. (Pool-liq-aware slippage is a future refinement — the
  flat estimate is the v1 honesty baseline.)

## 4. Stops, rotation, cycle

- **Stop-loss:** −15% from entry (configurable). **Time-stop:** 30 min with
  < +1% → close and rotate. Both carry logged reasoning like everything else.
- **Rotation:** exits free slots → intake refills the same cycle (≤ 2/cycle,
  ≤ 12/hr, score floor, fresh-window filters). Most cycles hold 1–2 positions.
- **Cycle:** `scalp.cycle_seconds` default 300 (1–5 min). Task Scheduler wiring
  is SCALP-3's job; the engine honours it via `--loop` or `--interval`.

## 5. Config keys (all under `"scalp"` in config.json; defaults in engine/config.py)

| Key | Default | What it does |
|---|---|---|
| `play_size` | 25.0 | £ per rotation |
| `max_positions` | 4 | concurrent scalp positions |
| `cycle_seconds` | 300 | scalp loop cadence |
| `max_entries_per_cycle` | 2 | rotation intake cap |
| `max_auto_entries_per_hour` | 12 | rolling-1h intake budget |
| `min_score` | 2.0 | minimum auto-select score to enter |
| `filters.*` | (see §1) | merged over auto_select_filters (age 1–24h, liq cap 2M) |
| `stop_loss_pct` | 0.15 | −15% stop |
| `time_stop_minutes` | 30 | no-progress clock |
| `time_stop_flat_pct` | 0.01 | "no progress" = below +1% |
| `target_base_pct` | 0.08 | mid-score take target |
| `target_span_pct` | 0.22 | ± swing around base per score point |
| `target_floor_pct` / `target_ceiling_pct` | 0.03 / 0.40 | sanity bounds |
| `trail_arm_pct` | 0.10 | trail arms at +10% peak |
| `trail_drawdown_pct` | 0.35 | trail-close at 35% off peak |
| `fade_ror_pct` | 0.02 | (reserved: fade threshold reference) |
| `history_len` | 20 | metric series cap (evals) |
| `evals_per_signal` | 2 | fast window (steps) for ror/pressure |
| `min_evals` | 2 | warm-up evals before exits can fire |
| `fee_drag_horizon_evals` | 4 | expected-remaining-move horizon |
| `fee_drag_margin` | 0.5 | toll hurdle margin |
| `weights.*` | 1.0/0.6/0.8/0.4/0.4 | signal weights (sum-normalised) |
| `norms.*` | 0.05/1.0/0.25/2.0/120 | signal normalisers |
| `costs.*` | 0.003/0.005/0.30 | fee %, slippage %, tip £ per leg |

## 6. Tests

- `tests/test_scalp_rules.py` (24 offline unit tests): cost-model math
  (defaults + configurable), entry cost booking, fading take ~+5% (veto),
  strong-momentum ride (target scales ≥ +20%, ceiling respected), take on
  target hit, fee-drag veto + weak-rise control, stop-loss, time-stop (+
  not-while-in-profit), trail-close (+ outranks time-stop, + not-armed guard),
  warm-up hold, hold on healthy momentum, reasoning + components on every
  decision, floor/ceiling clamps, close math netting costs (+ bankroll
  identity), stop-loss close netting, series bounding/peak tracking,
  no-price skip, signal computation from series.
- `tests/test_scalp_engine.py` (3 offline integration tests, fake fetcher):
  full entry → stop-loss exit → rotate cycle (reasoning + cost model in
  history/log, flame scalp stats, bankroll ties), scalp age-filter loosening
  (30h rejected / 12h accepted), all-files-valid-JSON + log shape.
- Ladder: original 37 tests untouched and green (total **64/64**).

## 7. Known rough edges (honest, v1)

- Rate-of-rise is a linear extrapolation of the last-2-step drift — crude but
  deterministic; the veto only fires when the drift clearly can't pay the toll.
- Volume trend needs ≥3 evals (reads 0 before that); pressure uses h1 txns
  windows which DexScreener rounds coarsely on thin pairs.
- Slippage is a flat estimate, not pool-depth-aware.
- `fade_ror_pct` is configured but not yet wired into the score (the dist +
  momentum signals cover the fade in v1); kept for tuning.
- Ladder-only position fields ride along unused in scalp records (documented
  in SCHEMA.md — frontend should ignore them in scalp mode).
- No CEX-exit / lamps closes in scalp v1 (the dynamic exit + stops own it);
  lamp STATE is still captured on the position for the strip.