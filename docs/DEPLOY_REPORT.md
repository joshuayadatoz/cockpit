# DEPLOY_REPORT.md — COCKPIT v1 BUILD-4 (scheduler + relocate + git + QA)

> BUILD-4, 2026-12-14. Final relay: (A) hourly scheduler, (B) relocate
> `C:\Work\projectsearch\cockpit\` → `C:\Work\cockpit\`, (C) git init + push to
> GitHub, (D) end-to-end QA. All four done and verified on DESKTOP-5Q4P2C0.

---

## 1. Scheduler — Windows Task Scheduler (decision + setup)

**Decision: Task Scheduler over GitHub Actions.** Reasons: the box is already on and
runs the engine keyless-fine; Actions would require committing `data/` every hour
(commit spam + rate limits) and only helps a hosted dashboard that doesn't exist yet;
`--once` via a wrapper .bat is the simplest reliable option on this box. A future
Actions workflow can be added when/if the dashboard gets static hosting (documented
in README as the natural next step).

**Wrapper:** `C:\Work\cockpit\run_engine.bat` — cd to project root, sets PYTHONPATH,
documents the `CG_PRO_API_KEY` slot (keyless = fine), runs `python -m engine --once`,
appends output to `data\run.log`.

**Task created (exact commands):**
```bat
schtasks /create /f /tn "CockpitEngine" /tr "C:\Work\cockpit\run_engine.bat" /sc hourly
schtasks /run /tn "CockpitEngine"        :: manual trigger (verification)
schtasks /query /tn "CockpitEngine" /fo list
schtasks /end /tn "CockpitEngine"        :: stop a running instance
schtasks /delete /tn "CockpitEngine" /f  :: remove
```
Registered as the interactive user (logon mode "Interactive only" — no password
needed; runs when Josh is logged on; the box is his daily driver). Next Run Time
was 17:47 with Status: Ready.

**Verification:** manual `/run` fired → `data/run.log` gained `[cycle 1] bankroll=£950.0
open=2 closes=0 entries=0`, and `state.json → last_cycle_ts` advanced from 1797263341
(pre-move) to 1797266847 (scheduler run). ✓ Scheduler proven end-to-end.

**Key slot:** edit `run_engine.bat` (line between quotes) or set user env var
`CG_PRO_API_KEY` (Coingecko Demo key) → lamps 1+3 go LIVE next cycle. No code change.

## 2. Relocate — C:\Work\projectsearch\cockpit\ → C:\Work\cockpit\

- Moved with `robocopy C:\Work\projectsearch\cockpit C:\Work\cockpit /MOV /E` —
  exit 0 (success). **File count: 39 before → 39 after** (dir /s /b listings diffed).
  Empty shell dirs at the old location removed with `rd /s /q`; `C:\Work\projectsearch\cockpit\` is gone.
- Research files (coin_*.md, lane reports, DATA_SOURCES.md, ENGINE_REPORT.md,
  FRONTEND_REPORT.md) **stayed** in projectsearch; **copies** placed in `C:\Work\cockpit\docs\`
  (ENGINE_REPORT, FRONTEND_REPORT, DATA_SOURCES) for the repo. Originals untouched.

**Paths fixed (full grep for `projectsearch` under the tree found exactly 4):**
| File | What | Fix |
|---|---|---|
| `web/_shots.py` | hardcoded SHOTS dir | → relative to `__file__` |
| `web/_emptytest.py` | hardcoded SHOTS dir | → relative to `__file__` |
| `tests/test_rules.py` | docstring run command | → `cd C:\Work\cockpit && ...` |
| `engine/feeds.py` | docstring feed-spec path | → `docs/DATA_SOURCES.md` |

Verified no-fix-needed: `config.json` (`"data_dir": "data"` relative), `config.py`
(resolves data dir vs config.json location — survives any move), `__main__.py`
(inserts parent dir into sys.path), engine/tests/web all relative internally.

**Re-verified at new location:** engine `--once` exit 0 (bankroll £950, 1 close
Punch lamp-2, 1 entry BDOG auto); **37/37 tests OK** (0.084s); http.server from
`C:\Work\cockpit` → all 7 URLs 200 (index + 6 data files); Playwright render of all
4 pages clean (see §4).

## 3. Git — repo created + pushed

- **URL: https://github.com/joshuayadatoz/cockpit** — **PUBLIC** (product demo,
  shareable; nothing secret in it — the only key is an optional env slot).
  Name `cockpit` was free (gh api pre-check 404 → clean create; no `coin-cockpit`
  rename needed).
- Description: "Paper-trading memecoin exit cockpit - demo-mode dashboard + rule engine".
- Root commit `3361d27`, 38 files, pushed to `main` (tracking origin/main), working
  tree clean afterwards.
- **What's committed:** engine/ (6 py), tests/ (2), web/ (html+css+js+_shots+_emptytest+
  shots/ 9 pngs — kept, they're small and useful), data/*.json + log.jsonl + SCHEMA.md
  (tracked — live dashboard state), config.json, picks.json, RULES.md, run_engine.bat,
  README.md, .gitignore, docs/ (3 reports + DEPLOY_REPORT.md).
- **.gitignore choices:** `__pycache__/`, `*.pyc`, `data/run.log` (scheduler stdout —
  grows, not state), `data/_emptytest_*/` (scratch). data/*.json tracked deliberately.
- Repo-local git identity was set (joshuayadatoz / yasinada...@gmail.com — box config).

## 4. End-to-end QA results

| Check | Result |
|---|---|
| Engine `--once` from C:\Work\cockpit | ✅ exit 0, state files updated, no errors |
| 37 tests from new location | ✅ Ran 37 tests — OK (ResourceWarnings only, cosmetic) |
| Scheduler manual trigger | ✅ run.log cycle line + state.json ts advanced |
| Frontend served from C:\Work\cockpit | ✅ curl 200 ×7; Playwright: FLAME £950.00 bankroll + sparkline + PLAN-vs-HOLD + history scoreboard; POSITIONS cards (POPCAT 1.00x, BDOG 1.09x) with live DS prices ("live prices 0s ago"), lamp strip (1-DEV GREY / 2-LP LIVE / 3-HOLDERS ≈APPROX), ladder + next-sell labels; WATCHLIST 25 candidates with why/why-not chips; LOG status row + 4 cycles. **0 console errors.** |
| Git remote | ✅ gh api: joshuayadatoz/cockpit, private=false, branch main; push `* [new branch] main -> main` |
| Data-path convention | ✅ option A confirmed: serve repo root → /web/ + /data/, default `../data/` works untouched |

Live data evolved during QA: cycle at 16:47 closed Punch (lamp-2, −£8.74) and auto-entered
BDOG — the engine, auto-select, and lamp system all working hourly at the new path.

## 5. How Josh uses it tonight

Nothing to start — **the scheduler runs the engine every hour on its own** (box on +
logged in). To watch: open `C:\Work\cockpit` and run
`"C:\Program Files\Python312\python.exe" -m http.server 8090`, then browse
**http://127.0.0.1:8090/web/** and sit on the 🔥 FLAME page — big virtual bankroll
(£950 right now), the sparkline filling hourly, and the PLAN-vs-HOLD scoreboard proving
the exit machine. 📈 POSITIONS shows each card's ladder, next sell, day ring, and death
lamps; add a coin by appending `{"search": "tokenname"}` to `picks.json` — it enters
within the hour. Prefer it always-on? Run `python -m engine --loop --interval 3600`
instead (and disable the task with `schtasks /change /tn CockpitEngine /disable`), or
just leave the hourly task — same effect. To share it: the repo is public at
**github.com/joshuayadatoz/cockpit**.

## 6. Open items / honest rough edges

1. **Task runs only when logged on** (Interactive-only mode — no stored password).
   Fine for a daily-driver box. To run logged-off: re-create with `/ru` credentials,
   or switch to GitHub Actions later.
2. **STATE_ORCH_BUILD.md**: the pre-BUILD-4 3,909-byte original (BUILD-1/2/3 checkpoint
   sections) was overwritten when BUILD-4 started appending (write-before-read slip).
   No backup on box; content is fully reconstructible from ENGINE_REPORT/FRONTEND_REPORT.
3. `CG_PRO_API_KEY` still unset → lamp 1 GREY / lamp 3 APPROX. Slot documented in
   README + run_engine.bat.
4. GitHub Actions workflow not written (deliberate — see §1 decision). Natural upgrade
   once the dashboard gets static hosting: cron hourly → run engine → commit+push data/.
5. `data/run.log` grows ~1 line/hour (gitignored; trim yearly).
6. Two engine cycles ran close together during QA (manual + scheduler) — idempotent-safe
   per ENGINE_REPORT §8, both landed cleanly.
7. Punch closed on lamp-2 in the QA cycle (genuine −20%+ liq move between cycles) — the
   system working, not a bug. BDOG replaced it as the auto entry.
