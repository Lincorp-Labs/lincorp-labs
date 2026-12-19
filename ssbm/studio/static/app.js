// Scenario Studio front end: stage view, drag and drop, inspector, engine overlay, analysis.
// World coordinates are the engine's (y up). Everything on screen is computed from them.

const PORT_COLORS = { 1: 'var(--p1)', 2: 'var(--p2)', 3: 'var(--p3)', 4: 'var(--p4)' };
const SVGNS = 'http://www.w3.org/2000/svg';
const S = {
  meta: null, stage: null, sc: null, sel: null,
  view: { cx: 0, cy: 40, scale: 3 }, fighters: {}, engine: null, drag: null, pan: null, spaceDown: false, replay: null, search: null, anim: null,
};

// ---------- helpers ----------
const $ = (id) => document.getElementById(id);
const el = (tag, attrs = {}, parent) => {
  const n = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  if (parent) parent.appendChild(n);
  return n;
};
async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { 'Content-Type': 'application/json' }, ...opts });
  const j = await r.json().catch(() => ({ error: `HTTP ${r.status}` }));
  if (!r.ok || j.error) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}
function toast(msg, err = false) {
  const t = $('toast'); t.textContent = msg; t.className = 'show' + (err ? ' err' : '');
  clearTimeout(toast._t); toast._t = setTimeout(() => (t.className = ''), err ? 5000 : 2200);
}
const fmt = (v, d = 2) => (v === null || v === undefined || Number.isNaN(v) ? '' : Number(v).toFixed(d));
const castOf = (code) => S.meta.cast.find((c) => c.code === code);
const initials = (name) => name.replace(/[^A-Za-z& ]/g, '').split(/\s+/).map((w) => w[0]).join('').slice(0, 2).toUpperCase();

// ---------- view transform ----------
function size() { const r = $('stage').getBoundingClientRect(); return { w: r.width, h: r.height }; }
function toScreen(x, y) { const { w, h } = size(); return [w / 2 + (x - S.view.cx) * S.view.scale, h / 2 - (y - S.view.cy) * S.view.scale]; }
function toWorld(sx, sy) { const { w, h } = size(); return [S.view.cx + (sx - w / 2) / S.view.scale, S.view.cy - (sy - h / 2) / S.view.scale]; }
function fitView() {
  const d = S.stage.derived; const xs = [], ys = [];
  for (const f of [...d.main_floors, ...d.platforms]) { xs.push(f.x0, f.x1); ys.push(f.y0, f.y1); }
  for (const l of d.ledges) { xs.push(l.x); ys.push(l.y); }
  if (!xs.length) { S.view = { cx: 0, cy: 30, scale: 3 }; return; }
  const minx = Math.min(...xs) - 60, maxx = Math.max(...xs) + 60, miny = Math.min(...ys) - 70, maxy = Math.max(...ys) + 80;
  const { w, h } = size();
  S.view.scale = Math.min(w / (maxx - minx), h / (maxy - miny));
  S.view.cx = (minx + maxx) / 2; S.view.cy = (miny + maxy) / 2;
}

// ---------- geometry ----------
function mainLedges() {
  // the outermost grabbable ledge per side (Stadium also carries transformation ledges)
  const L = S.stage.derived.ledges, out = [];
  const left = L.filter((l) => l.side === 'left').sort((a, b) => a.x - b.x)[0];
  const right = L.filter((l) => l.side === 'right').sort((a, b) => b.x - a.x)[0];
  if (left) out.push(left); if (right) out.push(right);
  return out;
}
function surfaces() { return [...S.stage.derived.main_floors, ...S.stage.derived.platforms]; }
function surfaceY(seg, x) { if (seg.x1 === seg.x0) return seg.y0; const t = (x - seg.x0) / (seg.x1 - seg.x0); return seg.y0 + t * (seg.y1 - seg.y0); }
const heightOf = (code) => castOf(code)?.height || 16;
// engine-measured hang offsets (data/gt/ledge_hang.json); fallback approximation if missing
const hangOffset = (code) => {
  const m = castOf(code)?.ledge_hang;
  if (m) return { dx: m.out, dy: m.down };
  const h = heightOf(code); return { dx: 0.32 * h, dy: 0.95 * h };
};
const isGroundedPreset = (p) => !!S.meta.presets[p]?.grounded;

function snap(player, x, y, free) {
  const res = { x, y, preset: player.state.preset, facing: player.facing, ledge: null };
  if (free) return res;
  const h = heightOf(player.character);
  for (const l of mainLedges()) {
    const outward = l.side === 'left' ? x < l.x + 1 : x > l.x - 1;
    if (outward && Math.abs(x - l.x) < 16 && y < l.y + 3 && y > l.y - 1.8 * h) {
      const o = hangOffset(player.character), s = l.side === 'left' ? -1 : 1;
      return { x: l.x + s * o.dx, y: l.y - o.dy, preset: 'ledge_hang', facing: -s, ledge: { side: l.side, x: l.x, y: l.y } };
    }
  }
  let best = null;
  for (const seg of surfaces()) {
    if (x < seg.x0 - 0.5 || x > seg.x1 + 0.5) continue;
    const sy = surfaceY(seg, Math.min(Math.max(x, seg.x0), seg.x1));
    if (y >= sy - 7 && y <= sy + 0.45 * h && (!best || Math.abs(y - sy) < Math.abs(y - best.y))) best = { y: sy };
  }
  if (best) { res.y = +best.y.toFixed(4); res.preset = isGroundedPreset(player.state.preset) ? player.state.preset : 'standing'; }
  else if (isGroundedPreset(player.state.preset) || player.state.preset === 'ledge_hang') res.preset = 'airborne';
  return res;
}

// ---------- scenario ----------
function newScenario(stage = 'GrNBa.dat') {
  return { version: 1, name: 'untitled', stage, players: [], focus: null, notes: '' };
}
function defaultPlayer(code, port) {
  return {
    port, character: code, costume: 0, x: 0, y: 0, facing: 1, percent: 0, stocks: 4, shield: 60, jumps_used: 0,
    state: { preset: 'standing', action_state: S.meta.presets.standing.action_state, frame: 0 },
    velocity: { self: [0, 0], kb: [0, 0] }, timers: { hitlag: 0, hitstun: 0, intangible: 0, ledge_intangible: 0 }, ledge: null,
  };
}
function setPreset(p, preset) {
  p.state.preset = preset;
  if (S.meta.presets[preset]) p.state.action_state = S.meta.presets[preset].action_state;
}
const player = (port) => S.sc.players.find((p) => p.port === port);
function freePort() { for (const n of [1, 2, 3, 4]) if (!player(n)) return n; return null; }

async function loadStage(file) {
  S.stage = await api(`/api/stage?file=${encodeURIComponent(file)}`);
  S.sc.stage = file;
  document.querySelectorAll('.stage-list button').forEach((b) => b.classList.toggle('active', b.dataset.file === file));
  $('stage-more').value = S.meta.legal.includes(file) ? '' : file;
  fitView(); render();
}
async function loadFighter(code) {
  if (!S.fighters[code]) S.fighters[code] = await api(`/api/fighter?code=${code}`);
  return S.fighters[code];
}

// ---------- rendering ----------
function render() { renderStage(); renderReplayGhosts(); renderPlayers(); renderGhosts(); renderAnim(); renderReadout(); syncInspector(); }

function renderStage() {
  const svg = $('stage'); svg.innerHTML = '';
  const { w, h } = size();
  el('rect', { x: 0, y: 0, width: w, height: h, class: 'dropzone', id: 'bg' }, svg);
  const g = el('g', { id: 'stage-layer' }, svg);
  const step = S.view.scale > 6 ? 5 : 10;
  const [x0, y1] = toWorld(0, 0), [x1, y0] = toWorld(w, h);
  for (let x = Math.ceil(x0 / step) * step; x <= x1; x += step) { const [sx] = toScreen(x, 0); el('line', { x1: sx, y1: 0, x2: sx, y2: h, class: x === 0 ? 'axis' : 'grid' }, g); }
  for (let y = Math.ceil(y0 / step) * step; y <= y1; y += step) { const [, sy] = toScreen(0, y); el('line', { x1: 0, y1: sy, x2: w, y2: sy, class: y === 0 ? 'axis' : 'grid' }, g); }
  const d = S.stage.derived;
  const rect = (b, cls) => { const [ax, ay] = toScreen(b.left, b.top), [bx, by] = toScreen(b.right, b.bottom); el('rect', { x: ax, y: ay, width: bx - ax, height: by - ay, class: cls }, g); };
  if (d.blast_zone) rect(d.blast_zone, 'blast');
  if (d.camera_bounds) rect(d.camera_bounds, 'cam');
  const V = S.stage.collision.vertices;
  // fill solid islands: follow each line's `next` link; a chain that closes is a solid body
  const lines = S.stage.collision.lines, seen = new Set();
  for (const start of lines) {
    if (seen.has(start.id) || start.platform || start.empty) continue;
    const loop = []; let cur = start, ok = false;
    while (cur && !seen.has(cur.id)) { seen.add(cur.id); loop.push(cur); if (cur.next < 0) break; cur = lines[cur.next]; if (cur === start) { ok = true; break; } }
    if (ok && loop.length >= 3) el('polygon', { points: loop.map((l) => toScreen(...V[l.v[0]]).join(',')).join(' '), class: 'stagefill' }, g);
  }
  const cls = { floor: 'l-floor', ceiling: 'l-ceil', right_wall: 'l-wall', left_wall: 'l-wall', dynamic: 'l-dyn' };
  for (const l of S.stage.collision.lines) {
    if (l.empty) continue;
    const [ax, ay] = toScreen(...V[l.v[0]]), [bx, by] = toScreen(...V[l.v[1]]);
    el('line', { x1: ax, y1: ay, x2: bx, y2: by, class: l.platform ? 'l-plat' : (cls[l.group] || 'l-wall') }, g);
  }
  for (const l of mainLedges()) {
    const [sx, sy] = toScreen(l.x, l.y), s = l.side === 'left' ? 1 : -1;
    el('path', { d: `M${sx},${sy} l${-6 * s},-4 l0,8 z`, class: 'ledge' }, g);
  }
  for (const p of d.spawns || []) { const [sx, sy] = toScreen(p[0], p[1]); el('circle', { cx: sx, cy: sy, r: 3, class: 'spawn' }, g); }
}

function renderPlayers() {
  const svg = $('stage');
  const layer = el('g', { id: 'players' }, svg);
  for (const p of S.sc.players) {
    const c = castOf(p.character), hgt = heightOf(p.character), wid = Math.max(0.42 * hgt, 6);
    const color = PORT_COLORS[p.port];
    const g = el('g', { class: 'token' + (S.sel === p.port ? ' sel' : ''), 'data-port': p.port }, layer);
    const [fx, fy] = toScreen(p.x, p.y);
    const bw = wid * S.view.scale, bh = hgt * S.view.scale;
    el('rect', { x: fx - bw / 2, y: fy - bh, width: bw, height: bh, rx: Math.min(bw / 2, 10), class: 'body', fill: color, stroke: color }, g);
    el('circle', { cx: fx, cy: fy, r: 2.5, fill: color }, g); // TopN / feet
    const ax = fx + p.facing * (bw / 2 + 8), ay = fy - bh * 0.72;
    el('path', { d: `M${fx + p.facing * bw * 0.2},${ay} L${ax},${ay} l${-p.facing * 5},-4 M${ax},${ay} l${-p.facing * 5},4`, stroke: color, 'stroke-width': 2, fill: 'none' }, g);
    const lx = fx, ly = fy - bh - 26;
    const t1 = el('text', { x: lx, y: ly, 'text-anchor': 'middle', class: 'lbl' }, g); t1.textContent = `P${p.port} ${c ? c.name : p.character}`;
    const t2 = el('text', { x: lx, y: ly + 17, 'text-anchor': 'middle', class: 'pct', fill: color }, g); t2.textContent = `${Math.round(p.percent)}%`;
    const t3 = el('text', { x: lx, y: fy + 14, 'text-anchor': 'middle', class: 'st' }, g);
    t3.textContent = S.meta.presets[p.state.preset]?.label || p.state.action_state || '';
    g.addEventListener('pointerdown', (e) => startDrag(e, p.port));
  }
}

function renderCapsules(g, caps, fighter) {
  if (!caps || !$('chk-boxes')?.checked) return;
  const whole = Math.max(fighter?.hurt_script || 0, fighter?.hurt_game || 0);
  for (const [ax, ay, bx, by, r, st] of caps.hurt || []) {
    const state = Math.max(st, whole);
    const [sx1, sy1] = toScreen(ax, ay), [sx2, sy2] = toScreen(bx, by);
    el('line', { x1: sx1, y1: sy1, x2: sx2, y2: sy2, 'stroke-width': Math.max(1, 2 * r * S.view.scale), class: 'hurt' + (state === 2 ? ' intang' : state === 1 ? ' invinc' : '') }, g);
  }
  for (const [x, y, px, py, r, dmg, ang] of caps.hit || []) {
    const [sx1, sy1] = toScreen(px, py), [sx2, sy2] = toScreen(x, y);
    const ln = el('line', { x1: sx1, y1: sy1, x2: sx2, y2: sy2, 'stroke-width': Math.max(1, 2 * r * S.view.scale), class: 'hitc' }, g);
    const t = document.createElementNS(SVGNS, 'title'); t.textContent = `${dmg}% · ${ang}°`; ln.appendChild(t);
  }
}
function renderGhosts() {
  const live = S.engine?.connected && S.engine.players;
  if (!live) return;
  const svg = $('stage'); const g = el('g', { id: 'ghosts' }, svg);
  for (const lp of S.engine.players) renderCapsules(g, lp.fighter?.capsules, lp.fighter);
  for (const lp of S.engine.players) {
    const f = lp.fighter; if (!f) continue;
    const code = S.meta.cast.find((c) => c.kind === f.kind)?.code;
    const hgt = code ? heightOf(code) : 16, wid = Math.max(0.42 * hgt, 6);
    const [fx, fy] = toScreen(f.pos[0], f.pos[1]); const color = PORT_COLORS[lp.port];
    el('rect', { x: fx - wid * S.view.scale / 2, y: fy - hgt * S.view.scale, width: wid * S.view.scale, height: hgt * S.view.scale, rx: 6, class: 'ghost', stroke: color }, g);
    const t = el('text', { x: fx, y: fy + 26, 'text-anchor': 'middle', class: 'ghost-lbl', fill: color }, g);
    t.textContent = `live P${lp.port} ${fmt(f.percent, 0)}% ${(f.motion || '').replace(/^ft\w\w_MS_/, '')} f${fmt(f.anim_frame, 0)}`;
  }
}

function renderReadout(wx, wy) {
  const parts = [];
  if (wx !== undefined) parts.push(`x ${fmt(wx)}  y ${fmt(wy)}`);
  const ps = S.sc.players;
  if (ps.length >= 2) { const a = ps[0], b = ps[1]; parts.push(`P${a.port}→P${b.port} dx ${fmt(b.x - a.x)} dy ${fmt(b.y - a.y)}`); }
  parts.push(`zoom ${fmt(S.view.scale, 1)}`);
  $('readout').textContent = parts.join('   ·   ');
}

// ---------- interactions ----------
function svgPoint(e) { const r = $('stage').getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; }

function startDrag(e, port) {
  if (e.button !== 0) return;
  e.stopPropagation(); e.preventDefault();
  select(port);
  const p = player(port); const [sx, sy] = svgPoint(e); const [wx, wy] = toWorld(sx, sy);
  S.drag = { port, ox: p.x - wx, oy: p.y - wy };
  $('stage').setPointerCapture(e.pointerId);
}
function onMove(e) {
  const [sx, sy] = svgPoint(e); const [wx, wy] = toWorld(sx, sy);
  if (S.drag) {
    const p = player(S.drag.port);
    const r = snap(p, wx + S.drag.ox, wy + S.drag.oy, e.altKey);
    p.x = +r.x.toFixed(4); p.y = +r.y.toFixed(4); p.facing = r.facing; p.ledge = keepGrab(r.ledge, p.ledge);
    if (r.preset !== p.state.preset) setPreset(p, r.preset);
    render(); renderReadout(wx, wy); return;
  }
  if (S.pan) {
    S.view.cx = S.pan.cx - (sx - S.pan.sx) / S.view.scale; S.view.cy = S.pan.cy + (sy - S.pan.sy) / S.view.scale;
    render(); return;
  }
  renderReadout(wx, wy);
}
function onDown(e) {
  if (e.button === 2 || e.button === 1 || (e.button === 0 && S.spaceDown)) {
    const [sx, sy] = svgPoint(e); S.pan = { sx, sy, cx: S.view.cx, cy: S.view.cy };
    $('stage').setPointerCapture(e.pointerId); e.preventDefault(); return;
  }
  if (e.button === 0) { select(null); }
}
function onUp(e) { S.drag = null; S.pan = null; try { $('stage').releasePointerCapture(e.pointerId); } catch {} }
function onWheel(e) {
  e.preventDefault();
  const [sx, sy] = svgPoint(e); const [wx, wy] = toWorld(sx, sy);
  S.view.scale = Math.min(40, Math.max(0.6, S.view.scale * (e.deltaY < 0 ? 1.12 : 1 / 1.12)));
  const [nx, ny] = toWorld(sx, sy); S.view.cx += wx - nx; S.view.cy += wy - ny;
  render();
}
async function onDrop(e) {
  e.preventDefault();
  const file = e.dataTransfer.files && e.dataTransfer.files[0];
  if (file && /\.slp$/i.test(file.name)) { await uploadReplay(file); return; }
  const code = e.dataTransfer.getData('text/plain'); if (!code || !castOf(code)) return;
  const port = freePort(); if (!port) { toast('All four ports are in use', true); return; }
  const [sx, sy] = svgPoint(e); const [wx, wy] = toWorld(sx, sy);
  const p = defaultPlayer(code, port);
  p.facing = wx < 0 ? 1 : -1;
  const r = snap(p, wx, wy, e.altKey);
  Object.assign(p, { x: +r.x.toFixed(4), y: +r.y.toFixed(4), facing: r.facing, ledge: r.ledge });
  setPreset(p, r.preset);
  S.sc.players.push(p); S.sc.players.sort((a, b) => a.port - b.port);
  await loadFighter(code); select(port); render();
}
function select(port) { S.sel = port; render(); }
// a re-snapped ledge keeps the chosen grab ("fall" / "quick", see the inspector)
function keepGrab(nl, old) { return nl && old?.grab ? { ...nl, grab: old.grab } : nl; }

function onKey(e) {
  if (e.target.matches('input, textarea, select')) { if (e.key === 's' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); save(); } return; }
  if (e.key === ' ') { S.spaceDown = e.type === 'keydown'; return; }
  if (e.type !== 'keydown') return;
  if (e.key === 's' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); save(); return; }
  if (e.key === '0') { fitView(); render(); return; }
  if (S.replay && (e.key === ',' || e.key === '.' || e.key === '<' || e.key === '>')) { stepReplay((e.key === '.' || e.key === '>' ? 1 : -1) * (e.shiftKey ? 10 : 1)); return; }
  if (e.key === 'Tab' && S.sc.players.length) {
    e.preventDefault(); const ports = S.sc.players.map((p) => p.port); const i = ports.indexOf(S.sel);
    select(ports[(i + 1) % ports.length]); return;
  }
  const p = player(S.sel); if (!p) return;
  const step = e.shiftKey ? 1 : 0.1;
  const nudge = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, step], ArrowDown: [0, -step] }[e.key];
  if (nudge) { e.preventDefault(); p.x = +(p.x + nudge[0]).toFixed(4); p.y = +(p.y + nudge[1]).toFixed(4); render(); return; }
  if (e.key === 'f' || e.key === 'F') { p.facing = -p.facing; render(); return; }
  if (e.key === 'PageUp' || e.key === 'PageDown') { e.preventDefault(); const d = (e.shiftKey ? 10 : 1) * (e.key === 'PageUp' ? 1 : -1); p.percent = Math.max(0, Math.min(999, p.percent + d)); render(); return; }
  if (e.key === 'Delete' || e.key === 'Backspace') { removeSelected(); }
}
function removeSelected() {
  if (S.sel == null) return;
  S.sc.players = S.sc.players.filter((p) => p.port !== S.sel);
  if (S.sc.focus === S.sel) S.sc.focus = null;
  S.sel = null; render();
}

// ---------- inspector ----------
async function syncInspector() {
  const form = $('insp'), p = player(S.sel);
  $('insp-empty').hidden = !!p; form.hidden = !p; if (!p) return;
  if (document.activeElement && form.contains(document.activeElement) && document.activeElement.type !== 'range') return;
  const f = form.elements;
  f.character.value = p.character; f.port.value = p.port; f.preset.value = p.state.preset || '';
  $('row-ledge-grab').hidden = p.state.preset !== 'ledge_hang'; f.ledge_grab.value = p.ledge?.grab || 'fall';
  f.x.value = fmt(p.x, 4); f.y.value = fmt(p.y, 4); f.facing.value = String(p.facing);
  f.percent.value = Math.round(p.percent); f.percent_range.value = Math.min(200, p.percent);
  f.stocks.value = p.stocks; f.jumps_used.value = p.jumps_used; f.shield.value = p.shield;
  f.frame.value = p.state.frame || 0;
  f.svx.value = p.velocity.self[0]; f.svy.value = p.velocity.self[1]; f.kvx.value = p.velocity.kb[0]; f.kvy.value = p.velocity.kb[1];
  f.hitlag.value = p.timers.hitlag; f.hitstun.value = p.timers.hitstun; f.intangible.value = p.timers.intangible; f.ledge_intangible.value = p.timers.ledge_intangible;
  f.focus.checked = S.sc.focus === p.port;
  const fd = await loadFighter(p.character);
  if (f.action_state.dataset.code !== p.character) {
    f.action_state.innerHTML = fd.states.filter((s) => s.name).map((s) => `<option value="${s.name}">${s.id} · ${s.name.replace(/^ft\w\w_MS_/, '')}${s.motion ? ' (' + s.motion + ')' : ''}</option>`).join('');
    f.action_state.dataset.code = p.character;
  }
  f.action_state.value = p.state.action_state || '';
}
function bindInspector() {
  const form = $('insp'), f = form.elements;
  f.character.innerHTML = S.meta.cast.map((c) => `<option value="${c.code}">${c.name}</option>`).join('');
  f.preset.innerHTML = Object.entries(S.meta.presets).map(([k, v]) => `<option value="${k}">${v.label}</option>`).join('');
  form.addEventListener('input', async (e) => {
    const p = player(S.sel); if (!p) return; const n = e.target.name, v = e.target.value;
    const num = (x) => (x === '' ? 0 : Number(x));
    switch (n) {
      case 'character': p.character = v; await loadFighter(v); break;
      case 'port': {
        const np = Number(v); if (player(np) && np !== p.port) { toast(`Port ${np} is taken`, true); f.port.value = p.port; return; }
        if (S.sc.focus === p.port) S.sc.focus = np; p.port = np; S.sel = np; S.sc.players.sort((a, b) => a.port - b.port); break;
      }
      case 'preset': setPreset(p, v); $('row-ledge-grab').hidden = v !== 'ledge_hang'; break;
      case 'ledge_grab': p.ledge = { ...(p.ledge || {}), grab: v }; break;
      case 'x': p.x = num(v); break; case 'y': p.y = num(v); break;
      case 'facing': p.facing = Number(v); break;
      case 'percent': p.percent = Math.max(0, Math.min(999, num(v))); break;
      case 'percent_range': p.percent = num(v); f.percent.value = v; break;
      case 'stocks': p.stocks = num(v); break; case 'jumps_used': p.jumps_used = num(v); break;
      case 'shield': p.shield = Math.max(0, Math.min(60, num(v))); break;
      case 'action_state': p.state.action_state = v; break;
      case 'frame': p.state.frame = num(v); break;
      case 'svx': p.velocity.self[0] = num(v); break; case 'svy': p.velocity.self[1] = num(v); break;
      case 'kvx': p.velocity.kb[0] = num(v); break; case 'kvy': p.velocity.kb[1] = num(v); break;
      case 'hitlag': case 'hitstun': case 'intangible': case 'ledge_intangible': p.timers[n] = num(v); break;
      case 'focus': S.sc.focus = e.target.checked ? p.port : null; break;
    }
    renderStage(); renderPlayers(); renderGhosts();
  });
  $('btn-remove').addEventListener('click', removeSelected);
}

// ---------- persistence ----------
async function refreshList() {
  const list = await api('/api/scenarios');
  $('sel-open').innerHTML = '<option value="">Open…</option>' + list.filter((s) => !s.error).map((s) => `<option value="${s.file.replace(/\.json$/, '')}">${s.name}</option>`).join('');
}
async function save() {
  S.sc.name = $('sc-name').value.trim() || 'untitled'; S.sc.notes = $('sc-notes').value;
  try { const r = await api('/api/scenario', { method: 'POST', body: JSON.stringify(S.sc) }); toast(`Saved ${r.saved}`); refreshList(); }
  catch (e) { toast(e.message, true); }
}
async function openScenario(name) {
  try {
    const sc = await api(`/api/scenario?name=${encodeURIComponent(name)}`);
    S.sc = sc; $('sc-name').value = sc.name; $('sc-notes').value = sc.notes || '';
    for (const p of sc.players) await loadFighter(p.character);
    S.sel = sc.players[0]?.port ?? null; await loadStage(sc.stage);
  } catch (e) { toast(e.message, true); }
}

// ---------- engine ----------
async function pollEngine() {
  try { S.engine = await api('/api/engine/status'); } catch (e) { S.engine = { connected: false, reason: e.message }; }
  const pill = $('engine-pill'), live = S.engine.connected && S.engine.game_id === 'GALE01';
  pill.className = 'pill ' + (live ? 'on' : S.engine.connected ? 'warn' : 'off');
  pill.textContent = live ? `engine: live · ${S.engine.players?.length || 0} fighters` : `engine: ${S.engine.connected ? (S.engine.warning || 'connected') : 'offline'}`;
  pill.title = live ? `${S.engine.exe} (pid ${S.engine.pid})` : (S.engine.reason || '');
  $('btn-capture').disabled = !(live && S.engine.players?.some((p) => p.fighter));
  $('eng-ctl').hidden = !(live && S.engine.managed);
  if (live && S.engine.managed) { $('eng-play').textContent = S.engine.paused ? '▶' : '⏸'; pill.textContent = `engine: ${S.engine.paused ? 'frozen' : 'running'} · ${S.engine.players?.length || 0} fighters`; }
  renderStage(); renderPlayers(); renderGhosts();
  setTimeout(pollEngine, live ? 500 : 3000);
}
function captureFromEngine() {
  const live = S.engine?.players || []; const byState = Object.entries(S.meta.presets);
  const players = [];
  for (const lp of live) {
    const f = lp.fighter; if (!f) continue;
    const code = S.meta.cast.find((c) => c.kind === f.kind)?.code; if (!code) continue;
    const p = defaultPlayer(code, lp.port);
    const preset = byState.find(([, v]) => v.action_state === f.motion)?.[0] || (f.airborne ? 'airborne' : 'standing');
    Object.assign(p, { x: +f.pos[0].toFixed(4), y: +f.pos[1].toFixed(4), facing: f.facing >= 0 ? 1 : -1, percent: +f.percent.toFixed(2),
      stocks: lp.stocks, shield: +f.shield.toFixed(3), jumps_used: f.jumps_used });
    p.state = { preset, action_state: f.motion, frame: Math.round(f.anim_frame) };
    p.velocity = { self: [+f.self_vel[0].toFixed(5), +f.self_vel[1].toFixed(5)], kb: [+f.kb_vel[0].toFixed(5), +f.kb_vel[1].toFixed(5)] };
    p.timers.hitlag = Math.round(f.hitlag);
    players.push(p);
  }
  if (!players.length) { toast('No live fighters to capture', true); return; }
  S.sc.players = players; S.sel = players[0].port; toast(`Captured ${players.length} fighters from the engine`); render();
}
async function applyToEngine() {
  if (!S.sc.players.length) { toast('Add characters first', true); return; }
  const btn = $('btn-apply'); btn.disabled = true; btn.textContent = 'Sending…';
  toast('Booting the engine with this scenario (first time takes ~8 s)…');
  try {
    const r = await api('/api/engine/apply', { method: 'POST', body: JSON.stringify(S.sc) });
    toast(r.applied ? `In the engine and frozen (${r.report.frames} setup frames${r.report.fresh_boot ? ', fresh boot' : ''})` : r.reason, !r.applied);
    showApplyReport(r.report);
  } catch (e) { toast(e.message, true); }
  finally { btn.disabled = false; btn.textContent = 'To engine'; }
}
function showApplyReport(rep) {
  if (!rep) return;
  const rows = rep.players.map((p) => {
    const a = p.actual, q = p.requested, dx = (a.x - q.x).toFixed(2), dy = (a.y - q.y).toFixed(2);
    return `<tr><td>P${p.port} ${p.preset}</td><td>${(a.motion || '').replace(/^ft\w\w_MS_/, '')} f${a.anim_frame}</td><td>${a.x}, ${a.y}</td><td>${dx}, ${dy}</td><td>${p.error || 'ok'}</td></tr>`;
  }).join('');
  $('analysis-body').innerHTML = `<div class="who">Engine apply</div><table><tr><th>player</th><th>state</th><th>engine x, y</th><th>Δ vs requested</th><th></th></tr>${rows}</table>`
    + (rep.warnings?.length ? `<p class="muted small">${rep.warnings.join('<br>')}</p>` : '')
    + '<p class="muted small">Positions are the engine\'s own (e.g. the exact ledge-hang spot); the studio shows them as live outlines.</p>';
}
async function engineOp(op, body = {}) {
  try { S.engine = { ...(await api(`/api/engine/${op}`, { method: 'POST', body: JSON.stringify(body) })) }; renderStage(); renderReplayGhosts(); renderPlayers(); renderGhosts(); }
  catch (e) { toast(e.message, true); }
}

// ---------- analysis ----------
async function analyze() {
  S.sc.name = $('sc-name').value.trim() || 'untitled';
  const body = $('analysis-body'); body.textContent = 'Analyzing…';
  try {
    const r = await api('/api/analyze', { method: 'POST', body: JSON.stringify(S.sc) });
    const parts = [];
    for (const p of r.players) {
      if (S.sc.focus && S.sc.focus !== p.port) continue;
      parts.push(`<div class="who" style="color:${PORT_COLORS[p.port]}">P${p.port} ${p.character} · ${Math.round(p.percent)}% · ${p.situation}</div>`);
      if (p.nearest_ledge) parts.push(`<div class="muted small">nearest ledge: ${p.nearest_ledge.side}, dx ${p.nearest_ledge.dx}, dy ${p.nearest_ledge.dy}</div>`);
      parts.push('<table><tr><th>option</th><th>active</th><th>intangible</th><th>ends</th></tr>');
      for (const o of p.options) {
        const act = o.active ? o.active.slice(0, 3).map(([a, b]) => `${a}–${b}`).join(', ') : (o.first_active ?? '—');
        const inv = o.intangible ? o.intangible.map(([a, b]) => `${a}–${b ?? '…'}`).join(', ') : '—';
        const end = o.iasa ? `IASA ${o.iasa}` : (o.anim_frames ? `${o.anim_frames}f` : '');
        parts.push(`<tr><td>${o.option}<br><span class="tag">${o.motion}${o.timing && o.timing !== 'catchup' && o.timing !== 'normal' ? ' · timing ' + o.timing : ''}</span></td><td>${act}</td><td>${inv}</td><td>${end}</td></tr>`);
      }
      parts.push('</table>');
    }
    for (const pr of r.pairs) parts.push(`<div class="muted small">P${pr.ports[0]}↔P${pr.ports[1]}: distance ${pr.distance} (dx ${pr.dx}, dy ${pr.dy}); P${pr.ports[0]} ${pr.a_faces_b ? 'faces' : 'faces away from'} P${pr.ports[1]}</div>`);
    const kn = (r.knowledge || []).filter((g) => g.results && g.results.length);
    if (kn.length) {
      parts.push('<div class="who">From the community</div>');
      for (const g of kn) {
        parts.push(`<div class="muted small" style="margin-top:6px">${g.label}</div>`);
        for (const x of g.results.slice(0, 3)) {
          const txt = x.text.replace(/</g, '&lt;').slice(0, 260);
          parts.push(`<div class="small" style="margin:3px 0 6px"><a href="${x.url}" target="_blank" rel="noopener">${x.title}${x.heading ? ' › ' + x.heading : ''}</a><br><span class="muted">${txt}${x.text.length > 260 ? '…' : ''}</span></div>`);
        }
      }
    } else if ((r.knowledge || []).some((g) => g.error)) {
      parts.push(`<p class="muted small">Community corpus: ${(r.knowledge.find((g) => g.error) || {}).error}</p>`);
    }
    parts.push(`<p class="muted small">${r.provenance}</p>`);
    body.innerHTML = parts.join('');
  } catch (e) { body.textContent = e.message; }
}

// ---------- replays ----------
async function refreshReplayDirs() {
  const dirs = await api('/api/replay/dirs');
  $('rp-dir').innerHTML = dirs.map((d) => `<option value="${d.path}">${d.label}</option>`).join('') || '<option value="">(no replay folders)</option>';
  if (dirs.length) await refreshReplayFiles();
}
async function refreshReplayFiles() {
  const dir = $('rp-dir').value; if (!dir) return;
  const files = await api(`/api/replay/list?dir=${encodeURIComponent(dir)}`);
  $('rp-file').innerHTML = '<option value="">Choose a replay…</option>' + files.map((f) =>
    `<option value="${f.path}">${f.name} · ${new Date(f.mtime * 1000).toLocaleDateString()}</option>`).join('');
}
async function uploadReplay(file) {
  try {
    const r = await fetch(`/api/replay/upload?name=${encodeURIComponent(file.name)}`, { method: 'POST', body: file });
    const j = await r.json(); if (!r.ok) throw new Error(j.error || 'upload failed');
    await loadReplay(j.path); refreshReplayDirs();
  } catch (e) { toast(e.message, true); }
}
async function loadReplay(path) {
  try {
    const enc = encodeURIComponent(path);
    const [sum, tr] = await Promise.all([api(`/api/replay/summary?path=${enc}`), api(`/api/replay/tracks?path=${enc}`)]);
    stopReplay();
    S.replay = { path, sum, tr, frame: Math.max(0, tr.first), playing: false };
    for (const p of sum.ports) for (const c of p.characters) if (castOf(c)) await loadFighter(c);
    if (sum.stage && sum.stage !== S.sc.stage) await loadStage(sum.stage);
    const sl = $('rp-slider'); sl.min = tr.first; sl.max = tr.last; sl.value = S.replay.frame;
    $('rp-bar').hidden = false;
    $('rp-info').textContent = `v${sum.version} · ${sum.ports.map((p) => `P${p.port} ${p.characters.map((c) => castOf(c)?.name || c).join('/')}${p.code ? ' (' + p.code + ')' : ''}`).join(' vs ')}${sum.start_at ? ' · ' + sum.start_at.slice(0, 10) : ''}`;
    render(); updateReplayLabel();
    if (has('moments')) loadMoments(path);
  } catch (e) { toast(`Replay: ${e.message}`, true); }
}
async function loadMoments(path) {
  const box = $('rp-moments'); box.innerHTML = ''; $('rp-ticks').innerHTML = '';
  try {
    const ms = await api(`/api/moments?path=${encodeURIComponent(path)}`);
    const rv = has('review') ? (await api(`/api/review/for?path=${encodeURIComponent(path)}`).catch(() => ({}))).moments || {} : {};
    $('rp-ticks').innerHTML = ms.map((m) => `<option value="${m.frame}"></option>`).join('');
    if (!ms.length) { box.innerHTML = '<span class="muted small">No searchable moments found.</span>'; return; }
    box.innerHTML = `<div class="muted small">Moments to search (click to jump, then "Exact in engine" and Search):</div>` + ms.map((m, i) =>
      `<button class="mini moment" data-i="${i}" title="${m.what}${m.then ? ' → ' + m.then : ''}${reviewNote(rv[m.frame])}">${m.frame} · ${m.situation} · P${m.focus}</button>`
      + (rv[m.frame]?.report ? `<button class="mini review" data-report="${rv[m.frame].report}" title="open the engine search of this moment">search</button>` : '')).join('');
    box.querySelectorAll('.review').forEach((b) => b.addEventListener('click', async () => {
      try { S.search = await api(`/api/search/report?file=${encodeURIComponent(b.dataset.report)}`); renderSearch(); toast('Search report of this moment loaded'); }
      catch (e) { toast(e.message, true); }
    }));
    box.querySelectorAll('.moment').forEach((b) => b.addEventListener('click', () => {
      const m = ms[Number(b.dataset.i)];
      if (!S.replay) return;
      // the focus is applied to the scenario "Use this frame" or "Exact in engine" builds
      S.replay.frame = m.frame; S.replay.moment = m; updateReplayLabel(); render();
      box.querySelectorAll('.moment').forEach((x) => x.classList.toggle('on', x === b));
      toast(`${m.what} (frame ${m.frame})${m.then ? '; then: ' + m.then : ''}. The search focus will be P${m.focus}`);
    }));
  } catch (e) { box.textContent = e.message; }
}
function reviewNote(e) {
  // a reviewed moment's verdict (ssbm.analysis.review) for its tooltip
  if (!e || e.error) return e?.error ? `
review: ${e.error}` : '';
  const best = e.best?.[0];
  let s = best ? `
search best: ${best.name} (worst case ${best.worst_case ?? best.score})` : '';
  if (e.choice?.kind_rank) s += `
their choice ~ ${e.choice.closest_program}: kind ${e.choice.kind_rank} of ${e.choice.kinds} (worst case ${e.choice.worst_case ?? e.choice.score})`;
  if (e.vs_their_choice?.best_answers?.length) s += `
best answers: ${e.vs_their_choice.best_answers.map((a) => a.name).join(', ')}`;
  return s;
}
function momentFocus(R, sc) {
  // a moment chosen from the list sets the focus while the scrubber stays near it
  const m = R.moment;
  if (m && Math.abs(R.frame - m.frame) <= 30 && sc.players.some((p) => p.port === m.focus)) { sc.focus = m.focus; S.sel = m.focus; }
}
function updateReplayLabel() {
  if (!S.replay) return;
  const f = S.replay.frame, t = Math.max(0, f) / 60;
  $('rp-frame').textContent = `frame ${f} · ${Math.floor(t / 60)}:${(t % 60).toFixed(2).padStart(5, '0')}`;
  $('rp-slider').value = f;
}
function stepReplay(d) {
  if (!S.replay) return;
  S.replay.frame = Math.min(S.replay.tr.last, Math.max(S.replay.tr.first, S.replay.frame + d));
  updateReplayLabel(); render();
}
function stopReplay() { if (S.replay) S.replay.playing = false; $('rp-play').textContent = '▶'; }
function playReplay() {
  if (!S.replay) return;
  S.replay.playing = !S.replay.playing; $('rp-play').textContent = S.replay.playing ? '⏸' : '▶';
  let last = performance.now(), acc = 0;
  const tick = (now) => {
    if (!S.replay || !S.replay.playing) return;
    acc += now - last; last = now;
    const n = Math.floor(acc / (1000 / 60)); acc -= n * (1000 / 60);
    if (n) { if (S.replay.frame >= S.replay.tr.last) { stopReplay(); return; } stepReplay(n); }
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
}
function renderReplayGhosts() {
  const R = S.replay; if (!R) return;
  const svg = $('stage'); const g = el('g', { id: 'replay-ghosts' }, svg);
  const i = R.frame - R.tr.first;
  for (const [port, c] of Object.entries(R.tr.ports)) {
    if (c.x[i] === null || c.x[i] === undefined) continue;
    const code = c.char[i], hgt = heightOf(code), wid = Math.max(0.42 * hgt, 6), color = PORT_COLORS[port];
    const [fx, fy] = toScreen(c.x[i], c.y[i]);
    el('rect', { x: fx - wid * S.view.scale / 2, y: fy - hgt * S.view.scale, width: wid * S.view.scale, height: hgt * S.view.scale, rx: 6, class: 'rghost', stroke: color }, g);
    const ax = fx + c.facing[i] * (wid * S.view.scale / 2 + 7), ay = fy - hgt * S.view.scale * 0.72;
    el('line', { x1: fx, y1: ay, x2: ax, y2: ay, stroke: color, 'stroke-width': 2 }, g);
    const mname = (R.tr.motion_names[code] || {})[String(c.motion[i])] || c.motion[i];
    const t = el('text', { x: fx, y: fy - hgt * S.view.scale - 8, 'text-anchor': 'middle', class: 'rghost-lbl', fill: color }, g);
    t.textContent = `P${port} ${castOf(code)?.name || code} ${Math.round(c.percent[i])}% · ${mname} f${c.frame[i]}`;
  }
}
async function useReplayFrame() {
  const R = S.replay; if (!R) return;
  try {
    const sc = await api(`/api/replay/scenario?path=${encodeURIComponent(R.path)}&frame=${R.frame}`);
    for (const p of sc.players) await loadFighter(p.character);
    S.sc = sc; $('sc-name').value = sc.name; $('sc-notes').value = sc.notes || '';
    S.sel = sc.players[0]?.port ?? null; stopReplay(); momentFocus(R, sc);
    await loadStage(sc.stage);
    (sc.source?.warnings || []).forEach((w) => toast(w, true));
    toast(`Scenario from replay frame ${R.frame}`);
  } catch (e) { toast(e.message, true); }
}
async function exactReplayFrame() {
  const R = S.replay; if (!R) return;
  const btn = $('rp-exact'); btn.disabled = true; btn.textContent = 'Re-simulating…';
  toast(`Re-simulating the replay to frame ${R.frame} in the engine (about 1 s per 150 frames)…`);
  try {
    const r = await api('/api/replay/exact', { method: 'POST', body: JSON.stringify({ path: R.path, frame: R.frame }) });
    const sc = r.scenario;
    for (const p of sc.players) await loadFighter(p.character);
    S.sc = sc; $('sc-name').value = sc.name; $('sc-notes').value = sc.notes || '';
    S.sel = sc.players[0]?.port ?? null; stopReplay(); momentFocus(R, sc);
    await loadStage(sc.stage);
    S.engine = r.status; render();
    const v = sc.source.verify || {};
    const div = v.first_divergence;
    toast(div ? `Exact state at frame ${R.frame}, but the re-simulation diverged at frame ${div.frame} (${div.who} ${div.field})`
              : `Exact state at frame ${R.frame} in the engine (${v.frames_checked ?? 0} fighter-frames verified against the replay)`, !!div);
  } catch (e) { toast(e.message, true); }
  finally { btn.disabled = false; btn.textContent = 'Exact in engine'; }
}
async function reviewReplay() {
  const R = S.replay; if (!R) return;
  const btn = $('rp-review'); btn.disabled = true;
  try {
    const { id } = await api('/api/review/start', { method: 'POST', body: JSON.stringify({ path: R.path, workers: 4 }) });
    toast('Reviewing the replay in the engine: every moment gets an exact state and a search (minutes each)');
    let shown = 0;
    const poll = async () => {
      const j = await api(`/api/search/status?id=${id}`);
      btn.textContent = j.total ? `Review ${j.done}/${j.total}` : 'Reviewing…';
      if (j.done > shown && S.replay?.path === R.path) { shown = j.done; loadMoments(R.path); }
      if (j.state === 'running') { setTimeout(poll, 5000); return; }
      btn.disabled = false; btn.textContent = 'Review';
      if (j.state === 'error') toast(j.error, true); else toast('Replay review finished');
    };
    poll();
  } catch (e) { toast(e.message, true); btn.disabled = false; }
}
function bindReplay() {
  $('rp-dir').addEventListener('change', refreshReplayFiles);
  $('rp-file').addEventListener('change', (e) => e.target.value && loadReplay(e.target.value));
  $('rp-slider').addEventListener('input', (e) => { if (!S.replay) return; S.replay.frame = Number(e.target.value); updateReplayLabel(); render(); });
  $('rp-prev').addEventListener('click', (e) => stepReplay(e.shiftKey ? -10 : -1));
  $('rp-next').addEventListener('click', (e) => stepReplay(e.shiftKey ? 10 : 1));
  $('rp-play').addEventListener('click', playReplay);
  $('rp-use').addEventListener('click', useReplayFrame);
  $('rp-exact').addEventListener('click', exactReplayFrame);
  $('rp-review').addEventListener('click', reviewReplay);
  $('rp-close').addEventListener('click', () => { stopReplay(); S.replay = null; $('rp-bar').hidden = true; $('rp-info').textContent = ''; $('rp-moments').innerHTML = ''; $('rp-ticks').innerHTML = ''; render(); });
  refreshReplayDirs().catch(() => {});
}

// ---------- engine search ----------
async function refreshSearchList() {
  try {
    const list = await api('/api/search/list');
    $('sel-search').innerHTML = '<option value="">Earlier results…</option>' + list.map((f) => `<option value="${f.file}">${f.file.replace(/\.json$/, '')}</option>`).join('');
  } catch {}
}
async function startSearch() {
  const focus = S.sc.focus || S.sel || S.sc.players[0]?.port;
  if (!player(focus)) { toast('Pick the focus character (tick Focus in the inspector)', true); return; }
  if (S.sc.players.length < 2) { toast('Add an opponent', true); return; }
  S.sc.name = $('sc-name').value.trim() || 'untitled';
  $('btn-search').disabled = true;
  try {
    if (S.sc.source?.state_file) toast(`Searching from the exact replay state (frame ${S.sc.source.frame})`);
    const situation = $('sel-situation').value || null;
    const { id } = await api('/api/search/start', { method: 'POST', body: JSON.stringify({ scenario: S.sc, focus, workers: 6, situation }) });
    const t0 = performance.now();
    const poll = async () => {
      const j = await api(`/api/search/status?id=${id}`);
      $('search-status').textContent = `${j.state === 'running' ? 'running' : j.state}: ${j.progress || ''} · ${((performance.now() - t0) / 1000).toFixed(0)} s`;
      if (j.state === 'running') { setTimeout(poll, 1000); return; }
      $('btn-search').disabled = false;
      if (j.state === 'error') { toast(j.error, true); return; }
      S.search = j.result; renderSearch(); refreshSearchList();
    };
    poll();
  } catch (e) { toast(e.message, true); $('btn-search').disabled = false; }
}
function ldName(r) { return r.name || `ledgedash j${r.t1} ad${r.t2} ${r.angle}deg w0`; }
const SITUATION = { ledge: 'Ledge', shield: 'Shield (out-of-shield options)', techchase: 'Tech chase', edgeguard: 'Edgeguard', recovery: 'Recovery', throw: 'Throw follow-ups', di: 'DI and survival', cc: 'Crouch cancel', 'shield pressure': 'Shield pressure (attacking a shield)', neutral: 'Neutral' };
function cellButtons(f, o) {
  const key = `${f} | ${o}`;
  return `<button class="mini" data-ghostcell="${key}">ghost</button><button class="mini" data-play="${f}" data-opp="${o}">engine</button>`;
}
function renderSearch() {
  const R = S.search; if (!R) return;
  const sit = R.situation || 'ledge';
  const names = { max: 'Most intangibility', recommended: 'Recommended', most_forgiving: 'Most forgiving' };
  const parts = [`<div class="muted small"><b>${SITUATION[sit] || sit}</b> · ${castOf(R.focus.character)?.name} (P${R.focus.port}) vs ${castOf(R.opponent.character)?.name} · ${R.phase_a.length} options, ${R.matrix.rows.length}×${R.matrix.cols.length} matrix · ${R.total_s}s${R.start_state ? ' · from an exact replay state' : ''}</div>`];
  const rec = R.recommendation || {};
  for (const k of ['recommended', 'max', 'most_forgiving']) {
    const r = rec[k]; if (!r) continue;
    if (k === 'most_forgiving' && rec.recommended && ldName(rec.recommended) === ldName(r)) continue;
    parts.push(`<div class="rec"><b>${names[k]}</b>: drop, jump ${r.t1}f later${r.drift ? ' holding toward the stage' : ''}, airdodge ${r.t2}f after the jump at ${r.angle}° down → <b>${r.galint}</b> intangible frames when actionable; ${Math.round((r.neighbour_success ?? 0) * 100)}% of ±1 frame/angle neighbours succeed${r.worst_neighbour != null ? ` (worst ${r.worst_neighbour})` : ''}.
      <span class="group"><button class="mini" data-ghost="${ldName(r)}">ghost</button><button class="mini" data-play="${ldName(r)}">play in engine</button></span></div>`);
  }
  const endOf = (x) => x.hit_taken_frame != null ? 'hit f' + x.hit_taken_frame : x.helpless_offstage ? 'helpless' : String(x.end.motion).replace(/^ft\w\w_MS_/, '');
  const btns = (o) => `<td><button class="mini" data-ghost="${o.name}">ghost</button><button class="mini" data-play="${o.name}">engine</button></td>`;
  if (sit === 'ledge') {
    const top = R.phase_a.slice(0, 12).map((o) => { const x = o.outcome;
      return `<tr><td>${o.name}</td><td>${x.actionable_onstage_frame ?? '—'}</td><td>${x.intangible_left_at_actionable ?? '—'}</td><td>${endOf(x)}</td>${btns(o)}</tr>`; }).join('');
    parts.push(`<div class="who">Best options vs no coverage</div><table><tr><th>option</th><th>actionable</th><th>intang.</th><th>end</th><th></th></tr>${top}</table>`);
  } else {
    const top = R.phase_a.slice(0, 14).map((o) => { const x = o.outcome;
      return `<tr><td>${o.name}</td><td>${x.damage_dealt}</td><td>${x.damage_taken}</td><td>${x.grabbed_opp_frame != null ? 'f' + x.grabbed_opp_frame : '—'}</td><td>${endOf(x)}</td>${btns(o)}</tr>`; }).join('');
    const vs = { shield: 'the attacker\'s default attack, no follow-up', techchase: 'a victim who misses the tech and lies',
      edgeguard: 'the default recovery (jump, up-B toward high)', recovery: 'an edgeguarder who waits',
      throw: 'a victim who does nothing', di: 'the attacker\'s forward smash',
      cc: 'the attacker\'s down tilt, no follow-up' }[sit] || 'the opponent\'s default option';
    parts.push(`<div class="who">Best options vs ${vs}</div><table><tr><th>option</th><th>dealt</th><th>taken</th><th>grab</th><th>end</th><th></th></tr>${top}</table>`);
  }
  if (R.punishes) {
    const rows = Object.entries(R.punishes).slice(0, 10).map(([f, os]) => `<tr><td>${f}</td><td>${os.length}</td><td class="small">${os.slice(0, 6).join(', ')}${os.length > 6 ? ', …' : ''}</td><td>${cellButtons(f, os[0])}</td></tr>`).join('');
    parts.push(`<div class="who">Out-of-shield punishes</div><div class="muted small">options that hit or grab the attacker first, per attacker option (attack + follow-up)</div>
      <table><tr><th>option</th><th>beats</th><th>attacker options</th><th></th></tr>${rows}</table>`);
  }
  if (R.coverage) {
    const margin = (c) => c.reaction_margin == null ? '—' : c.reaction_margin >= 0 ? `<b>+${c.reaction_margin}</b>` : `<span class="fail">${c.reaction_margin}</span>`;
    const rows = Object.entries(R.coverage).map(([o, c]) => `<tr><td>${o}</td><td>${c.chase_count ?? c.options.length}</td><td>${c.before_count ?? '—'}</td><td>${c.latest_wait ?? '—'}</td><td>${c.commit ?? '—'}</td><td>${c.seen != null ? c.seen + ` <span class="muted small">(+${c.identified_after})</span>` : '—'}</td><td>${margin(c)}</td><td>${c.options[0] ? cellButtons(c.options[0], o) : ''}</td></tr>`).join('');
    parts.push(`<div class="who">Tech chase coverage</div><div class="muted small">per victim option: chaser options that hit or grab after the victim commits (chase) and before it (in the air or on the ground: a reset), the latest chaser start (wait, frames) that still chases it, the frame the victim commits (tech/getup animation starts) and the difference (positive = reactable by that many frames)${R.landing_frame != null ? ` · victim lands on frame ${R.landing_frame}` : ''}</div>
      <table><tr><th>victim option</th><th>chase</th><th>before</th><th>latest start</th><th>commit</th><th>seen</th><th>margin</th><th></th></tr>${rows}</table>
      <div class="muted small">seen: the frame the option can be told apart from the victim's other options by eye (whole-body difference, measured in the engine per character; + frames after its commit). margin: latest start − seen − ${R.reaction_frames ?? 15} frames of reaction time; positive is reactable with that many frames to spare.</div>`);
  }
  const lm = R.ledgedash_map?.['1'];
  if (lm) {
    const angles = Object.keys(Object.values(lm)[0] || {}).sort((a, b) => a - b);
    const rows = Object.keys(lm).sort((a, b) => a - b).map((t2) => `<tr><th>ad${t2}</th>${angles.map((a) => {
      const v = lm[t2][a]; if (v === null || v === undefined) return '<td class="fail">x</td>';
      return `<td style="background: rgba(79,209,197,${Math.min(0.85, v / 10)})">${v}</td>`;
    }).join('')}</tr>`).join('');
    parts.push(`<div class="who">Ledgedash map (jump 1f after drop)</div><div class="muted small">rows: airdodge frame after the jump · cols: angle below horizontal · cell: intangible frames left when actionable (x = failed)</div>
      <table class="heat"><tr><th></th>${angles.map((a) => `<th>${a}°</th>`).join('')}</tr>${rows}</table>`);
  }
  const lh = R.ledgedash_by_height, le = R.ledgedash_by_ecb, jo = R.jump_on, rg = R.regrab_ledgedash, ld = R.ledgedash_drift, lu = R.ledgedash_up;
  if (lh || le || jo || rg || ld || lu) {
    const line = (label, x) => x?.best ? `<div class="small">${label}: <b>${x.best.name}</b> → ${x.best.galint ?? x.best.intangible_left_at_actionable ?? 0} intangible frames, actionable on frame ${x.best.actionable ?? x.best.actionable_onstage_frame} (${x.working}${x.of ? '/' + x.of : ''} variants work)
      <button class="mini" data-ghost="${x.best.name}">ghost</button><button class="mini" data-play="${x.best.name}">engine</button></div>` : `<div class="small muted">${label}: none of the variants reached the stage actionable</div>`;
    const grab = R.ledge_grab ? `<div class="muted small">Ledge grabbed ${{ quick: 'straight from the stage', upb: 'out of up-B' }[R.ledge_grab] || 'from a fall'}: the grab and the double jump keep the collision box's bottom from before the grab, which sets how soon the airdodge can land.</div>` : '';
    const sd = R.ledgedash_seed;
    const seed = sd ? `<div class="small">Most this character gets from this grab (engine, ${sd.stage.replace('.dat', '')}): <b>${sd.galint}</b> intangible frames: drop, jump ${sd.t1 === 1 ? 'the next frame' : sd.t1 + ' frames later'}${sd.drift ? ` holding toward the stage (${Math.min(1, Math.round(sd.drift * 127) / 80).toFixed(2)})` : ''}, airdodge ${sd.t2} frame${sd.t2 === 1 ? '' : 's'} after the jump at ${sd.angle}° below horizontal.</div>` : '';
    parts.push(`<div class="who">Other ways back on stage</div>${grab}${seed}${ld ? line('Ledgedash, holding toward the stage on the jump', ld) : ''}${line('Ledgedash, airdodge once above the stage', lh)}${le ? line('Ledgedash, airdodge once the collision box clears the stage', le) : ''}${rg ? line('Double jump, regrab, then ledgedash', rg) : ''}${line('Jump onto the stage, no airdodge', jo)}${lu?.best ? line('Airdodge up right after the jump (works from a hang grabbed out of up-B)', lu) : ''}`);
  }
  if (R.knowledge?.length) {
    const badge = { consistent: 'ok', contradicted: 'bad', partially_consistent: 'part' };
    const items = R.knowledge.map((c) => `<li><span class="tag ${badge[c.status] || ''}">${c.status.replace('_', ' ')}</span> ${c.statement}
      <a href="${c.url}" target="_blank" rel="noopener" class="muted small">source</a></li>`).join('');
    parts.push(`<div class="who">What the community says</div><ul class="claims">${items}</ul>
      <p class="muted small">Claims extracted from community text (SmashWiki, public guides); "consistent" ones were checked against the engine or the game's data, the rest are not verified.</p>`);
  }
  if (R.throws) {
    const rows = Object.entries(R.throws).map(([t, x]) => `<tr><td>${t}</td><td class="small">${x.best_followup ?? '—'}</td><td>${x.covers}</td><td class="small">${x.uncovered.slice(0, 4).join(', ')}${x.uncovered.length > 4 ? ', …' : ''}</td></tr>`).join('');
    parts.push(`<div class="who">Throw follow-ups</div><div class="muted small">per throw: the follow-up that lands on the most DI/tech choices of the victim, how many it covers, and the choices nothing covers</div>
      <table><tr><th>throw</th><th>best follow-up</th><th>covers</th><th>escapes</th></tr>${rows}</table>`);
  }
  if (R.kills) {
    const rows = Object.entries(R.kills).map(([o, fs]) => `<tr><td>${o}</td><td>${fs.length}</td><td class="small">${fs.slice(0, 5).join(', ')}${fs.length > 5 ? ', …' : ''}</td><td>${cellButtons(fs[0], o)}</td></tr>`).join('');
    parts.push(`<div class="who">Edgeguards that kill</div><table><tr><th>recovery</th><th>kills</th><th>options</th><th></th></tr>${rows || '<tr><td colspan="4" class="muted">none within the horizon</td></tr>'}</table>`);
  }
  if (R.survival) {
    const rows = Object.entries(R.survival).filter(([, v]) => v.hits).sort((a, b) => (b[1].kills_against_best - a[1].kills_against_best) || (a[1].surviving_inputs - b[1].surviving_inputs))
      .map(([o, v]) => `<tr><td>${o}</td><td class="${v.kills_against_best ? 'fail' : ''}">${v.kills_against_best ? 'kills anyway' : v.kills_with_no_di ? 'kills without DI' : 'no kill'}</td><td>${v.surviving_inputs}/${v.of}</td><td class="small">${v.best_input}</td><td>${cellButtons(v.best_input, o)}</td></tr>`).join('');
    const miss = Object.entries(R.survival).filter(([, v]) => !v.hits).map(([o]) => o);
    parts.push(`<div class="who">Survival per attack</div><div class="muted small">every DI, SDI, ASDI and crouch-cancel input against each attack; "kills anyway" means no input survives${miss.length ? '; out of reach from here: ' + miss.join(', ') : ''}</div>
      <table><tr><th>attack</th><th>outcome</th><th>inputs that survive</th><th>best input</th><th></th></tr>${rows}</table>`);
  }
  if (R.crouch_cancel) {
    const lim = R.cc_limits?.moves || {};
    const span = (rows) => (rows || []).map((r) => r.grounded_until == null ? 'never' : r.grounded_until >= (R.cc_limits?.top_percent ?? 300) ? 'always' : r.grounded_until + '%').join(' / ') || '—';
    const pct = R.focus_percent;
    const rows = Object.entries(R.crouch_cancel).filter(([, v]) => v.hits).map(([a, v]) => `<tr><td>${a}</td><td class="${v.crouch_held ? '' : 'fail'}">${v.crouch_held ? 'held' : 'launched'}</td><td>${v.advantage ?? '—'}</td>
      <td class="small">${v.guaranteed.slice(0, 4).map((g) => g.answer + (g.grab ? ' (grab)' : ` (${g.min_damage}%)`)).join(', ') || '—'}</td>
      <td class="small">${span(lim[a]?.crouch)}</td><td class="small">${span(lim[a]?.asdi)}</td>
      <td>${v.guaranteed[0] ? cellButtons('crouch, ' + v.guaranteed[0].answer, a + ', shield') : ''}</td></tr>`).join('');
    const miss = Object.entries(R.crouch_cancel).filter(([, v]) => !v.hits).map(([a]) => a);
    parts.push(`<div class="who">Crouch cancel per attack${pct != null ? ` (at ${pct}%)` : ''}</div>
      <div class="muted small">crouching with the stick held down (crouch cancel, ASDI down, DI down). advantage: frames the crouching fighter acts before the attacker after the hit. guaranteed: answers that land against every follow-up tried (shield, spot dodge, jab, grab, down tilt, wavedash back). limits: the highest percent the fighter stays grounded, per spacing (close / mid / tip), crouching and standing with ASDI down${R.cc_limits ? '' : ' (not measured for this pair yet)'}${miss.length ? '; out of reach from here: ' + miss.join(', ') : ''}</div>
      <table><tr><th>attack</th><th>crouch</th><th>adv.</th><th>guaranteed answers</th><th>CC limit</th><th>ASDI limit</th><th></th></tr>${rows}</table>
      <button class="mini" id="btn-cc-limits" title="Bisect the percent for every attack, spacing and defence in hidden engines (a few minutes)">${R.cc_limits ? 'Re-measure' : 'Measure'} the percent limits for this pair</button>`);
  }
  if (R.cc_hitboxes?.moves) {
    // every hitbox of every attack, from the game's scripts: its limit follows from its own numbers
    const H = R.cc_hitboxes, top = H.top_percent;
    const pc = (v) => v == null ? '<span class="fail">launches</span>' : v >= top ? 'always' : v + '%';
    const pct = R.focus_percent;
    const rows = Object.values(H.moves).map((m) => m.hitboxes.map((h, i) => {
      const holds = pct == null || h.crouch_cancel_until == null ? '' : (pct <= h.crouch_cancel_until ? 'held' : 'fail');
      const late = (h.engine || []).map((e) => e.note).filter(Boolean)[0];
      const eng = (h.engine?.length ? (h.engine.every((e) => e.agrees) ? 'engine agrees' : 'engine differs') : '') + (late ? `; standing: ${late}` : '');
      return `<tr>${i === 0 ? `<td rowspan="${m.hitboxes.length}">${m.move}${m.hits > 1 ? ` <span class="muted small">(${m.hits} hits)</span>` : ''}</td>` : ''}
        <td>${m.hits > 1 ? 'hit ' + h.hit + ', ' : ''}#${h.id}</td><td>${h.frames[0]}–${h.frames[1]}</td><td>${h.damage}%</td><td>${h.angle === 361 ? 'Sakurai' : h.angle + '°'}</td>
        <td>${h.set_kb ? 'set ' + h.set_kb : h.base_kb + ' / ' + h.kb_growth}</td><td class="${holds}">${pc(h.crouch_cancel_until)}</td><td>${pc(h.asdi_down_until)}</td><td class="small muted">${eng}</td></tr>`;
    }).join('')).join('');
    parts.push(`<details class="cc-hitboxes"><summary class="who">Crouch cancel by hitbox (${Object.keys(H.moves).length} attacks)</summary>
      <div class="muted small">Every hitbox of ${castOf(H.attacker)?.name}'s attacks against ${castOf(H.defender)?.name} (weight ${H.defender_weight}), from the game's own move scripts. A hitbox leaves the defender on the ground while its knockback stays under ${H.kb_tumble}; the limits are the highest percent before the hit at which that holds, crouching (crouch cancel, ASDI down) and standing with ASDI down. Where several hitboxes touch the defender, the lowest # wins. "engine agrees": the engine measured this hitbox and got the same limit.</div>
      <div class="scroll"><table><tr><th>attack</th><th>hitbox</th><th>frames</th><th>damage</th><th>angle</th><th>base / growth</th><th>crouching</th><th>standing</th><th></th></tr>${rows}</table></div></details>`);
  }
  if (R.di_recheck) {
    const d = R.di_recheck;
    const nm = (v) => castOf(v === 'focus' ? R.focus.character : R.opponent.character)?.name;
    const ch = Object.entries(R.cells || {}).filter(([, ev]) => ev.di && ev.di.best !== 'no DI')
      .sort((a, b) => Math.abs(b[1].score - b[1].di.score_no_di) - Math.abs(a[1].score - a[1].di.score_no_di)).slice(0, 8);
    const rows = ch.map(([k, ev]) => { const [f, o] = k.split(' | ');
      return `<tr><td class="small">${f}</td><td class="small">${o}</td><td>${nm(ev.di.victim)}</td><td class="small">${ev.di.best}</td><td>${ev.di.score_no_di} → ${ev.score}</td><td>${cellButtons(f, o)}</td></tr>`; }).join('');
    parts.push(`<div class="who">DI re-check</div><div class="muted small">${d.cells} cells where someone was hit (in the ${d.rows.length} best rows) were re-run with ${d.reactions.length} DI, SDI and ASDI reactions for the fighter hit, who keeps its best; ${d.changed} changed. Every table here already uses the DI results.</div>
      ${rows ? `<table><tr><th>option</th><th>answer</th><th>hit</th><th>best DI</th><th>score</th><th></th></tr>${rows}</table>` : ''}`);
  }
  if (R.recoveries) {
    const rows = Object.entries(R.recoveries).map(([o, fs]) => `<tr><td>${o}</td><td>${fs.length}</td><td class="small">${fs.slice(0, 5).join(', ')}${fs.length > 5 ? ', …' : ''}</td><td>${cellButtons(fs[0], o)}</td></tr>`).join('');
    parts.push(`<div class="who">Recoveries that get back</div><table><tr><th>edgeguard</th><th>get back</th><th>recoveries</th><th></th></tr>${rows || '<tr><td colspan="4" class="muted">none within the horizon</td></tr>'}</table>`);
  }
  if (R.reaction?.options?.length) {
    const rows = R.reaction.options.slice(0, 10).map((r) => `<tr><td>${r.option}</td><td>${r.worst_case}</td><td class="small">${r.answer}</td><td>${r.commit ?? '—'}</td><td>${cellButtons(r.option, r.answer)}</td></tr>`).join('');
    parts.push(`<div class="who">Against an opponent who reacts (${R.reaction.frames} frames)</div><div class="muted small">the opponent picks, per option, its best answer among those that start at least ${R.reaction.frames} frames after the option can be told apart by eye (its commit frame, shown, plus the frames until it looks different from the other options, where measured); blind guesses made earlier are left out</div>
      <table><tr><th>option</th><th>worst case</th><th>answer</th><th>commit</th><th></th></tr>${rows}</table>`);
  }
  if (R.population?.by_row) {
    const P = R.population;
    const shares = Object.entries(P.answers_used || P.shares).map(([a, p]) => `${a} ${Math.round(p * 100)}%`).join(', ');
    const rows = Object.entries(P.by_row).slice(0, 10).map(([o, v]) => `<tr><td>${o}</td><td>${v}</td><td><button class="mini" data-ghost="${o}">ghost</button><button class="mini" data-play="${o}" data-opp="">engine</button></td></tr>`).join('');
    parts.push(`<div class="who">Against how players answer (${P.n} answers, ${P.percent_range.map((x) => Math.round(x)).join('–')}%)</div>
      <div class="muted small">${shares}. From ${P.source}; each option's expected score against that mix, an answer's share spread over its timings.</div>
      <table><tr><th>option</th><th>expected</th><th></th></tr>${rows}</table>`);
  }
  if (R.execution && Object.keys(R.execution).length) {
    const rows = Object.entries(R.execution).map(([o, x]) => `<tr><td>${o}</td><td>${x.worst_case}</td><td>${x.held == null ? '—' : Math.round(x.held * 100) + '%'}</td>
      <td class="small">${x.breaks.length ? x.breaks.join(', ') : '<span class="muted">none</span>'}</td><td>${cellButtons(o, x.columns[0])}</td></tr>`).join('');
    parts.push(`<div class="who">Execution: how forgiving the top options are</div>
      <div class="muted small">Each option re-run as a person misses it (a wait or a stick hold a frame shorter or longer, a press after a reaction a frame late, a diagonal stick 3° off) against the four answers that hold it lowest. Held: the share of those runs within 5 points of the option's own result; breaks: the misses that make its worst case worse.</div>
      <table><tr><th>option</th><th>worst case</th><th>held</th><th>breaks</th><th></th></tr>${rows}</table>`);
  }
  if (R.beats) {
    const rows = Object.entries(R.beats).map(([o, fs]) => `<tr><td>${o}</td><td>${fs.length}</td><td class="small">${fs.slice(0, 5).join(', ')}${fs.length > 5 ? ', …' : ''}</td>
      <td class="small">${(R.whiff_punishes?.[o] || []).slice(0, 3).join(', ')}</td><td>${cellButtons(fs[0], o)}</td></tr>`).join('');
    parts.push(`<div class="who">Neutral at ${R.distance} units: what beats each option</div>
      <div class="muted small">For each of ${castOf(R.opponent.character)?.name}'s options, ${castOf(R.focus.character)?.name}'s options that hit or grab first without being hit first; whiff punishes connect after the opponent's move missed.${R.unanswered?.length ? ` Nothing answers: ${R.unanswered.join(', ')}.` : ''}</div>
      <div class="scroll"><table><tr><th>opponent</th><th>answers</th><th>examples</th><th>whiff punishes</th><th></th></tr>${rows}</table></div>`);
  }
  if (R.punished_by) {
    const rows = Object.entries(R.punished_by).slice(0, 16).map(([f, os]) => `<tr><td>${f}</td><td>${os.length}</td><td class="small">${os.slice(0, 5).join(', ')}${os.length > 5 ? ', …' : ''}</td><td>${cellButtons(f, os[0])}</td></tr>`).join('');
    parts.push(`<div class="who">Shield pressure: out-of-shield punishes</div>
      <div class="muted small">Each attack and follow-up with the out-of-shield options that hit or grab the attacker first. ${R.safe?.length ? `Safe against every option tried: ${R.safe.slice(0, 8).join(', ')}.` : 'None is safe against every option tried.'}</div>
      <table><tr><th>attack, follow-up</th><th>punished by</th><th>options</th><th></th></tr>${rows}</table>`);
  }
  const eq = R.equilibrium;
  parts.push(`<div class="who">Against coverage (mixed strategy, value ${eq.value})</div>
    <div class="small">${castOf(R.focus.character)?.name}: ${eq.focus_mix.map(([n, p]) => `${n} ${Math.round(p * 100)}%`).join(', ')}</div>
    <div class="small">${castOf(R.opponent.character)?.name}: ${eq.opponent_mix.map(([n, p]) => `${n} ${Math.round(p * 100)}%`).join(', ')}</div>
    <p class="muted small">Payoffs come from a first heuristic (damage, stocks, getting back on stage, remaining intangibility); the engine resolves every interaction exactly.</p>`);
  $('search-body').innerHTML = parts.join('');
  $('search-body').querySelectorAll('[data-ghost]').forEach((b) => b.addEventListener('click', () => playGhost(b.dataset.ghost)));
  $('search-body').querySelectorAll('[data-ghostcell]').forEach((b) => b.addEventListener('click', () => playGhost(b.dataset.ghostcell, true)));
  $('search-body').querySelectorAll('[data-play]').forEach((b) => b.addEventListener('click', () => playInEngine(b.dataset.play, b.dataset.opp)));
  $('btn-cc-limits')?.addEventListener('click', measureCC);
  $('search-status').textContent = `results: ${R.scenario}`;
}
async function measureCC() {
  const R = S.search; if (!R) return;
  const attacker = R.opponent.character, defender = R.focus.character;
  $('btn-cc-limits').disabled = true;
  try {
    const { id } = await api('/api/cc/start', { method: 'POST', body: JSON.stringify({ attacker, defender }) });
    const t0 = performance.now();
    const poll = async () => {
      const j = await api(`/api/search/status?id=${id}`);
      $('search-status').textContent = `crouch-cancel limits: ${j.progress || j.state} · ${((performance.now() - t0) / 1000).toFixed(0)} s`;
      if (j.state === 'running') { setTimeout(poll, 2000); return; }
      if (j.state === 'error') { toast(j.error, true); return; }
      if (S.search === R) { R.cc_limits = await api(`/api/cc/limits?attacker=${attacker}&defender=${defender}`); renderSearch(); }
    };
    poll();
  } catch (e) { toast(e.message, true); }
}
function playGhost(name, cell = false) {
  const R = S.search; const tr = cell ? R?.cell_traces?.[name] : R?.traces?.[name];
  if (!tr) { toast('No trace stored for this option', true); return; }
  S.anim = { name, tr, frame: 0 };
  let last = performance.now(), acc = 0;
  const tick = (now) => {
    if (!S.anim || S.anim.name !== name) return;
    acc += now - last; last = now;
    const n = Math.floor(acc / (1000 / 60)); acc -= n * (1000 / 60);
    if (n) { S.anim.frame += n; render(); }
    if (S.anim.frame < tr.focus.length - 1) requestAnimationFrame(tick);
    else setTimeout(() => { if (S.anim && S.anim.name === name) { S.anim = null; render(); } }, 1200);
  };
  requestAnimationFrame(tick);
}
function renderAnim() {
  const A = S.anim, R = S.search; if (!A || !R) return;
  const svg = $('stage'); const g = el('g', { id: 'anim' }, svg);
  const i = Math.min(A.frame, A.tr.focus.length - 1);
  const sides = [['focus', R.focus.port, R.focus.character], ['opp', R.opponent.port, R.opponent.character]];
  for (const [side, port, code] of sides) {
    const [x, y, m] = A.tr[side][i]; const hgt = heightOf(code), wid = Math.max(0.42 * hgt, 6), color = PORT_COLORS[port];
    const [fx, fy] = toScreen(x, y);
    el('rect', { x: fx - wid * S.view.scale / 2, y: fy - hgt * S.view.scale, width: wid * S.view.scale, height: hgt * S.view.scale, rx: 6, class: 'aghost', stroke: color }, g);
    const t = el('text', { x: fx, y: fy - hgt * S.view.scale - 8, 'text-anchor': 'middle', class: 'aghost-lbl', fill: color }, g);
    t.textContent = `${R.motion_names[String(m)] || m}`;
  }
  const lbl = el('text', { x: 14, y: 24, class: 'aghost-lbl', fill: 'var(--accent-2)' }, g);
  lbl.textContent = `${A.name} · frame ${i}`;
}
async function playInEngine(name, opp) {
  const R = S.search; const prog = R?.programs?.[name];
  if (!prog) { toast('No input program stored for this option', true); return; }
  if (!(S.engine?.connected && S.engine.managed)) { toast('Send the scenario to the engine first (the visible game window)', true); return; }
  const programs = { [R.slots.focus]: prog };
  if (opp && R.coverage_programs?.[opp]) programs[R.slots.opp] = R.coverage_programs[opp];
  try {
    toast(`Playing "${name}"${opp ? ` vs "${opp}"` : ''} in the engine…`);
    S.engine = await api('/api/engine/program', { method: 'POST', body: JSON.stringify({ programs, frames: R.horizon }) });
    render();
  } catch (e) { toast(e.message, true); }
}
function bindSearch() {
  $('btn-search').addEventListener('click', startSearch);
  $('sel-search').addEventListener('change', async (e) => {
    if (!e.target.value) return;
    try { S.search = await api(`/api/search/report?file=${encodeURIComponent(e.target.value)}`); renderSearch(); } catch (err) { toast(err.message, true); }
  });
  if (has('search')) refreshSearchList();
  bindKnowledge();
}

// ---------- knowledge ----------
let kbTimer = null;
async function searchKnowledge() {
  const q = $('kb-q').value.trim();
  const chars = $('kb-scene').checked ? [...new Set(S.sc.players.map((p) => p.character))].join(',') : '';
  if (!q && !chars) { $('kb-body').innerHTML = '<span class="muted">Type a few words, or add characters to the scenario.</span>'; return; }
  try {
    const rows = await api(`/api/kb/claims?q=${encodeURIComponent(q)}&chars=${chars}&status=${$('kb-status').value}&limit=40`);
    const badge = { consistent: 'ok', contradicted: 'bad', partially_consistent: 'part' };
    $('kb-body').innerHTML = rows.length ? `<ul class="claims">${rows.map((c) => `<li><span class="tag ${badge[c.status] || ''}">${c.status.replace('_', ' ')}</span> ${c.statement}
      <a href="${c.url}" target="_blank" rel="noopener" class="muted small">${c.source}</a></li>`).join('')}</ul>` : '<span class="muted">No claims match.</span>';
  } catch (e) { $('kb-body').textContent = e.message; }
}
function bindKnowledge() {
  const later = () => { clearTimeout(kbTimer); kbTimer = setTimeout(searchKnowledge, 300); };
  $('kb-q').addEventListener('input', later);
  $('kb-status').addEventListener('change', searchKnowledge);
  $('kb-scene').addEventListener('change', searchKnowledge);
}

// ---------- boot ----------
function has(feature) { return (S.meta?.features || []).includes(feature); }
async function init() {
  S.meta = await api('/api/meta');
  // panels of features this copy lacks (an extension adds them: ssbm/studio/server.py) stay hidden
  document.querySelectorAll('[data-feature]').forEach((el) => { if (!has(el.dataset.feature)) el.hidden = true; });
  if (has('analyze')) $('analysis-body').textContent = 'Press Analyze for ground-truth options and frame data.';
  const list = $('stage-list');
  for (const file of S.meta.legal) {
    const s = S.meta.stages.find((x) => x.file === file);
    const b = document.createElement('button'); b.textContent = s.name; b.dataset.file = file;
    b.addEventListener('click', () => loadStage(file)); list.appendChild(b);
  }
  $('stage-more').innerHTML += S.meta.stages.filter((s) => !S.meta.legal.includes(s.file)).map((s) => `<option value="${s.file}">${s.name}</option>`).join('');
  $('stage-more').addEventListener('change', (e) => e.target.value && loadStage(e.target.value));
  const cast = $('cast');
  for (const c of S.meta.cast) {
    const d = document.createElement('div'); d.className = 'chip'; d.draggable = true;
    d.innerHTML = `<span class="ini">${initials(c.name)}</span><span class="nm">${c.name}</span>`;
    d.title = `${c.name}: weight ${c.weight}, fall ${c.terminal_velocity} / FF ${c.fast_fall_velocity}, jumpsquat ${c.jumpsquat}`;
    d.addEventListener('dragstart', (e) => e.dataTransfer.setData('text/plain', c.code));
    cast.appendChild(d);
  }
  const svg = $('stage');
  svg.addEventListener('pointermove', onMove); svg.addEventListener('pointerdown', onDown);
  svg.addEventListener('pointerup', onUp); svg.addEventListener('wheel', onWheel, { passive: false });
  svg.addEventListener('contextmenu', (e) => e.preventDefault());
  svg.addEventListener('dragover', (e) => e.preventDefault()); svg.addEventListener('drop', onDrop);
  window.addEventListener('keydown', onKey); window.addEventListener('keyup', onKey);
  window.addEventListener('resize', () => render());
  bindInspector();
  bindReplay();
  bindSearch();
  $('chk-boxes').addEventListener('change', () => render());
  $('btn-new').addEventListener('click', () => { S.sc = newScenario(S.sc?.stage || 'GrNBa.dat'); $('sc-name').value = S.sc.name; $('sc-notes').value = ''; S.sel = null; render(); });
  $('btn-save').addEventListener('click', save);
  $('sel-open').addEventListener('change', (e) => e.target.value && openScenario(e.target.value));
  $('btn-export').addEventListener('click', () => {
    const blob = new Blob([JSON.stringify(S.sc, null, 2)], { type: 'application/json' });
    const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = `${(S.sc.name || 'scenario').replace(/[^\w.-]+/g, '-')}.json`; a.click();
  });
  $('file-import').addEventListener('change', async (e) => {
    const f = e.target.files[0]; if (!f) return;
    try { const sc = JSON.parse(await f.text()); S.sc = sc; $('sc-name').value = sc.name || 'imported'; $('sc-notes').value = sc.notes || ''; for (const p of sc.players || []) await loadFighter(p.character); await loadStage(sc.stage || 'GrNBa.dat'); }
    catch (err) { toast(`Import failed: ${err.message}`, true); }
  });
  $('btn-analyze').addEventListener('click', analyze);
  $('btn-capture').addEventListener('click', captureFromEngine);
  $('btn-apply').addEventListener('click', applyToEngine);
  $('eng-reset').addEventListener('click', () => engineOp('reset'));
  $('eng-play').addEventListener('click', () => engineOp(S.engine?.paused ? 'play' : 'pause'));
  $('eng-step1').addEventListener('click', () => engineOp('step', { frames: 1 }));
  $('eng-step10').addEventListener('click', () => engineOp('step', { frames: 10 }));
  S.sc = newScenario(); $('sc-name').value = S.sc.name;
  await loadStage('GrNBa.dat');
  refreshList(); pollEngine();
  window.__studio = { S, toScreen, toWorld }; // test hook (scripts/studio_smoke.py)
}
init().catch((e) => toast(e.message, true));
