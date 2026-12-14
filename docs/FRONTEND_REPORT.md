# FRONTEND_REPORT.md — COCKPIT v1 BUILD-3 (the frontend)

> BUILD-3, 2026-12-14. Static HTML/CSS/vanilla-JS frontend for the paper-trading
> memecoin exit dashboard. Reads the engine's `cockpit/data/*` state files (SCHEMA.md
> contract) and renders 4 pages: FLAME, POSITIONS, WATCHLIST, LOG (+ HISTORY folded
> into FLAME). No framework, no build step, no chart library. Verified against the
> REAL live-smoke data (WIF/POPCAT/Punch + WIF lamp-2 close, bankroll £950).

---

## 1. File layout

```
C:\Work\projectsearch\cockpit\web\
  index.html            # shell: topbar + 4 tabs + 4 <section> pages + toast
  css\style.css         # dark cockpit theme, phone-first (390px), 700px+ 2-col grid
  js\app.js             # ALL logic: data loading, routing, rendering, DS live poll
  shots\                # 9 verification screenshots (4 pages × phone+desktop + empty state)
  _shots.py             # playwright screenshot harness (dev tool, harmless to deploy)
  _emptytest.py         # empty-state verification harness (dev tool)
```

Total site weight: ~44 KB (1 HTML + 1 CSS + 1 JS, no fonts, no images — emoji + inline SVG only).

## 2. ⚠ DATA-PATH CONVENTION (critical for BUILD-4)

The page fetches `flame.json / positions.json / history.json / watchlist.json / state.json / log.jsonl` from a **data directory**, resolved in this order:

1. **`?data=<path>` URL param** — any relative or absolute URL prefix (e.g. `?data=../data/` or `?data=https://cdn…/`). Saved to `localStorage('cockpit.dataDir')` once used, so it persists across loads.
2. **`../data/`** — the DEFAULT. Expects `web/` to sit one level below `data/`:
   ```
   cockpit/
     data/…            (engine writes here)
     web/index.html    (served, fetches ../data/flame.json)
   ```
   i.e. serve the **`cockpit/` folder** statically and open `/web/`. This is the layout BUILD-2 already has and how it was verified locally.
3. **Auto-fallback `./data/`** — if `../data/` 404s, the page silently retries `./data/` (data folder copied INSIDE web/). Toast tells you which path it's using; the active path is also shown in the topbar stamp.

**BUILD-4 options (pick one):**
- **A (cleanest, zero copy):** host `cockpit/` as the web root → site at `/web/`, data at `/data/`, default path works untouched. No sync step.
- **B (web/ as root):** copy `data/` into `web/data/` on each deploy (fallback path handles it), or serve web/ at root and add a redirect/route so `../data/` resolves.
- Either way no code change is needed — the fallback makes both layouts work.

## 3. How to preview locally

```bat
cd /d C:\Work\projectsearch\cockpit
"C:\Program Files\Python312\python.exe" -m http.server 8090
:: browse http://127.0.0.1:8090/web/
```

Also works **double-click opened from the folder** (`file://`) except that most browsers block `fetch` on file:// — served is the supported mode; the `?data=` param covers any absolute-URL host.

## 4. What the pages render (all verified against real smoke data)

### 🔥 FLAME (home)
- Big bankroll **£950.00** red (−£50.00 · −5.0% vs £1,000 start), labelled "VIRTUAL £".
- Inline-SVG sparkline from `flame.sparkline[]` (2 points → rising green line + dot). Graceful "needs ≥2 cycles" message below that.
- Stat tiles: WIN RATE 100% (1W/0L), POSITIONS 2 open / 1 closed, AVG WIN 1.00x, BIGGEST CATCH $WIF 1.00x.
- **THE PROOF — PLAN vs HOLD**: head-to-head bars from `flame.stats.plan_vs_hold` (+£0.02 vs +£0.02) with a verdict line (🏆 MACHINE WINS / 🤷 HOLDING WINNING / 🤝 DEAD HEAT). Currently DEAD HEAT — correct for the flat WIF close.
- Recent closes teaser (last 3, each with plan vs hold) + **HISTORY scoreboard** (folded in below): closed cards with plan_result vs hold_result boxes, rungs fired, stake-out flag, WIN/LOSS chip, collapsible decision trail from `events[]`.

### 📈 POSITIONS
- One card per live position (POPCAT + Punch both render; 2-col grid ≥700px).
- **Current multiple BIG** (Punch shows live 0.76x from a real client-side DexScreener poll; falls back to `state.log_entry` price with an amber "engine @ Xs ago" chip when DS poll fails; LIVE chip with timestamp when fresh). Polls `https://api.dexscreener.com/latest/dex/tokens/<addr>` every 30s, per-token try/catch, 300ms spacing.
- Ladder strip: 2x/4x/10x rungs with fired ✓ tick, **next rung highlighted amber**, headline "⏭ next sell: 50% at 2x" from `next_rung`+`ladder[]`; moonbag/trail labels when all fired.
- **Day ring** (SVG progress circle, green→amber→red at days 10→14, ⚠ glyph when ≥10) + "0.0 / 14 days held".
- **Death-lamp strip**: 1-DEV ⚪ with **GREY** badge ("no key" — keyless confirmed), 2-LP 🟢 **LIVE** ($212.41M / $83.8k with delta %), 3-HOLDERS 🟢 **≈APPROX** badge (shows s/b imbalance + liq shrink, or the engine's "entry-cycle baseline, not judged" note). Red lamps pulse.
- Trail line ("🤖 ARMED: trailing 40% from $X") renders when `trail_armed` (not armed in current data — code path present, exercised in review). Stake-out badge path present. Source chip MANUAL/AUTO + full `source_reason`. DexScreener link per card.

### 👀 WATCHLIST
- 25 candidates sorted by score desc (ZERGING 3.0 → …), each with: FILTERED/PASSES chip, boost chip, score number (hot-green ≥4), price/liq/vol24/fdv/age metrics, **why surfaced** chips (green) + **why not yet** chips (red) from `reasons[]`/`filter_fails[]`, DexScreener link. "top 0 pass filters" summary line (correct — all 25 failed filters in the smoke).
- Pending manual picks section renders when `pending_manual` is non-empty (empty in current data).

### 📜 LOG
- Status row from `state.json`: LAST CYCLE 32m ago, CYCLES LOGGED 2 (true log-line count, per SCHEMA note), DEXSCREENER 13 calls·0 err, GT PRO 0·0, GT PRO KEY **KEYLESS** (amber), LAMPS MODE "LAMP1 grey / LAMP3 APPROX".
- Timeline (newest first, last 30 cycles): per-cycle cards with entries (▲ green), closes (▼ red with plan vs hold P&L), per-position action rows with lamp emoji + human-readable reason codes ("no action (1.00x, next rung: r1-at-2x)", "lamp close: lamp-2"), collapsible auto-select review ("27 scanned · 0 entered" with per-coin fail reasons), notes. Monospace, skimmable.

### Money labelling
£ = virtual money (bankroll, stakes, P&L, engine config). $ = USD feed prices (entry/peak/current price, liq, vol, fdv). Each section labels which is which ("BANKROLL · VIRTUAL £", price sub-labels).

## 5. Tech behaviour

- Fetches all 6 files on load (`cache: no-store`); **auto-refresh 60s** (skipped when tab hidden); manual ⟳ button with spin + toast; **pull-to-refresh** (swipe-down >120px from top on touch).
- Hash routing (#flame/#positions/#watchlist/#log), sticky tabs, deep-linkable.
- **Empty-state safe**: every file missing/404 → per-page "no data yet" cards (verified with an empty data dir — 0 non-404 console errors, all 4 pages render friendly states). Partial failures keep last-good values.
- **0 JS console errors** on both viewports with real data. JSON parse of log.jsonl skips bad lines individually.
- System font stack (mono for numbers/labels — cockpit gauge feel). No webfont, no assets.

## 6. Screenshot index (cockpit/web/shots/)

| File | What |
|---|---|
| `flame_phone.png` / `flame_desktop.png` | FLAME 390px / 1280px — bankroll, sparkline, proof metric, history |
| `positions_phone.png` / `positions_desktop.png` | POSITIONS — POPCAT+Punch cards, lamps, ladder, day ring (desktop 2-col) |
| `watchlist_phone.png` / `watchlist_desktop.png` | WATCHLIST — 25 candidates with why/fail chips |
| `log_phone.png` / `log_desktop.png` | LOG — status row + 2 cycle timelines |
| `empty_state_phone.png` | FLAME with zero data files (bootstrap state) |

## 7. BUILD-4 wiring notes

1. **Deploy `cockpit/` as web root** (option A above) → done. Nothing else to wire. Or copy data/ into web/data/ (option B) — fallback covers it.
2. `web/_shots.py` + `_emptytest.py` + `shots/` are dev artifacts — fine to ship, or exclude if the host has an ignore list.
3. CORS: DS client poll hits `api.dexscreener.com` from the browser — DexScreener sends permissive CORS (verified working live from the page). If a host blocks outbound, the UI degrades to engine-cycle prices with the amber chip. No build-time dependency.
4. Refresh cadence: 60s UI refresh + 30s price poll are constants at the top of `app.js` if Josh wants to tune.
5. No env/keys needed frontend-side.

## 8. Open items / honest rough edges

- **Punch's live price moved 0.76x** between engine cycle and the DS poll — the card shows the live multiple (correct by design) but the engine's next cycle will confirm. Not a bug; it's the point of client polling.
- Sparkline needs ≥2 cycles to draw (message shown before that).
- Day ring shows "0d" for sub-day positions (fractional days in the text next to it).
- `avg_multiple_won` 1.00x / "1W/0L" from smoke data is real data, not a rendering quirk — WIF closed at 1.0009x.
- History folded into FLAME (5th view) rather than its own tab, per the brief's "fold into FLAME" option.
- Lamp-2 delta shows `(±0.0%)` on first cycle (prev==value baseline) — cosmetic.
- No PWA/manifest yet (phone-first but not installable) — candidate for BUILD-4/future.

## 9. Dev-tool quirks honoured

Playwright (1.65.3, already installed) drove both viewports; scripts written to files (no inline `-c` flush issues); `sys.stdout.reconfigure(utf-8)` for emoji output on cp1252 console; `python -m http.server 8090` from `cockpit/`.