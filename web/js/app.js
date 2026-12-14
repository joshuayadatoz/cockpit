/* ============================================================
   COCKPIT v1 — BUILD-3 frontend
   Plain static HTML/CSS/vanilla JS. No framework, no build.

   DATA-PATH CONVENTION (critical for BUILD-4):
     Primary  : ../data/<file>   (web/ served one level below cockpit/data/ —
                                  e.g. `python -m http.server` from cockpit/)
     Override : ?data=<path>     (query param, any relative/absolute URL)
     Persist  : chosen path is saved to localStorage('cockpit.dataDir') so
                a ?data=... URL only needs setting once.
     Fallback : if ../data fetch 404s (e.g. data/ copied INSIDE web/ as a
                sibling of index.html), retry automatically with ./data/.
   ============================================================ */
'use strict';

/* ---------- config ---------- */
const DATA_DIR_OVERRIDE = new URLSearchParams(location.search).get('data');
const REFRESH_MS = 60000;                 // auto-refresh
const DS_POLL_MS = 30000;                 // client-side DexScreener price poll
const DS_API = 'https://api.dexscreener.com/latest/dex/tokens/';
const REFRESH_AFTER_LIVE = 90000;         // re-render live-multiple after poll

/* ---------- state ---------- */
const S = {
  flame: null, positions: null, history: null, watchlist: null, state: null, log: [],
  dataDir: null,
  live: {},              // id -> {price, ts}
  liveTs: null,
  liveFailed: false,
  page: 'flame',
  lastRender: null,
};

/* ---------- helpers ---------- */
const $ = sel => document.querySelector(sel);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

function fmtMoney(v, dp = 2) {
  if (v == null || isNaN(v)) return '—';
  const sign = v < 0 ? '−' : '';
  return sign + '£' + Math.abs(v).toLocaleString('en-GB', { minimumFractionDigits: dp, maximumFractionDigits: dp });
}
function fmtPnl(v, dp = 2) {
  if (v == null || isNaN(v)) return '—';
  return (v >= 0 ? '+' : '−') + '£' + Math.abs(v).toLocaleString('en-GB', { minimumFractionDigits: dp, maximumFractionDigits: dp });
}
function fmtPct(v, dp = 1) {
  if (v == null || isNaN(v)) return '—';
  return (v >= 0 ? '+' : '−') + Math.abs(v * 100).toFixed(dp) + '%';
}
function fmtUsd(v) {
  if (v == null || isNaN(v)) return '—';
  if (v >= 1e9) return '$' + (v / 1e9).toFixed(2) + 'B';
  if (v >= 1e6) return '$' + (v / 1e6).toFixed(2) + 'M';
  if (v >= 1e3) return '$' + (v / 1e3).toFixed(1) + 'k';
  if (v >= 1) return '$' + v.toFixed(2);
  return '$' + Number(v).toPrecision(4).replace(/\.?0+$/, '');
}
function fmtPrice(p) {
  if (p == null || isNaN(p)) return '—';
  if (p >= 1) return '$' + p.toFixed(3);
  return '$' + Number(p).toPrecision(4);
}
function fmtMult(m) { return m == null ? '—' : m.toFixed(2) + 'x'; }
function fmtAge(sec) {
  if (sec == null || isNaN(sec)) return '—';
  const h = sec / 3600;
  if (h < 1) return Math.round(sec / 60) + 'm';
  if (h < 48) return h.toFixed(1) + 'h';
  return (h / 24).toFixed(1) + 'd';
}
function isoLocal(ts) {
  if (!ts) return '—';
  return new Date(ts * 1000).toISOString().replace('T', ' ').slice(0, 16) + 'Z';
}
function timeAgo(ts) {
  if (!ts) return '—';
  const s = (Date.now() / 1000) - ts;
  if (s < 90) return Math.round(s) + 's ago';
  if (s < 5400) return Math.round(s / 60) + 'm ago';
  if (s < 129600) return (s / 3600).toFixed(1) + 'h ago';
  return (s / 86400).toFixed(1) + 'd ago';
}
function toast(msg, ms = 3500) {
  const t = $('#toast');
  t.textContent = msg;
  t.classList.remove('hidden');
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.add('hidden'), ms);
}

/* ---------- data loading ---------- */
async function fetchOne(name) {
  const url = S.dataDir + name;
  const r = await fetch(url, { cache: 'no-store' });
  if (!r.ok) throw new Error(name + ' HTTP ' + r.status);
  return r.json();
}
async function fetchLog() {
  const r = await fetch(S.dataDir + 'log.jsonl', { cache: 'no-store' });
  if (!r.ok) throw new Error('log.jsonl HTTP ' + r.status);
  const txt = await r.text();
  const lines = txt.split('\n').map(s => s.trim()).filter(Boolean);
  const out = [];
  for (const ln of lines) { try { out.push(JSON.parse(ln)); } catch (e) { /* skip bad line */ } }
  return out; // oldest first
}

/* resolve data dir: override > localStorage > ../data/ (auto-fallback ./data/)
   scalp.html sets window.SCALP_PAGE → scalp.js's scalpDataDir() wins. */
function resolveDataDir() {
  if (window.SCALP_PAGE && typeof scalpDataDir === 'function') return scalpDataDir();
  return DATA_DIR_OVERRIDE || localStorage.getItem('cockpit.dataDir') || '../data/';
}
async function loadData() {
  S.dataDir = resolveDataDir();
  // fetch flame first as probe; if it 404s and we're on ../data/, fall back to ./data/
  let probeOk = true;
  try { await fetchOne('flame.json'); }
  catch (e) {
    probeOk = false;
    if (S.dataDir.endsWith('../data/')) { S.dataDir = './data/'; toast('data/ not found at ../data/ — using ./data/', 5000); }
  }
  if (!probeOk && S.dataDir.endsWith('./data/')) {
    try { await fetchOne('flame.json'); } catch (e) { /* both failed → empty states */ }
  }
  const jobs = [
    ['flame', () => fetchOne('flame.json')],
    ['positions', () => fetchOne('positions.json')],
    ['history', () => fetchOne('history.json')],
    ['watchlist', () => fetchOne('watchlist.json')],
    ['state', () => fetchOne('state.json')],
    ['log', fetchLog],
  ];
  await Promise.all(jobs.map(([k, fn]) => fn().then(v => { S[k] = v; }).catch(err => {
    // graceful per-file: keep previous value (or null → empty state)
    console.warn('[cockpit] ' + k + ':', err.message);
    S[k + 'Err'] = err.message;
  })));
  S.lastRender = Date.now();
  renderAll();
  startLivePoll();
}

/* ---------- client-side DexScreener live poll ---------- */
function livePriceFor(pos) {
  const live = S.live[pos.id];
  if (live && live.price) return { price: live.price, live: true, ts: live.ts };
  const le = S.state && S.state.log_entry;
  if (le) {
    const p = (le.positions || []).find(x => x.id === pos.id);
    if (p && p.price) return { price: p.price, live: false, ts: le.ts };
  }
  return { price: pos.entry_price, live: false, ts: pos.entry_ts };
}
async function pollLive() {
  const pos = (S.positions && S.positions.positions) || [];
  if (!pos.length) return;
  const ids = pos.map(p => p.tokenAddress).slice(0, 8);
  let ok = 0;
  for (const addr of ids) {
    try {
      const r = await fetch(DS_API + addr, { cache: 'no-store' });
      const j = await r.json();
      const pairs = j.pairs || [];
      // pick pair with most liquidity
      let best = null;
      for (const p of pairs) {
        const liq = (p.liquidity && p.liquidity.usd) || 0;
        if (!best || liq > ((best.liquidity && best.liquidity.usd) || 0)) best = p;
      }
      if (best && best.priceUsd) {
        S.live[addr] = { price: parseFloat(best.priceUsd), ts: Date.now() / 1000 };
        ok++;
      }
    } catch (e) { /* per-token graceful */ }
    await new Promise(res => setTimeout(res, 300)); // be polite to DS
  }
  // map tokenAddress-keyed live prices onto position ids
  for (const p of pos) {
    if (!S.live[p.tokenAddress]) continue;
    const mapped = S.live[p.id];
    if (!mapped || !mapped.ts || mapped.ts < S.live[p.tokenAddress].ts) {
      S.live[p.id] = S.live[p.tokenAddress];
    }
  }
  S.liveTs = Date.now() / 1000;
  S.liveFailed = ok === 0;
  renderAll();
}
let pollTimer = null;
function startLivePoll() {
  const pos = (S.positions && S.positions.positions) || [];
  if (!pos.length) return;
  if (!pollTimer) pollTimer = setInterval(pollLive, DS_POLL_MS);
  pollLive();
}

/* ---------- router ---------- */
const PAGES = ['flame', 'positions', 'watchlist', 'log', 'scalp'];
function showPage(name) {
  if (!PAGES.includes(name)) name = 'flame';
  S.page = name;
  document.querySelectorAll('.tab').forEach(t => t.classList.toggle('active', t.dataset.page === name));
  document.querySelectorAll('.page').forEach(p => p.classList.toggle('active', p.id === 'page-' + name));
  history.replaceState(null, '', '#' + name);
  window.scrollTo(0, 0);
}
function route() { showPage((location.hash || '#flame').slice(1)); }

/* ---------- FLAME page ---------- */
function sparkSvg(points) {
  if (!points || points.length < 2) {
    return '<div class="dim mono" style="font-size:12px;text-align:center;padding:14px 0">sparkline grows one point per cycle — needs ≥2 cycles</div>';
  }
  const W = 600, H = 64, PAD = 4;
  const vals = points.map(p => p.bankroll);
  let min = Math.min(...vals), max = Math.max(...vals);
  if (min === max) { min -= 1; max += 1; }
  const x = i => PAD + (W - 2 * PAD) * i / (points.length - 1);
  const y = v => H - PAD - (H - 2 * PAD) * (v - min) / (max - min);
  const pts = points.map((p, i) => x(i).toFixed(1) + ',' + y(p.bankroll).toFixed(1)).join(' ');
  const up = vals[vals.length - 1] >= vals[0];
  const col = up ? 'var(--green)' : 'var(--red)';
  const last = points[points.length - 1];
  return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-label="bankroll sparkline">
    <polyline points="${pts}" fill="none" stroke="${col}" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round"/>
    <circle cx="${x(points.length - 1)}" cy="${y(last.bankroll)}" r="4" fill="${col}"/>
  </svg>`;
}

function renderFlame() {
  const el = $('#page-flame');
  const f = S.flame;
  if (!f) { el.innerHTML = emptyState('🔥', 'NO FLAME DATA YET', 'Engine hasn\'t run a cycle yet. Run:<br><span class="mono">python -m engine --once</span>'); return; }
  const st = f.stats || {};
  const bank = f.bankroll;
  const delta = bank - 1000;
  const deltaPct = delta / 1000;
  const winRate = st.win_rate != null ? Math.round(st.win_rate * 100) + '%' : '—';
  const pvh = st.plan_vs_hold || {};
  const planV = pvh.plan_total_pnl, holdV = pvh.hold_total_pnl;

  let html = `
  <div class="bank-hero">
    <div class="bank-label">BANKROLL · VIRTUAL £</div>
    <div class="bank-num ${delta >= 0 ? 'g' : 'r'}">${fmtMoney(bank)}</div>
    <div class="bank-delta ${delta >= 0 ? 'g' : 'r'}">${fmtPnl(delta)} · ${fmtPct(deltaPct)} <span class="faint" style="font-size:12px">vs £1,000 start</span></div>
    <div class="spark-wrap">${sparkSvg(f.sparkline)}</div>
    <div class="bank-sub">${(f.sparkline || []).length} cycles logged · last cycle ${isoLocal((f.sparkline || []).slice(-1)[0] ? f.sparkline.slice(-1)[0].ts : null)}</div>
  </div>`;

  html += `<div class="tiles">
    ${tile('WIN RATE', winRate, st.wins + 'W / ' + st.losses + 'L')}
    ${tile('POSITIONS', (st.positions_open ?? '—') + ' <span class="faint" style="font-size:14px">open</span>', (st.positions_closed ?? 0) + ' closed')}
    ${tile('AVG WIN', st.avg_multiple_won != null ? st.avg_multiple_won.toFixed(2) + 'x' : '—', 'avg loss ' + (st.avg_loss_pnl != null ? fmtPnl(st.avg_loss_pnl) : '—'))}
    ${tile('BIGGEST CATCH', st.biggest_catch ? fmtMult(st.biggest_catch.multiple) : '—', st.biggest_catch ? esc(st.biggest_catch.symbol) : 'no closes yet')}
  </div>`;

  /* THE PROOF METRIC */
  html += `<div class="proof">
    <div class="proof-head">⚡ THE PROOF — PLAN vs HOLD</div>
    <div class="proof-sub">Did the machine's exit plan beat just holding? Cumulative P&L on all closed positions.</div>`;
  const maxAbs = Math.max(Math.abs(planV ?? 0), Math.abs(holdV ?? 0), 0.01);
  const pw = Math.max(2, Math.abs(planV ?? 0) / maxAbs * 100);
  const hw = Math.max(2, Math.abs(holdV ?? 0) / maxAbs * 100);
  const verdict = planV == null || holdV == null ? 'NO CLOSES YET'
    : planV > holdV ? '🏆 MACHINE WINS — plan beat holding by ' + fmtPnl(planV - holdV)
    : planV < holdV ? '🤷 HOLDING WINNING — plan trailing by ' + fmtPnl(holdV - planV)
    : '🤝 DEAD HEAT — plan = hold';
  html += `
    <div class="pvh-row"><div class="pvh-name">PLAN</div>
      <div class="pvh-track"><div class="pvh-fill plan" style="width:${pw}%"></div></div>
      <div class="pvh-val ${planV >= 0 ? 'g' : 'r'}">${fmtPnl(planV)}</div></div>
    <div class="pvh-row"><div class="pvh-name">HOLD</div>
      <div class="pvh-track"><div class="pvh-fill hold" style="width:${hw}%"></div></div>
      <div class="pvh-val ${holdV >= 0 ? 'g' : 'r'}">${fmtPnl(holdV)}</div></div>
    <div class="pvh-verdict">${verdict}</div>
  </div>`;

  /* recent closes teaser */
  const closed = ((S.history && S.history.closed) || []).slice().sort((a, b) => (b.close_ts || 0) - (a.close_ts || 0)).slice(0, 3);
  html += `<div class="card"><h3>RECENT CLOSES</h3>`;
  if (!closed.length) html += `<div class="faint" style="font-size:13px">No closed positions yet.</div>`;
  for (const c of closed) {
    const pr = c.plan_result || {}, hr = c.hold_result || {};
    html += `<div class="close-row">
      <div><div class="close-sym">${esc(c.symbol)}</div><div class="close-why">${esc(c.close_reason)} · ${fmtMult(c.close_mult)}</div></div>
      <div class="close-pl"><div class="faint" style="font-size:10px">PLAN vs HOLD</div>
        <b class="${(pr.pnl ?? 0) >= 0 ? 'g' : 'r'}">${fmtPnl(pr.pnl)}</b> <span class="faint">vs</span>
        <b class="${(hr.pnl ?? 0) >= 0 ? 'g' : 'r'}">${fmtPnl(hr.pnl)}</b></div>
    </div>`;
  }
  html += `</div>`;

  /* history (folded into FLAME as the scoreboard) */
  html += renderHistory();
  el.innerHTML = html;
}
function tile(label, val, sub) {
  return `<div class="tile"><div class="t-label">${label}</div><div class="t-val">${val}</div><div class="t-sub">${sub || ''}</div></div>`;
}
function emptyState(icon, title, sub) {
  return `<div class="empty"><span class="big">${icon}</span><b>${title}</b><div style="margin-top:6px;font-size:13px">${sub}</div></div>`;
}

/* ---------- HISTORY (rendered under FLAME) ---------- */
function renderHistory() {
  const closed = (S.history && S.history.closed) || [];
  let html = `<div class="card"><h3>HISTORY — WOULD-HAVE-WON SCOREBOARD (${closed.length})</h3>`;
  if (!closed.length) html += `<div class="faint" style="font-size:13px">No closed positions yet.</div>`;
  for (const c of closed.slice().sort((a, b) => (b.close_ts || 0) - (a.close_ts || 0))) {
    const pr = c.plan_result || {}, hr = c.hold_result || {};
    const winBadge = pr.win ? '<span class="chip ok">WIN</span>' : '<span class="chip bad">LOSS</span>';
    html += `<div class="hist-card">
      <div class="hist-head">
        <div><span class="hist-sym">${esc(c.symbol)}</span> <span class="cand-chain">${esc(c.chainId)}</span> ${winBadge}</div>
        <div class="hist-pl ${(pr.pnl ?? 0) >= 0 ? 'g' : 'r'}">${fmtPnl(pr.pnl)}</div>
      </div>
      <div class="pos-meta" style="padding:8px 0 0">
        <span>entry <b>${fmtPrice(c.entry_price)}</b></span>
        <span>close <b>${fmtPrice(c.close_price)}</b></span>
        <span><b>${fmtMult(c.close_mult)}</b></span>
        <span>closed <b>${esc(c.close_reason)}</b></span>
        <span>${isoLocal(c.close_ts)}</span>
      </div>
      <div class="pv-compare">
        <div class="pv-box"><div class="pv-l">🤖 PLAN P&L</div><div class="pv-v ${(pr.pnl ?? 0) >= 0 ? 'g' : 'r'}">${fmtPnl(pr.pnl)}</div>
          <div class="faint" style="font-size:10.5px">${fmtMult(pr.multiple)} · rungs: ${pr.rungs_fired && pr.rungs_fired.length ? esc(pr.rungs_fired.join(', ')) : 'none'}${pr.stake_out ? ' · STAKE OUT' : ''}</div></div>
        <div class="pv-box"><div class="pv-l">✋ HOLD P&L</div><div class="pv-v ${(hr.pnl ?? 0) >= 0 ? 'g' : 'r'}">${fmtPnl(hr.pnl)}</div>
          <div class="faint" style="font-size:10.5px">${fmtMult(hr.multiple)} · just held</div></div>
      </div>
      <details class="trail"><summary>▸ decision trail (${(c.events || []).length} events)</summary>
        ${(c.events || []).map(ev => `<div class="evt"><span class="evt-t">${esc(ev.type)}</span> ${isoLocal(ev.ts)}${ev.reason ? ' · ' + esc(ev.reason) : ''}${ev.detail && ev.detail.reason ? '<br><span class="faint">' + esc(ev.detail.reason) + '</span>' : ''}</div>`).join('')}
      </details>
    </div>`;
  }
  html += `</div>`;
  return html;
}

/* ---------- POSITIONS page ---------- */
function dayColor(d) {
  if (d >= 14) return 'var(--red)';
  if (d >= 10) return 'var(--amber)';
  return 'var(--green)';
}
function dayRing(pos) {
  const d = pos.day_counter || 0;
  const exp = pos.expiry_days || 14;
  const frac = Math.min(1, d / exp);
  const col = dayColor(d);
  const R = 21, C = 2 * Math.PI * R;
  return `<div class="ring"><svg width="52" height="52" viewBox="0 0 52 52">
    <circle cx="26" cy="26" r="${R}" fill="none" stroke="var(--line)" stroke-width="5"/>
    <circle cx="26" cy="26" r="${R}" fill="none" stroke="${col}" stroke-width="5"
      stroke-dasharray="${(C * frac).toFixed(1)} ${C.toFixed(1)}" stroke-linecap="round"/>
    <text x="26" y="31" text-anchor="middle">${d >= 10 ? '⚠' : Math.floor(d) + 'd'}</text>
  </svg></div>`;
}
function lampValText(key, lamp) {
  if (!lamp) return '—';
  if (key === '2-lp') {
    let s = fmtUsd(lamp.value);
    if (lamp.delta != null) s += ' (' + fmtPct(lamp.delta, 1) + ')';
    return s;
  }
  if (key === '1-dev') {
    if (lamp.value && lamp.value.developer_holding_percentage != null) return 'dev ' + lamp.value.developer_holding_percentage + '%';
    return lamp.mode === 'GREY' ? 'no key' : '—';
  }
  // 3-holders
  if (lamp.mode === 'APPROX') {
    const a = lamp.approx || {};
    if (a.note) return esc(a.note);
    const bits = [];
    if (a.sell_imbalance != null) bits.push('s/b ' + Number(a.sell_imbalance).toFixed(2));
    if (a.liq_shrink_vs_entry != null) bits.push('liq ' + fmtPct(a.liq_shrink_vs_entry, 0));
    return bits.join(' · ') || '—';
  }
  if (lamp.value != null) return 'top10 ' + lamp.value + '%' + (lamp.rise_pts != null ? ' (' + fmtPct(lamp.rise_pts / 100) + ')' : '');
  return '—';
}
function lampIcon(status) {
  if (status === 'red') return '🚨';
  if (status === 'grey') return '⚪';
  return '🟢';
}
function renderLamps(pos) {
  const L = pos.lamps || {};
  let html = '<div class="lamps">';
  for (const key of ['1-dev', '2-lp', '3-holders']) {
    const lamp = L[key] || {};
    const mode = lamp.mode || 'LIVE';
    const modeChip = mode === 'GREY' ? '<span class="chip mode">GREY</span>'
      : mode === 'APPROX' ? '<span class="chip warn">≈APPROX</span>'
      : '<span class="chip mode">LIVE</span>';
    html += `<div class="lamp ${lamp.status === 'red' ? 'lr' : lamp.status === 'green' ? 'lg' : ''}">
      <div class="l-icon">${lampIcon(lamp.status)}</div>
      <div class="l-name">${esc(key.toUpperCase())} ${modeChip}</div>
      <div class="l-val">${lampValText(key, lamp)}</div>
    </div>`;
  }
  html += '</div>';
  return html;
}
function renderLadder(pos) {
  const fired = new Set(pos.fired_rungs || []);
  const rungs = (pos.ladder || []).map(r => {
    const isFired = fired.has(r.label);
    const isNext = pos.next_rung === r.label;
    return `<div class="rung ${isFired ? 'fired' : ''} ${isNext ? 'next' : ''}">
      <div class="r-mult">${isFired ? '✓ ' : ''}${r.mult}x</div>
      <div class="r-what">sell ${Math.round(r.fraction * 100)}%</div>
    </div>`;
  }).join('');
  return `<div class="ladder">${rungs}</div>`;
}
function nextSellLabel(pos) {
  const nr = pos.next_rung;
  if (!nr || nr === 'moonbag') {
    return pos.trail_armed
      ? `🤖 moonbag · <b>trailing 40% from peak</b>`
      : '🌙 moonbag riding (no stop until trail)';
  }
  const rung = (pos.ladder || []).find(r => r.label === nr);
  if (!rung) return 'next: ' + esc(nr);
  return `next sell: <b>${Math.round(rung.fraction * 100)}% at ${rung.mult}x</b>`;
}
function renderPosition(pos) {
  const lp = livePriceFor(pos);
  const mult = lp.price / pos.entry_price;
  const liveTag = lp.live
    ? `<span class="chip ok">LIVE ${timeAgo(lp.ts)}</span>`
    : `<span class="chip warn">engine @ ${timeAgo(lp.ts)}</span>`;
  const badges = [];
  if (pos.stake_out) badges.push('<span class="chip ok">💰 STAKE PULLED @' + (pos.stake_out_mult || 5) + 'x — FREE ROLL</span>');
  if (pos.trail_armed) badges.push('<span class="chip mode">🤖 TRAIL ARMED</span>');
  badges.push(liveTag);
  const src = pos.source === 'auto' ? '<span class="chip mode">AUTO</span>' : '<span class="chip mode">MANUAL</span>';

  let html = `<div class="pos-card">
    <div class="pos-head">
      <div>
        <div class="pos-sym">${esc(pos.symbol)}</div>
        <div class="pos-name">${esc(pos.tokenName || '')} · ${esc(pos.chainId)} · ${esc(pos.dexId || '')}</div>
      </div>
      <div class="pos-mult">
        <div class="m-num ${mult >= 1 ? 'g' : mult >= 0.8 ? 'amber' : 'r'}">${mult.toFixed(2)}x</div>
        <div class="m-sub">${fmtPrice(lp.price)}</div>
      </div>
    </div>
    <div class="pos-meta">
      <span>stake <b>${fmtMoney(pos.stake, 0)}</b></span>
      <span>entry <b>${fmtPrice(pos.entry_price)}</b></span>
      <span>peak <b>${fmtPrice(pos.peak_price)}</b></span>
      <span>realised <b class="${(pos.realised || 0) > 0 ? 'g' : ''}">${fmtMoney(pos.realised)}</b></span>
      <span>open <b>${fmtMoney(pos.stake_remaining)}</b></span>
    </div>
    <div class="pos-badges">${src} ${badges.join(' ')}</div>
    <div class="day-strip">
      ${dayRing(pos)}
      <div class="day-info"><b>${(pos.day_counter || 0).toFixed(1)} / ${pos.expiry_days || 14} days</b> held<br>
        <span class="faint">day-14 expiry · 72h-no-2x rule active</span></div>
    </div>
    ${renderLadder(pos)}
    <div class="next-sell">⏭ ${nextSellLabel(pos)}</div>
    ${renderLamps(pos)}
    ${pos.trail_armed ? `<div class="trail-line">🤖 ARMED: trailing 40% from ${fmtPrice(pos.peak_price)} — close if ≤ ${fmtPrice(pos.peak_price * (1 - (pos.trail_stop_pct || 0.4)))}</div>` : ''}
    <div class="pos-foot">
      <a href="${esc(pos.url)}" target="_blank" rel="noopener">↗ dexscreener</a>
      <span class="src-reason">${src} ${esc(pos.source_reason || '')}</span>
    </div>
  </div>`;
  return html;
}
function renderPositions() {
  const el = $('#page-positions');
  const pos = (S.positions && S.positions.positions) || [];
  const liveStamp = S.liveTs
    ? (S.liveFailed ? 'engine prices (DS poll failed)' : 'live prices ' + timeAgo(S.liveTs))
    : 'polling…';
  let html = `<div class="status-row"><div class="status-cell"><div class="s-l">PRICES</div><div class="s-v">${esc(liveStamp)}</div></div></div>`;
  if (!pos.length) {
    html += emptyState('📈', 'NO OPEN POSITIONS', 'Engine hasn\'t entered anything yet — or everything closed.<br>Check FLAME → HISTORY for closed plays.');
  } else {
    html += '<div class="pos-grid">';
    for (const p of pos) html += renderPosition(p);
    html += '</div>';
  }
  el.innerHTML = html;
}

/* ---------- WATCHLIST page ---------- */
function renderWatchlist() {
  const el = $('#page-watchlist');
  const w = S.watchlist;
  if (!w) { el.innerHTML = emptyState('👀', 'NO WATCHLIST YET', 'Engine generates auto-select candidates each cycle.'); return; }
  const cands = (w.candidates || []).slice().sort((a, b) => (b.score || 0) - (a.score || 0));
  const pending = w.pending_manual || [];
  let html = `<div class="wl-head"><div class="card" style="margin:0;padding:0;border:none;background:none">
    <span class="mono" style="font-size:13px"><b>${cands.length}</b> candidates · top ${cands.filter(c => c.passes).length} pass filters</span>
  </div><span class="stamp">generated ${isoLocal(w.generated_ts)}</span></div>`;

  if (pending.length) {
    html += `<div class="card"><h3>PENDING MANUAL PICKS</h3>`;
    for (const p of pending) {
      html += `<div class="close-row"><div><span class="mono">${esc(p.search)}</span></div>
        <div class="close-why" style="margin-left:auto">${esc(p.status)}${p.reason ? ' · ' + esc(p.reason) : ''}</div></div>`;
    }
    html += `</div>`;
  }
  if (!cands.length) { html += emptyState('👀', 'EMPTY WATCHLIST', 'No candidates scored this cycle.'); }
  for (const c of cands) {
    const passChip = c.passes ? '<span class="chip ok">PASSES</span>' : '<span class="chip bad">FILTERED</span>';
    const age = c.pairCreatedAt ? fmtAge(Date.now() / 1000 - c.pairCreatedAt) : '—';
    html += `<div class="cand ${c.passes ? 'pass' : ''}">
      <div class="cand-head">
        <div><span class="cand-sym">${esc(c.symbol)}</span> <span class="cand-chain">${esc(c.chainId)} · ${esc(c.feed || '')}</span> ${passChip}${c.boost_amount ? ' <span class="chip mode">🚀 boost ' + c.boost_amount + '</span>' : ''}</div>
        <div class="cand-score"><div class="score-num ${(c.score || 0) >= 4 ? 'hot' : ''}">${(c.score ?? 0).toFixed(1)}</div><div class="faint" style="font-size:9.5px">SCORE</div></div>
      </div>
      <div class="cand-metrics">
        <span>px <b>${fmtPrice(c.priceUsd)}</b></span>
        <span>liq <b>${fmtUsd(c.liquidity_usd)}</b></span>
        <span>vol24 <b>${fmtUsd(c.volume_h24)}</b></span>
        <span>fdv <b>${fmtUsd(c.fdv)}</b></span>
        <span>age <b>${age}</b></span>
      </div>
      ${c.reasons && c.reasons.length ? `<div class="why-label">why surfaced</div>` + c.reasons.map(r => `<span class="chip ok">${esc(r)}</span>`).join('') : ''}
      ${c.filter_fails && c.filter_fails.length ? `<div class="why-label">why not yet</div>` + c.filter_fails.map(r => `<span class="chip bad">${esc(r)}</span>`).join('') : ''}
      <div style="margin-top:8px"><a href="${esc(c.url)}" target="_blank" rel="noopener" style="font-family:var(--mono);font-size:12px">↗ dexscreener</a></div>
    </div>`;
  }
  el.innerHTML = html;
}

/* ---------- LOG page ---------- */
function renderLog() {
  const el = $('#page-log');
  const st = S.state;
  let html = '';
  /* status row */
  if (st) {
    const fh = st.feed_health || {};
    const ds = fh.ds || {}, gt = fh.gt_pro || {};
    html += `<div class="status-row">
      <div class="status-cell"><div class="s-l">LAST CYCLE</div><div class="s-v">${timeAgo(st.last_cycle_ts)}</div></div>
      <div class="status-cell"><div class="s-l">CYCLES LOGGED</div><div class="s-v">${S.log.length}</div></div>
      <div class="status-cell"><div class="s-l">DEXSCREENER</div><div class="s-v">${ds.calls ?? '—'} calls · ${ds.errors ?? '—'} err</div></div>
      <div class="status-cell"><div class="s-l">GT PRO</div><div class="s-v">${gt.calls ?? 0} · ${gt.errors ?? 0} err</div></div>
      <div class="status-cell"><div class="s-l">GT PRO KEY</div><div class="s-v ${st.gt_pro_key_present ? 'g' : 'amber'}">${st.gt_pro_key_present ? 'PRESENT' : 'KEYLESS'}</div></div>
      <div class="status-cell"><div class="s-l">LAMPS MODE</div><div class="s-v">${esc(st.lamps_mode || '—')}</div></div>
    </div>`;
  }
  const cycles = (S.log || []).slice().reverse().slice(0, 30);
  if (!cycles.length) {
    html += emptyState('📜', 'NO LOG YET', 'The machine writes one line per hourly cycle.<br>Nothing logged yet.');
  }
  for (const c of cycles) {
    html += `<div class="cycle">
      <div class="cycle-head"><b>CYCLE ${c.cycle ?? '?'}</b> <span>${esc(c.iso || isoLocal(c.ts))}</span>
        ${(c.entries || []).length ? `<span class="chip ok">${c.entries.length} ENTER${c.entries.length > 1 ? 'S' : ''}</span>` : ''}
        ${(c.closes || []).length ? `<span class="chip bad">${c.closes.length} CLOSE${c.closes.length > 1 ? 'S' : ''}</span>` : ''}
      </div>`;
    for (const e of (c.entries || [])) {
      html += `<div class="act entry"><span class="a-sym g">▲ ${esc(e.symbol)}</span>
        <span class="a-pnl">${fmtPrice(e.entry_price)}</span>
        <div class="a-actions">entry (${esc(e.source)}) — ${esc(e.reason)}</div></div>`;
    }
    for (const cl of (c.closes || [])) {
      const pnlCol = (cl.plan_pnl ?? 0) >= 0 ? 'g' : 'r';
      html += `<div class="act close"><span class="a-sym r">▼ ${esc(cl.symbol)}</span>
        <span class="a-pnl ${pnlCol}">${fmtPnl(cl.plan_pnl)}</span>
        <div class="a-actions">CLOSE ${esc(cl.reason)} @ ${fmtPrice(cl.close_price)} · plan ${fmtPnl(cl.plan_pnl)} vs hold <span class="${(cl.hold_pnl ?? 0) >= 0 ? 'g' : 'r'}">${fmtPnl(cl.hold_pnl)}</span></div></div>`;
    }
    for (const p of (c.positions || [])) {
      const lamps = Object.entries(p.lamps || {}).map(([k, v]) => lampIcon(v)).join(' ');
      html += `<div class="act"><span class="a-sym">${esc(p.symbol)}</span> <span class="faint">${lamps}</span>
        <span class="a-pnl">${fmtMult(p.mult)}</span>
        <div class="a-actions">${(p.actions || []).map(esc).join(' · ')}</div></div>`;
    }
    const as = c.auto_select || [];
    if (as.length) {
      const entered = as.filter(a => a.entered).length;
      html += `<details class="as-toggle"><summary>▸ auto-select review (${as.length} scanned · ${entered} entered)</summary><div class="as-wrap">`;
      for (const a of as) {
        html += `<div class="as-item"><b class="${a.entered ? 'g' : ''}">${a.entered ? '▲' : '·'} ${esc(a.symbol)}</b>
          <span class="as-w"> — ${esc((a.why || []).join(' · ') || 'ok')}</span></div>`;
      }
      html += `</div></details>`;
    }
    for (const n of (c.notes || [])) {
      html += `<div class="act"><span class="a-sym">📝 ${esc(n.pick || '')}</span><div class="a-actions">${esc(n.detail || '')}</div></div>`;
    }
    html += `</div>`;
  }
  el.innerHTML = html;
}

/* ---------- render all + refresh ---------- */
function renderAll() {
  renderFlame();
  renderPositions();
  renderWatchlist();
  renderLog();
  if (typeof renderScalp === 'function') renderScalp(); // scalp.js loaded (scalp.html or #scalp tab)
  const st = $('#stamp');
  st.textContent = (S.lastRender ? new Date(S.lastRender).toISOString().slice(11, 16) + 'Z' : '') + ' · ' + S.dataDir;
}
async function refresh(manual) {
  const btn = $('#refresh-btn');
  btn.classList.add('spin');
  await loadData();
  btn.classList.remove('spin');
  if (manual) {
    const anyErr = ['flame', 'positions', 'history', 'watchlist', 'state'].some(k => S[k + 'Err'] && !S[k]);
    toast(anyErr ? 'refreshed — some files missing (first run?)' : 'refreshed ✓ ' + new Date().toISOString().slice(11, 16) + 'Z');
    setTimeout(() => { ['flame', 'positions', 'history', 'watchlist', 'state'].forEach(k => delete S[k + 'Err']); }, 100);
  }
}

/* ---------- SCALP tab on the ladder page ---------- */
/* scalp.html's toggle links here as index.html?data=<scalpDir> → ?data= already
   points the whole app at the scalp data dir; renderScalp (scalp.js, loaded on
   demand) renders a SCALP section under FLAME. */
function ensureScalpScript(cb) {
  if (typeof renderScalp === 'function') { cb(); return; }
  const s = document.createElement('script');
  s.src = 'js/scalp.js';
  s.onload = () => { try { cb(); } catch (e) { console.warn('[cockpit] scalp render:', e); } };
  s.onerror = () => console.warn('[cockpit] scalp.js failed to load');
  document.head.appendChild(s);
}

/* ---------- boot ---------- */
document.addEventListener('DOMContentLoaded', () => {
  /* scalp mode toggle: ?data= pointing at a scalp dir → add the SCALP tab */
  const dd = (DATA_DIR_OVERRIDE || '').replace(/\/+$/, '');
  if (dd.endsWith('data_scalp')) {
    document.body.classList.add('scalp-view');
    const link = document.querySelector('link[href="css/scalp.css"]');
    if (!link) {
      const l = document.createElement('link');
      l.rel = 'stylesheet'; l.href = 'css/scalp.css';
      document.head.appendChild(l);
    }
    const tab = document.createElement('a');
    tab.className = 'tab';
    tab.dataset.page = 'scalp';
    tab.href = '#scalp';
    tab.textContent = '⚡ SCALP VIEW';
    $('.tabs').appendChild(tab);
    const sec = document.createElement('section');
    sec.id = 'page-scalp';
    sec.className = 'page';
    $('main').appendChild(sec);
    tab.addEventListener('click', () => showPage('scalp'));
    ensureScalpScript(() => renderScalp());
  }
  document.querySelectorAll('.tab').forEach(t => t.addEventListener('click', () => showPage(t.dataset.page)));
  window.addEventListener('hashchange', route);
  $('#refresh-btn').addEventListener('click', () => refresh(true));
  /* pull-to-refresh (touch): swipe down > 120px from top */
  let ty = null;
  document.addEventListener('touchstart', e => { if (window.scrollY <= 0) ty = e.touches[0].clientY; }, { passive: true });
  document.addEventListener('touchend', e => {
    if (ty != null && e.changedTouches[0].clientY - ty > 120) refresh(true);
    ty = null;
  }, { passive: true });
  route();
  loadData();
  setInterval(() => { if (!document.hidden) refresh(false); }, REFRESH_MS);
});