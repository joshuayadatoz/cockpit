# RULES.md — COCKPIT v1 exit-plan rules (the engine's source of truth)

Plain-English encoding of the prescription (coin_J_exit_fix.md §1.4 + (a)) as implemented
by `cockpit/engine/rules.py` + `engine.py`. Demo mode: **paper money only** — £1,000 virtual
bankroll, £25 per play, max 8 live positions, no averaging down.

---

## 0. Entry

- Manual: Josh adds tokens to `picks.json` (`{chainId, tokenAddress}` or `{search:"term"}`
  resolved via DexScreener search, highest-liquidity pair wins). Engine "buys" at the entry
  poll's `priceUsd`.
- Auto-select: DexScreener `token-profiles/latest/v1` + `token-boosts/latest/v1`, enriched by
  batched `/tokens/v1/<chain>/<addrs>`. Filters (config `auto_select_filters`): liquidity floor/
  cap, pair age window, h24 volume floor, buy/sell ratio floor, optional boost-required.
  Deterministic score (see §7); enter top N per cycle, capped by `max_auto_entries_per_hour`
  (rolling 1h) and free slots (max 8). WHY is logged per pick (feed, metrics).
- Entry record: entry_ts, entry_price_usd, chainId, tokenAddress, pairAddress, symbol, stake=£25,
  entry snapshot (liq, fdv, vol h24, txns, pairCreatedAt), ladder config, lamp baselines
  (liq_usd, top10_pct, dev info), source (manual|auto + reason), pairCreatedAt (for pair-age
  based day counting).

## 1. The ladder (set at entry, multiples of ENTRY price)

| Rung | Sells (fraction of stake) | At multiple of entry |
|---|---|---|
| 1 | 50% | 2x |
| 2 | 25% | 4x |
| 3 | 15% | 10x |
| moonbag | remaining 10% | rides with 40% trailing stop from PEAK |

- `units` start at 1.0. Each rung fires **ONCE** (fired rungs stored).
- On fire: `realised += fraction * stake * (mult − 1)`; `units −= fraction`;
  `stake_remaining −= fraction * stake`; event logged.
- Rungs are checked in ascending order every cycle; a gap-jump (e.g. 1.8x → 4.5x in one cycle)
  fires every rung the price has passed, in order.
- **Moonbag trail** is ARMED only after the 10x rung has fired. Once armed:
  `peak_price` tracks the max price seen; if `price <= peak * (1 − 0.40)` → close, reason
  `"trail-stop"`. Before 10x, the moonbag has NO stop (that's the plan — the trail only
  protects the jackpot tail).

## 2. Stake-out at 5x (reconciliation decision)

On first touch of 5x: **pull the original £25 stake out immediately** — the remainder is a
free roll. Implementation decision (documented):

- Stake-out is a **BOOKKEEPING event**, not a unit sale: sets `stake_out=true`, logs event
  `"stake-out-5x"`. No extra units are sold (the 2x/4x rungs already sold 75% of the position;
  selling another fraction of units would double-count the same price zone).
- Cost basis: the position's open cost drops from £25 to £0 at stake-out. Bankroll formula
  (§8) subtracts `stake_remaining`, which is the units' cost — so a staked-out position that
  later dies costs nothing further.
- **Reconciliation with the 4x rung:** they are independent events. 4x sells 25% of units per
  the ladder; 5x withdraws the £25 stake as its own logged event and takes precedence in the
  per-cycle check order only in the sense that both are evaluated each cycle and both can be
  recorded in the same cycle (a 1.9x→5.1x gap fires rung-2x, rung-4x, then stake-out, in order).
- `plan_result` for a staked-out position is measured against cost basis £0 (infinite return),
  which is the honest free-roll framing; `hold_result` likewise.

## 3. Time-box rules

- **72h no-2x rule:** if NO rung has fired AND `now − entry_ts > 72h` → close at current price,
  reason `"72h-no-2x"`. (Checked every cycle.)
- **Day-14 hard expiry:** if `now − entry_ts > 14 days` → close at current price, reason
  `"day-14-expiry"`. Day counter is measured from **entry_ts** (engine's own buy time), NOT
  pairCreatedAt — the pair age is stored on the position and shown on the frontend. (Rationale:
  the plan's clock starts when Josh's money goes in. pairCreatedAt age is the auto-select
  freshness filter's input instead.)

## 4. Death lamps (3)

Any lamp RED → close position at current price, reason `"lamp-1" | "lamp-2" | "lamp-3"`.
Lamp state (status green|red|grey + value) is stored on every position each cycle.

- **Lamp 1 — DEV MOVEMENT.** GT Pro `GET /onchain/networks/{net}/tokens/{addr}/info`
  (header `x-cg-pro-api-key`, env `CG_PRO_API_KEY`):
  `developer_address` + `developer_holding_percentage`.
  - Keyless: lamp is **grey/unknown**; `dev_source` stored per position (`"gt-pro"` or
    `"unknown"`). Baseline (dev address + holding %) captured at entry when the key exists;
    red if developer_address changes (creator rotated) or dev holding % drops vs baseline.
- **Lamp 2 — LP DRAIN.** DexScreener `liquidity.usd` snapshot each cycle:
  `(now − prev) / prev <= −0.20` vs the **previous hourly snapshot** → RED → sell now.
  First cycle after entry has no prior → green (baseline stored at entry).
- **Lamp 3 — HOLDER CONCENTRATION.** GT Pro `/info` `holders.distribution_percentage.top_10`:
  rises **+5 pts** vs entry baseline → RED.
  - Keyless **APPROX** (documented proxy): RED when EITHER (a) h24 sells ≥ 2× h24 buys
    (sustained distribution imbalance) OR (b) liquidity has shrunk ≥ 15% vs the entry
    snapshot. Lamp shows `mode:"APPROX"` vs `mode:"LIVE"`; frontend must render this.
  - This is a weak proxy — it approximates "insiders distributing" from flow + liquidity,
    not the holder ledger.

## 5. CEX listing = exit event (best-effort v1)

Heuristic (documented as ROUGH): DexScreener `/latest/dex/search?q=<SYMBOL>` per live position
(throttled, at most a few per cycle); flag when a returned pair's quote token is a known CEX
stable (USDT/USDC/USD1/FDUSD canonical addresses, or symbol USDT/USD1 on a known CEX dexId like
binance/us) or the pair's dexId is a known CEX venue. On flag → close at current position price,
reason `"cex-listing"`, event logged. **Rough in v1:** false positives possible on lookalike
symbols; treated as a signal, logged with the triggering pair evidence.

## 6. Close / cycle check order (first close wins; everything logged)

Per cycle, per position:
1. Fetch price (DS batch `/tokens/v1/...`). No price → `no-price` (position skipped, not closed).
2. Update `peak_price = max(peak, price)`.
3. Ladder rungs (ascending; gap-firing) + moonbag trail arm/close.
4. Stake-out 5x (bookkeeping).
5. Trail-stop close (if armed).
6. 72h no-2x close.
7. Day-14 expiry close.
8. Lamps 1→2→3 (red → close).
9. CEX listing check.
Every decision — including "no action" — goes to `log.jsonl` with reason codes.

## 7. Auto-select scoring (deterministic)

```
score = 0
+ 2.0 if boost present (uses DS boost `amount`)
+ 1.0 if buys/sells h24 >= 1.5        (demand skew)
+ 1.0 if liquidity >= $100k           (survivable pool)
+ 1.0 if h24 volume >= $250k          (real action)
+ 0.5 if pair age <= 12h              (fresh)
+ 0.5 if fdv <= $10M                  (room to run)
```
Ties broken by tokenAddress (stable sort → deterministic). Every surfaced candidate goes to
`watchlist.json` with score + reason breakdown, whether entered or not.

## 8. Bankroll + would-have-held (FLAME math)

- `bankroll = 1000 + Σ realised (all history) − Σ stake_remaining (live positions at cost)`
  (staked-out positions have stake_remaining = 0 → free roll).
- Win = closed position with positive net P&L (realised + residual close value − cost).
- **hold_result:** for each closed position, the same entry with NO ladder/stake-out/lamp
  intervention: units stay 1.0, closed at the SAME close price/time (or marked to current
  price if still live). `hold_value = stake * (price/entry_price)`; `hold_pnl = hold_value −
  cost`. Both `plan_result` and `hold_result` recorded on every closed position — the proof
  metric for the FLAME page.
- `flame.json` sparkline: bankroll appended once per cycle.

## 9. Known rough edges (v1, honest)

- CEX heuristic is symbol-based → can false-positive on name collisions.
- Lamp-3 APPROX is a proxy (see §4).
- Paper fills are at polled price with no slippage/fees (demo mode; £25 stakes cap the damage).
- GT Pro `/info` is called at most once per live position per cycle (key optional; skipped
  entirely keyless, lamps 1 grey / 3 APPROX).
- Stake-out doesn't refund bankroll above zero — it zeroes the position's cost basis (the
  £25 was spent to buy units; pulling the stake means those units are now cost-free).