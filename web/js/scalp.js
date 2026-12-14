/* ============================================================
   COCKPIT — SCALP MODE view (SCALP-2)
   Loads after app.js. Uses app.js helpers ($, esc, fmt*, sparkSvg,
   fetchOne, fetchLog, loadData, REFRESH_MS, S).

   DATA DIR WIRING (SCALP-3):
     scalp.js   : scalpDataDir() = ?data=  >  localStorage('cockpit.scalpDataDir')
                  >  SCALP_DATA_DIR_DEFAULT  (the single constant below —
                  point it at the real scalp data dir when that exists).
     index.html : #scalp tab passes ?data= so the ladder app reads the SAME
                  scalp dir (mode toggle works both ways).
   ============================================================ */
'use strict';

/* ---------- the single scalp data-dir constant ---------- */
const SCALP_DATA_DIR_DEFAULT = '../data_scalp/';

function scalpDataDir() {
  return new URLSearchParams(location.search).get('data')
    || localStorage.getItem('cockpit.scalpDataDir')
    || SCALP_DATA_DIR_DEFAULT;
}

/* ---------- scalped data loading ---------- */
async function scalpLoadData() {
  const dir = scalpDataDir();
  if (dir !== S.dataDir) {
    S.dataDir = dir;
    try { localStorage.setItem('cockpit.scalpDataDir', dir); } catch (e) {}
  }
  /* renderAll() (app.js) calls renderScalp() via its guarded hook once this
     script defines it — no extra render call needed here. */
  await loadData();
}

/* ---------- exit reasoning block (🤖 why the bot decided) ---------- */
function actionChip(action) {
  const map = {
    'take-profit': ['ok', '✅ TAKE-PROFIT'],
    'stop-loss':   ['bad', '🛑 STOP-LOSS'],
    'time-stop':   ['warn', '⏰ TIME-STOP'],
    'trail-close': ['mode', '🤖 TRAIL-CLOSE'],
    'hold':        ['mode', '⏸ HOLD'],
  };
  const [cls, label] = map[action] || ['', esc(String(action || '?').toUpperCase())];
  return `<span class="chip ${cls}">${label}</span>`;
}

function signalBars(signals) {
  if (!signals || !Object.keys(signals).length) return '';
  const LABELS = {
    momentum: 'MOMENTUM', pressure: 'PRESSURE', dist_from_peak: 'DIST/PEAK',
    volume_trend: 'VOL TREND', age: 'AGE',
  };
  let rows = '';
  for (const [k, v] of Object.entries(signals)) {
    const val = Number(v) || 0;
    const pct = Math.min(50, Math.abs(val) * 50);
    const col = val >= 0 ? 'var(--green)' : 'var(--red)';
    rows += `<div class="sig-row">
      <span class="sig-name">${esc(LABELS[k] || k.toUpperCase())}</span>
      <span class="sig-track"><span class="sig-mid"></span><span class="sig-fill"
        style="width:${pct}%;left:${val >= 0 ? 50 : 50 - pct}%;background:${col}"></span></span>
      <span class="sig-val" style="color:${col}">${val.toFixed(2)}</span>
    </div>`;
  }
  return `<div class="sig-grid">${rows}</div>`;
}

function componentRows(comp) {
  if (!comp) return '';
  const fmtC = (k, v) => {
    if (v == null) return '—';
    if (k === 'ror' || k === 'dist_from_peak' || k === 'expected_remaining' ||
        k === 'fee_hurdle' || k === 'remaining_to_target') return fmtPct(v, 1);
    if (k === 'age_min') return v.toFixed(1) + ' min';
    if (k === 'peak') return fmtPrice(v);
    if (k === 'pressure_ratio') return Number(v).toFixed(2) + ':1';
    if (k === 'vol_trend') return Number(v).toFixed(2);
    if (k === 'atr') return Number(v).toFixed(2) + '%';
    if (k === 'round_trip_cost') return fmtMoney(v);
    return String(v);
  };
  const NICE = {
    ror: 'RATE OF RISE', atr: 'VOLATILITY (ATR)', pressure_ratio: 'BUY/SELL RATIO',
    vol_trend: 'VOL TREND', dist_from_peak: 'DIST FROM PEAK', age_min: 'AGE',
    peak: 'PEAK PRICE', round_trip_cost: 'ROUND-TRIP TOLL', expected_remaining: 'EXPECTED REMAINING',
    fee_hurdle: 'FEE HURDLE', remaining_to_target: 'TO TARGET',
  };
  let html = '';
  for (const [k, v] of Object.entries(comp)) {
    html += `<div class="comp-kv"><span>${esc(NICE[k] || k.toUpperCase())}</span><b>${esc(fmtC(k, v))}</b></div>`;
  }
  return `<details class="comps"><summary>▸ decision components</summary><div class="comp-grid">${html}</div></details>`;
}

/* The 🤖 block. kind: 'closed' (exit_decision on history) | 'live' (last_decision). */
function renderReasoningBlock(decision, kind) {
  if (!decision) return '<div class="faint" style="font-size:12px">🤖 no decision recorded yet</div>';
  return `<div class="why-block ${kind}">
    <div class="why-head">
      <span class="why-title">🤖 WHY THE BOT DECIDED</span>
      ${actionChip(decision.action)}
      ${decision.score != null ? `<span class="why-score">score ${decision.score >= 0 ? '+' : ''}${Number(decision.score).toFixed(2)}</span>` : ''}
      ${decision.target_pct != null ? `<span class="why-target">dynamic target ${fmtPct(decision.target_pct, 1)}</span>` : ''}
      ${decision.gain != null ? `<span class="why-gain ${(decision.gain) >= 0 ? 'g' : 'r'}">${fmtPct(decision.gain, 1)}</span>` : ''}
    </div>
    <div class="why-text">${esc(decision.reasoning || '—')}</div>
    ${signalBars(decision.signals)}
    ${kind === 'closed' ? componentRows(decision.components) : ''}
  </div>`;
}

function costLine(cm, pr) {
  if (!cm) return '';
  const rt = cm.round_trip || {};
  let s = `💸 <b>${fmtMoney(cm.total_paid != null ? cm.total_paid : cm.entry_paid)}</b> paid`;
  if (cm.entry_paid != null && cm.exit_paid != null) {
    s += ` (entry ${fmtMoney(cm.entry_paid)} + exit ${fmtMoney(cm.exit_paid)})`;
  }
  if (rt.round_trip_total != null) {
    s += ` · model ${(rt.fee_pct_total != null ? fmtPct(rt.fee_pct_total, 2) : '?').replace('+', '')} fee + ${(rt.slippage_pct_total != null ? fmtPct(rt.slippage_pct_total, 1) : '?').replace('+', '')} slip + ${fmtMoney(rt.tip_total)} tips`;
  }
  if (pr && pr.gross_value != null) {
    s += ` · gross ${fmtMoney(pr.gross_value)} → net <b class="${(pr.pnl ?? 0) >= 0 ? 'g' : 'r'}">${fmtPnl(pr.pnl)}</b>`;
  }
  return `<div class="cost-line">${s}</div>`;
}

/* ---------- live scalp position card ---------- */
function renderScalpPosition(pos) {
  const lp = livePriceFor(pos); // app.js: DS poll > engine log_entry > entry price
  const mult = pos.entry_price ? lp.price / pos.entry_price : 1;
  const gain = mult - 1;
  const ageMin = (Date.now() / 1000 - pos.entry_ts) / 60;
  const liveTag = lp.live
    ? `<span class="chip ok">LIVE ${timeAgo(lp.ts)}</span>`
    : `<span class="chip warn">engine @ ${timeAgo(lp.ts)}</span>`;
  const badges = [];
  if (pos.trail_armed) badges.push('<span class="chip mode">🤖 TRAIL ARMED</span>');
  badges.push(liveTag);
  const ld = pos.last_decision || {};

  let html = `<div class="pos-card scalp-pos">
    <div class="pos-head">
      <div>
        <div class="pos-sym">${esc(pos.symbol)}</div>
        <div class="pos-name">${esc(pos.tokenName || '')} · ${esc(pos.chainId)} · ${esc(pos.dexId || '')}</div>
      </div>
      <div class="pos-mult">
        <div class="m-num ${mult >= 1.05 ? 'g' : mult >= 0.95 ? 'amber' : 'r'}">${mult.toFixed(2)}x</div>
        <div class="m-sub">${fmtPrice(lp.price)} · ${fmtPct(gain, 1)}</div>
      </div>
    </div>
    <div class="pos-meta">
      <span>entry <b>${fmtPrice(pos.entry_price)}</b></span>
      <span>peak <b>${fmtPrice(pos.peak_price)}</b></span>
      <span>stake <b>${fmtMoney(pos.stake, 0)}</b> +cost <b>${fmtMoney(pos.cost_paid)}</b></span>
      <span>age <b>${fmtAge(ageMin * 60)}</b></span>
      <span>evals <b>${(pos.series && pos.series.ts ? pos.series.ts.length : 0)}</b></span>
      ${ld.ts ? `<span>last verdict <b>${timeAgo(ld.ts)}</b></span>` : ''}
    </div>
    <div class="pos-badges">${badges.join(' ')}</div>
    ${renderReasoningBlock(ld, 'live')}
    <div class="pos-foot">
      <a href="${esc(pos.url)}" target="_blank" rel="noopener">↗ dexscreener</a>
      <span class="src-reason">${esc(pos.source_reason || '')}</span>
    </div>
  </div>`;
  return html;
}

/* ---------- closed scalp rotation card ---------- */
function renderScalpRotation(c) {
  const pr = c.plan_result || {}, hr = c.hold_result || {}, cm = c.cost_model || {};
  const winBadge = pr.win ? '<span class="chip ok">WIN</span>' : '<span class="chip bad">LOSS</span>';
  const holdMin = (c.close_ts && c.entry_ts) ? (c.close_ts - c.entry_ts) / 60 : null;
  let html = `<div class="hist-card scalp-rot">
    <div class="hist-head">
      <div><span class="hist-sym">${esc(c.symbol)}</span>
        <span class="cand-chain">${esc(c.chainId)} · ${esc(c.dexId || '')}</span> ${winBadge}
        ${actionChip(c.close_reason)}</div>
      <div class="hist-pl ${(pr.pnl ?? 0) >= 0 ? 'g' : 'r'}">${fmtPnl(pr.pnl)}</div>
    </div>
    <div class="pos-meta" style="padding:8px 0 0">
      <span>entry <b>${fmtPrice(c.entry_price)}</b></span>
      <span>exit <b>${fmtPrice(c.close_price)}</b></span>
      <span><b class="${(c.close_mult ?? 1) >= 1 ? 'g' : 'r'}">${fmtMult(c.close_mult)}</b></span>
      <span>held <b>${holdMin != null ? holdMin.toFixed(1) + 'm' : '—'}</b></span>
      <span>closed <b>${isoLocal(c.close_ts)}</b></span>
    </div>
    ${renderReasoningBlock(c.exit_decision, 'closed')}
    ${costLine(cm, pr)}
    <div class="pv-compare">
      <div class="pv-box"><div class="pv-l">⚡ PLAN P&L (net of costs)</div>
        <div class="pv-v ${(pr.pnl ?? 0) >= 0 ? 'g' : 'r'}">${fmtPnl(pr.pnl)}</div>
        <div class="faint" style="font-size:10.5px">${fmtMult(pr.multiple)} · fees ${fmtMoney(pr.fees_paid)}</div></div>
      <div class="pv-box"><div class="pv-l">✋ HOLD P&L (same trade held)</div>
        <div class="pv-v ${(hr.pnl ?? 0) >= 0 ? 'g' : 'r'}">${fmtPnl(hr.pnl)}</div>
        <div class="faint" style="font-size:10.5px">${fmtMult(hr.multiple)} · fees ${fmtMoney(hr.fees_paid)}</div></div>
    </div>
    ${(c.events || []).some(ev => ev.type === 'eval' || ev.type === 'trail-armed') ? `
    <details class="trail"><summary>▸ eval trail (${(c.events || []).length} events)</summary>
      ${(c.events || []).map(ev => `<div class="evt"><span class="evt-t">${esc(ev.type)}${ev.action ? ' · ' + esc(ev.action) : ''}</span> ${isoLocal(ev.ts)}${ev.price ? ' @ ' + fmtPrice(ev.price) : ''}${ev.reasoning ? '<br><span class="faint">' + esc(ev.reasoning) + '</span>' : ''}</div>`).join('')}
    </details>` : ''}
  </div>`;
  return html;
}

/* ---------- SCALP scoreboard page ---------- */
function renderScalp() {
  const el = $('#page-scalp');
  if (!el) return;
  const f = S.flame, st = (f && f.stats) || {};
  const pos = (S.positions && S.positions.positions) || [];
  const closed = ((S.history && S.history.closed) || []).slice().sort((a, b) => (b.close_ts || 0) - (a.close_ts || 0));

  let html = '';

  /* data-dir banner */
  html += `<div class="scalp-dirbar">⚡ SCALP MODE · data <span class="mono">${esc(S.dataDir)}</span>
    <a class="dir-note" href="scalp.html" title="Reset this page to the default scalp data dir">reset dir</a></div>`;

  /* bankroll hero (compounding) */
  const bank = f ? f.bankroll : null;
  const delta = bank != null ? bank - 1000 : null;
  html += `<div class="bank-hero">
    <div class="bank-label">SCALP BANKROLL · COMPOUNDING · VIRTUAL £</div>
    <div class="bank-num ${delta >= 0 ? 'g' : 'r'}">${bank != null ? fmtMoney(bank) : '—'}</div>
    <div class="bank-delta ${delta >= 0 ? 'g' : 'r'}">${delta != null ? fmtPnl(delta) + ' · ' + fmtPct(delta / 1000) : ''} <span class="faint" style="font-size:12px">vs £1,000 start</span></div>
    <div class="spark-wrap">${sparkSvg(f && f.sparkline)}</div>
    <div class="bank-sub">${(f && f.sparkline || []).length} cycles logged · last cycle ${isoLocal(((f && f.sparkline) || []).slice(-1)[0] ? f.sparkline.slice(-1)[0].ts : null)}</div>
  </div>`;

  /* scalp stat tiles */
  const winRate = st.win_rate != null ? Math.round(st.win_rate * 100) + '%' : '—';
  html += `<div class="tiles">
    ${tile('ROTATIONS', st.rotation_count ?? '—', 'completed £25 plays')}
    ${tile('AVG HOLD', st.avg_hold_minutes != null ? st.avg_hold_minutes.toFixed(1) + 'm' : '—', 'entry → exit')}
    ${tile('WIN RATE', winRate, (st.wins ?? '—') + 'W / ' + (st.losses ?? '—') + 'L')}
    ${tile('FEE DRAG', fmtMoney(st.fee_drag_total), '+ ' + fmtMoney(st.fee_drag_open) + ' open on live')}
  </div>`;

  /* fee-drag panel: per-trade model + cumulative */
  html += `<div class="card fee-panel">
    <h3>💸 THE TOLL — COST MODEL & FEE DRAG</h3>
    <div class="fee-row"><span>closed rotations</span><b class="r">−${fmtMoney(st.fee_drag_total)}</b></div>
    <div class="fee-row"><span>live positions (entry side)</span><b class="r">−${fmtMoney(st.fee_drag_open)}</b></div>
    <div class="fee-row fee-total"><span>CUMULATIVE DRAG</span><b class="r">−${fmtMoney(st.fee_drag_cumulative)}</b></div>
    <div class="fee-sub">Every rotation pays a round-trip toll (DEX fee ×2 + slippage + tips) — booked per trade, netted from P&L. Watch it against the average win.</div>
  </div>`;

  /* exit reasons breakdown */
  const crc = st.close_reason_counts || {};
  const crcKeys = Object.keys(crc);
  if (crcKeys.length) {
    html += `<div class="card"><h3>🚪 HOW ROTATIONS END</h3><div>`;
    for (const k of crcKeys) html += `${actionChip(k)} <span class="fee-inline">×${crc[k]}</span> `;
    html += `</div></div>`;
  }

  /* plan vs hold (scalp version) */
  const pvh = st.plan_vs_hold || {};
  const planV = pvh.plan_total_pnl, holdV = pvh.hold_total_pnl;
  if (planV != null || holdV != null) {
    const maxAbs = Math.max(Math.abs(planV ?? 0), Math.abs(holdV ?? 0), 0.01);
    const pw = Math.max(2, Math.abs(planV ?? 0) / maxAbs * 100);
    const hw = Math.max(2, Math.abs(holdV ?? 0) / maxAbs * 100);
    const verdict = planV == null || holdV == null ? 'NO CLOSES YET'
      : planV > holdV ? '🏆 THE BOT BEAT HOLDING by ' + fmtPnl(planV - holdV)
      : planV < holdV ? '🤷 HOLDING AHEAD by ' + fmtPnl(holdV - planV)
      : '🤝 DEAD HEAT';
    html += `<div class="proof">
      <div class="proof-head">⚡ PLAN vs HOLD — SCALP</div>
      <div class="proof-sub">Did the bot's dynamic exits beat just holding every play? Cumulative P&L on all closed rotations.</div>
      <div class="pvh-row"><div class="pvh-name">PLAN</div>
        <div class="pvh-track"><div class="pvh-fill plan" style="width:${pw}%"></div></div>
        <div class="pvh-val ${(planV ?? 0) >= 0 ? 'g' : 'r'}">${fmtPnl(planV)}</div></div>
      <div class="pvh-row"><div class="pvh-name">HOLD</div>
        <div class="pvh-track"><div class="pvh-fill hold" style="width:${hw}%"></div></div>
        <div class="pvh-val ${(holdV ?? 0) >= 0 ? 'g' : 'r'}">${fmtPnl(holdV)}</div></div>
      <div class="pvh-verdict">${verdict}</div>
    </div>`;
  }

  /* live scalp positions */
  html += `<div class="card"><h3>⚡ LIVE SCALP POSITIONS (${pos.length})</h3>`;
  if (!pos.length) {
    html += `<div class="faint" style="font-size:13px">No live scalps — next cycle's intake will refill the slots.</div>`;
  } else {
    html += `<div class="pos-grid">`;
    for (const p of pos) html += renderScalpPosition(p);
    html += `</div>`;
  }
  html += `</div>`;

  /* closed rotations with exit reasoning */
  html += `<div class="card"><h3>🔁 ROTATION HISTORY (${closed.length}) — every exit, with WHY</h3>`;
  if (!closed.length) html += `<div class="faint" style="font-size:13px">No closed rotations yet.</div>`;
  for (const c of closed) html += renderScalpRotation(c);
  html += `</div>`;

  el.innerHTML = html;
}

/* ---------- boot ---------- */
/* scalp.js is loaded by scalp.html AND (on demand) by index.html when ?data=
   points at the scalp dir — only bind the page controls on scalp.html. */
document.addEventListener('DOMContentLoaded', () => {
  /* only scalp.html has the dedicated #tab-ladder control — on index.html
     scalp.js is injected post-DOMContentLoaded (no event) or via the dynamic
     SCALP tab; never bind refresh/boot twice. */
  if (!document.getElementById('tab-ladder')) return;

  /* app.js boot's route() defaults to #flame — keep the scalp section shown */
  showPage('scalp');

  /* mode toggle: keep the current data dir when hopping to the ladder app */
  const toggle = $('#tab-ladder');
  const topToggle = $('#mode-toggle');
  const dir = scalpDataDir();
  if (toggle) toggle.href = 'index.html?data=' + encodeURIComponent(dir);
  if (topToggle) topToggle.href = 'index.html?data=' + encodeURIComponent(dir);

  $('#refresh-btn').addEventListener('click', async () => {
    const btn = $('#refresh-btn');
    btn.classList.add('spin');
    await scalpLoadData();
    btn.classList.remove('spin');
    toast('refreshed ✓ ' + new Date().toISOString().slice(11, 16) + 'Z');
  });
  /* touch pull-to-refresh */
  let ty = null;
  document.addEventListener('touchstart', e => { if (window.scrollY <= 0) ty = e.touches[0].clientY; }, { passive: true });
  document.addEventListener('touchend', e => {
    if (ty != null && e.changedTouches[0].clientY - ty > 120) $('#refresh-btn').click();
    ty = null;
  }, { passive: true });

  scalpLoadData();
  setInterval(() => { if (!document.hidden) scalpLoadData(); }, REFRESH_MS);
});