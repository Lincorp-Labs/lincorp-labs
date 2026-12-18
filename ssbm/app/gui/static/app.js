/* Lincorp Labs: the page of the clickable app. Plain JavaScript, no build step, nothing from the internet.
   It talks only to the app on this PC (the /api routes of ssbm.app.gui.server), with the key the app put in the
   address it opened. Everything shown is built with textContent, never from HTML strings. */
"use strict";

const S = {
  token: "", state: null, vocab: null, menus: null,
  view: "home",            // home | wizard | a menu node id
  wizardStep: 1, wizardIso: "", wizardJob: null,
  jobs: new Map(),         // id -> {id, title, state, events, card, parts, log, prompts, progress, meta}
  selected: null,          // the job shown in the dock
  preview: null,           // a routed question waiting for missing slots
  moreExamples: false, lost: 0, closed: false,
};
const FINAL = ["done", "error", "cancelled"];
const STATE_WORDS = { queued: "Queued", running: "Running", waiting: "Needs Your Answer", done: "Done", error: "Stopped On An Error", cancelled: "Cancelled" };
const LANE_WORDS = { scene: "Runs In The Engine", heavy: "Takes A While" };

// ---- small helpers ----------------------------------------------------------------------------------------------------
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "text") el.textContent = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "value") el.value = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
const $ = (id) => document.getElementById(id);
function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); return el; }
function charName(code) { const c = (S.vocab ? S.vocab.chars : []).find((x) => x[0] === code); return c ? c[1] : code; }

async function api(path, opts) {
  const o = opts || {};
  const init = { method: o.method || (o.body ? "POST" : "GET"), headers: { "X-Lab-Token": S.token }, cache: "no-store" };
  if (o.body) { init.headers["Content-Type"] = "application/json"; init.body = JSON.stringify(o.body); }
  if (o.signal) init.signal = o.signal;
  const r = await fetch("/api/" + path, init);
  if (o.raw) return r;
  let data = null;
  try { data = await r.json(); } catch (e) { data = null; }
  if (!r.ok) throw new Error((data && data.error) || ("The app answered " + r.status));
  return data;
}

function curtain(title, text) {
  $("curtain-title").textContent = title;
  $("curtain-text").textContent = text;
  $("curtain").hidden = false;
}

// ---- start ------------------------------------------------------------------------------------------------------------
async function boot() {
  const url = new URL(location.href);
  const t = url.searchParams.get("t");
  if (t) {
    sessionStorage.setItem("lab-token", t);
    url.searchParams.delete("t");
    history.replaceState(null, "", url.pathname + (url.search || ""));
  }
  S.token = sessionStorage.getItem("lab-token") || "";
  if (!S.token) {
    curtain("Open The App From Its Own Window", "This page needs the key the app makes each time it starts. Start Lincorp Labs (melee.exe, or python -m ssbm.app): it opens this page with the key.");
    return;
  }
  try {
    [S.state, S.vocab, S.menus] = await Promise.all([api("state"), api("vocab"), api("menus")]);
  } catch (e) {
    curtain("The App Is Not Answering", "Start Lincorp Labs again (melee.exe, or python -m ssbm.app); it opens this page with a fresh key. (" + e.message + ")");
    return;
  }
  $("version").textContent = S.state.version;
  $("home").addEventListener("click", () => go("home"));
  $("quit").addEventListener("click", quit);
  $("modal-close").addEventListener("click", closeModal);
  $("modal").addEventListener("mousedown", (e) => { if (e.target === $("modal")) closeModal(); });
  document.addEventListener("keydown", onKey);
  try { for (const j of (await api("jobs")).jobs.slice(-8)) adoptJob(j); } catch (e) { /* none to show */ }
  go(S.state.first_run ? "wizard" : "home");
  setInterval(heartbeat, 10000);
}

function onKey(e) {
  if (e.key === "Escape") {
    if (!$("modal").hidden) { closeModal(); e.preventDefault(); }
    else if (S.preview) { S.preview = null; renderView(); e.preventDefault(); }
  } else if (e.key === "/" && !/^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement.tagName) && $("modal").hidden) {
    const box = $("ask-input");
    if (box) { box.focus(); e.preventDefault(); }
  }
}

async function heartbeat() {
  if (S.closed) return;
  try {
    await api("ping");
    S.lost = 0;
  } catch (e) {
    if (++S.lost >= 2) curtain("The App Has Stopped", "Its window was closed, or it was quit. Start Lincorp Labs again; it opens this page with a fresh key.");
  }
}

async function refresh() {
  try {
    const before = JSON.stringify([S.menus, S.state && S.state.first_run]);
    [S.state, S.menus] = await Promise.all([api("state"), api("menus")]);
    renderStrip();
    // the home view is redrawn only when its tiles changed, so a question being typed is left alone
    if (S.view !== "home" || before !== JSON.stringify([S.menus, S.state.first_run])) renderView(true);
  } catch (e) { /* the heartbeat reports a stopped app */ }
}

async function quit() {
  const busy = [...S.jobs.values()].some((j) => !FINAL.includes(j.state));
  if (busy && !confirm("Something is still running. Quit and stop it?")) return;
  S.closed = true;
  try { await api("quit", { method: "POST", body: {} }); } catch (e) { /* it is going away */ }
  curtain("Lincorp Labs Has Closed", "You can close this tab. Start the app again whenever you like; what was measured is kept.");
}

// ---- navigation -------------------------------------------------------------------------------------------------------
function go(view) {
  S.view = view;
  S.preview = null;
  renderStrip();
  renderView();
  window.scrollTo({ top: 0 });
}

function renderStrip() {
  const st = S.state, strip = clear($("strip"));
  if (!st) return;
  const pill = (k, v, cls) => h("span", { class: "pill" + (cls ? " " + cls : "") }, h("span", { class: "k", text: k }), h("b", { text: v }));
  if (st.first_run) {
    strip.append(h("button", { class: "pill warn", type: "button", onclick: () => go("wizard") }, h("b", { text: "Setup Needed" })));
  }
  strip.append(pill("You", st.main ? st.main.name : "Not Chosen"));
  strip.append(pill("Engine", { sim: "Sim (Fast)", dolphin: "Dolphin", "": "Not Set Up" }[st.engine]));
  strip.append(pill("Frame Data", st.frame_data.have + " Of " + st.frame_data.of));
  strip.append(pill("Replay Sets", String(st.sets.length)));
  const crumbs = clear($("crumbs"));
  if (S.view !== "home") {
    const name = S.view === "wizard" ? "Setup Wizard" : (S.menus[S.view] ? S.menus[S.view].short : S.view);
    crumbs.append(h("button", { type: "button", onclick: () => go("home"), text: "Home" }), h("span", { class: "sep", text: "/" }), h("span", { text: name }));
  }
}

function renderView(keepFocus) {
  const view = $("view"), asking = $("asking");
  const was = keepFocus && document.activeElement && $("main").contains(document.activeElement) && !$("feed").contains(document.activeElement)
    ? document.activeElement : null;
  const active = was && was.id, caret = was && typeof was.selectionStart === "number" ? [was.selectionStart, was.selectionEnd] : null;
  const typed = $("ask-input") ? $("ask-input").value : "";
  clear(view);
  clear(asking);
  $("main").classList.toggle("below", S.view === "wizard");
  if (S.view === "wizard") view.append(wizard());
  else if (S.view === "home") { asking.append(askBox(typed)); view.append(tiles("main")); }
  else view.append(nodeHead(S.view), tiles(S.view));
  if (active && $(active)) {
    $(active).focus();
    if (caret) { try { $(active).setSelectionRange(caret[0], caret[1]); } catch (e) { /* not a text field */ } }
  } else if (!keepFocus && S.view === "home" && $("ask-input") && $("modal").hidden) $("ask-input").focus();
}

// ---- the Ask box ------------------------------------------------------------------------------------------------------
function askBox(typed) {
  const input = h("input", { id: "ask-input", type: "text", autocomplete: "off", spellcheck: "false", maxlength: "500",
    placeholder: "Ask in your own words: how many frames is marth's fair", "aria-label": "Your question", value: typed || "" });
  const form = h("form", { class: "ask-row", onsubmit: (e) => { e.preventDefault(); ask(input.value); } },
    input, h("button", { class: "primary", type: "submit", text: "Ask" }));
  const ex = S.vocab.examples || [];
  const chips = h("div", { class: "chips" },
    ex.slice(0, 5).map((x) => h("button", { class: "chip", type: "button", text: x.q, onclick: () => { input.value = x.q; ask(x.q); } })),
    h("button", { class: "chip", type: "button", text: S.moreExamples ? "Fewer Examples" : "More Examples",
      onclick: () => { S.moreExamples = !S.moreExamples; renderView(); } }));
  const box = h("section", { class: "ask" },
    h("h2", { text: "Ask A Question" }),
    h("p", { class: "lede", text: "Frame data, engine scenes and replay statistics from your own copy of the game. \"I\", \"my\" and a move with no owner mean your own character." }),
    form, chips);
  if (S.moreExamples) {
    box.append(h("div", { class: "examples" }, ex.map((x) => h("button", { type: "button", onclick: () => { input.value = x.q; ask(x.q); } },
      h("span", { text: x.q }), x.note ? h("span", { class: "note", text: x.note }) : null))));
  }
  if (S.preview) box.append(previewBox());
  return box;
}

async function ask(q) {
  q = (q || "").trim();
  if (!q) return;
  let r;
  try { r = await api("route", { body: { q } }); } catch (e) { return toast(e.message); }
  const missing = r.fields.filter((f) => r.missing.includes(f.name));
  if (missing.length) {
    S.preview = { route: r, fields: missing };
    renderView();
    const first = document.querySelector(".reading select, .reading input");
    if (first) first.focus();
    return;
  }
  S.preview = null;
  if ($("ask-input")) $("ask-input").value = "";
  startJob({ kind: "ask", q }, { q, intent: r.intent, args: r.args });
}

function previewBox() {
  const r = S.preview.route;
  const fs = fieldSet(S.preview.fields);
  const run = () => {
    const v = fs.values();
    if (!v) return;
    const q = r.q;
    S.preview = null;
    if ($("ask-input")) $("ask-input").value = "";
    renderView();
    startJob({ kind: "ask", q, args: v }, { q, intent: r.intent, args: Object.assign({}, r.args, v) });
  };
  return h("form", { class: "reading", onsubmit: (e) => { e.preventDefault(); run(); } },
    h("div", { class: "read-line", text: "Reading This As: " + r.about }),
    r.note ? h("div", { class: "muted", text: r.note }) : null,
    h("div", { class: "muted", text: "It needs one more thing:" }),
    fs.el,
    h("div", { class: "actions" },
      h("button", { class: "primary", type: "submit", text: "Run" }),
      h("button", { class: "ghost", type: "button", text: "Never Mind", onclick: () => { S.preview = null; renderView(); } })));
}

let toastTimer = null;
function toast(text) {
  let t = $("toast");
  if (!t) {
    t = h("div", { id: "toast", class: "err toast", role: "alert" });
    document.body.append(t);
  }
  t.textContent = text;
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, 6000);
}

// ---- tiles ------------------------------------------------------------------------------------------------------------
function nodeHead(id) {
  const n = S.menus[id];
  return h("div", { class: "node-head" }, h("h2", { text: n.short }), h("p", { text: n.guard || n.title }));
}

function tiles(id) {
  const n = S.menus[id];
  const wrap = h("div", { class: "tiles" });
  if (!n) return wrap;
  if (id === "setup") {
    wrap.append(tile("Setup Wizard", "Your character, your disc image, the engines and the optional extras, step by step", "", () => { S.wizardStep = 1; go("wizard"); }));
  }
  if (n.guard) {
    wrap.append(tile("Import My Games", n.guard, "", () => runAction({ method: "import_my_games", title: "Import My Games" })));
    return wrap;
  }
  for (const it of n.items) {
    if (it.go === "ask") continue;
    // the terminal's line is the tile's description, without the part the title already says
    let words = it.label;
    if (words.toLowerCase().startsWith(it.short.toLowerCase()) && /^([?:]|\s\(|$)/.test(words.slice(it.short.length))) {
      words = words.slice(it.short.length).replace(/^[?:.\s]+/, "");
      const inner = words.match(/^\((.*)\)$/);
      if (inner) words = inner[1];
    }
    words = words.charAt(0).toUpperCase() + words.slice(1);
    const el = tile(it.short, it.blocked || words, LANE_WORDS[it.lane] || "", () => openItem(it));
    if (it.blocked) el.classList.add("blocked");
    wrap.append(el);
  }
  return wrap;
}

function tile(title, text, lane, onclick) {
  return h("button", { class: "tile", type: "button", onclick },
    h("span", { class: "t", text: title }), h("span", { class: "d", text }), lane ? h("span", { class: "lane", text: lane }) : null);
}

function openItem(it) {
  const [kind, name, arg] = it.action;
  if (it.blocked) return toast(it.blocked);
  if (it.go === "menu") return go(name);
  if (it.go === "form") return openForm({ intent: name, preset: arg || {}, title: it.short });
  if (it.go === "method_form") return openForm({ method: name, title: it.short });
  if (it.go === "main") return pickCharacter();
  if (name === "progress_focus") return pickFocus();
  if (name === "first_setup") { S.wizardStep = 2; return go("wizard"); }
  if (kind === "method") return runAction({ method: name, kwargs: arg || {}, title: it.short });
}

function runAction(a) {
  return startJob({ kind: "action", method: a.method, kwargs: a.kwargs || {}, title: a.title }, { method: a.method });
}

// ---- forms ------------------------------------------------------------------------------------------------------------
function fieldSet(fields) {
  const inputs = {};
  const el = h("div", { class: "fields" });
  fields.forEach((f, n) => {
    const id = "f-" + f.name + "-" + Math.random().toString(36).slice(2, 7);
    let input;
    if (f.kind === "choice") {
      input = h("select", { id });
      const hasDefault = f.default !== null && f.default !== undefined && f.choices.some((c) => c[0] === f.default);
      if (!f.required && !hasDefault) input.append(h("option", { value: "", text: f.empty || "Not Given" }));
      else if (f.required && !hasDefault) input.append(h("option", { value: "", text: "Choose One" }));
      for (const [v, words] of f.choices) input.append(h("option", { value: v, text: words.charAt(0).toUpperCase() + words.slice(1) }));
      input.value = hasDefault ? f.default : "";
    } else if (f.kind === "number") {
      input = h("input", { id, type: "number", step: "any", inputmode: "decimal",
        placeholder: f.default !== null && f.default !== undefined ? String(f.default) : "" });
    } else {
      input = h("input", { id, type: "text", autocomplete: "off", value: f.kind === "text" && typeof f.default === "string" ? f.default : "" });
    }
    inputs[f.name] = { f, input };
    el.append(h("div", { class: "field" }, h("label", { for: id, text: f.label }), input, f.hint ? h("div", { class: "hint", text: f.hint }) : null));
  });
  return {
    el, inputs,
    values() {
      const out = {};
      let bad = null;
      for (const { f, input } of Object.values(inputs)) {
        const v = input.value.trim();
        input.parentElement.classList.toggle("bad", f.required && !v);
        if (f.required && !v) bad = bad || input;
        if (v !== "") out[f.name] = f.kind === "number" ? Number(v) : v;
      }
      if (bad) { bad.focus(); return null; }
      return out;
    },
  };
}

async function openForm(spec) {
  let form;
  const q = spec.method ? "method=" + encodeURIComponent(spec.method)
    : "intent=" + encodeURIComponent(spec.intent) + "&preset=" + encodeURIComponent(JSON.stringify(spec.preset || {}));
  try { form = await api("form?" + q); } catch (e) { return toast(e.message); }
  const title = spec.title || form.title || spec.intent;
  if (spec.values) for (const f of form.fields) if (f.name in spec.values) f.default = spec.values[f.name];
  const submit = (values) => {
    closeModal();
    if (spec.method === "matchup_sheet") return startJob({ kind: "action", method: "matchup_sheet", kwargs: { opp: values.opp }, title: "Matchup Sheet: " + charName(values.opp) }, { method: spec.method });
    if (spec.method === "free_scene") return startJob(Object.assign({ kind: "free_scene" }, values), { method: spec.method });
    const args = Object.assign({}, form.preset, values);
    return startJob({ kind: "intent", intent: spec.intent, args, title }, { intent: spec.intent, args, preset: spec.preset || {}, title });
  };
  if (!form.fields.length) return submit({});
  const fs = fieldSet(form.fields);
  if (spec.values) for (const [k, v] of Object.entries(spec.values)) if (fs.inputs[k]) fs.inputs[k].input.value = v;
  const body = h("form", { onsubmit: (e) => { e.preventDefault(); const v = fs.values(); if (v) submit(v); } },
    h("p", { class: "about", text: form.about.charAt(0).toUpperCase() + form.about.slice(1) + "." }),
    fs.el,
    h("div", { class: "form-actions" },
      h("button", { class: "primary", type: "submit", text: "Run" }),
      h("button", { class: "ghost", type: "button", text: "Cancel", onclick: closeModal }),
      h("span", { class: "muted", text: "Enter runs it, Esc closes" })));
  openModal(title, body);
}

let lastFocus = null;
function openModal(title, body, wide) {
  lastFocus = document.activeElement;
  $("modal-title").textContent = title;
  clear($("modal-body")).append(body);
  document.querySelector(".modal-box").classList.toggle("wide", !!wide);
  $("modal").hidden = false;
  const first = $("modal-body").querySelector("select, input, button");
  if (first) first.focus();
}
function closeModal() {
  $("modal").hidden = true;
  clear($("modal-body"));
  if (lastFocus && document.contains(lastFocus)) lastFocus.focus();
}

function charGrid(current, onpick) {
  return h("div", { class: "chargrid" }, S.vocab.chars.map(([code, name]) =>
    h("button", { type: "button", "aria-pressed": code === current ? "true" : "false", text: name, onclick: () => onpick(code) })));
}

function pickCharacter() {
  openModal("Your Character", h("div", {},
    h("p", { class: "about", text: "\"I\", \"my\" and a move with no owner mean this character, and the menus ask only for the opponent." }),
    charGrid(S.state.main && S.state.main.code, async (code) => { await setMain(code); closeModal(); })), true);
}

async function setMain(code) {
  try {
    S.state = await api("settings", { body: { main: code } });
    S.menus = await api("menus");
    renderStrip();
    renderView();
  } catch (e) { toast(e.message); }
}

async function pickFocus() {
  let d;
  try { d = await api("focus"); } catch (e) { return toast(e.message); }
  const boxes = d.metrics.map((m) => {
    const id = "focus-" + m.key;
    const box = h("input", { type: "checkbox", id, value: m.key });
    box.checked = d.focus.includes(m.key);
    return { box, row: h("div", { class: "field" }, h("label", { for: id }, box, " " + m.label), h("div", { class: "hint", text: m.what })) };
  });
  const body = h("form", { onsubmit: async (e) => {
    e.preventDefault();
    const got = boxes.filter((b) => b.box.checked).map((b) => b.box.value);
    if (got.length !== 2) return toast("Choose exactly two.");
    try { S.state = await api("settings", { body: { progress_focus: got } }); S.menus = await api("menus"); closeModal(); renderView(); }
    catch (err) { toast(err.message); }
  } },
    h("p", { class: "about", text: "The two habits My Progress charts over time, next to master level." }),
    h("div", { class: "fields" }, boxes.map((b) => b.row)),
    h("div", { class: "form-actions" }, h("button", { class: "primary", type: "submit", text: "Save" }),
      h("button", { class: "ghost", type: "button", text: "Cancel", onclick: closeModal })));
  openModal("My Two Focus Habits", body);
}

// ---- jobs -------------------------------------------------------------------------------------------------------------
async function startJob(body, meta) {
  let made;
  try { made = await api("jobs", { body }); } catch (e) { toast(e.message); return null; }
  const job = newJob(made.id, made.title || body.title || body.q || "", meta || {});
  watch(job);
  return job;
}

function adoptJob(info) {
  // a job that was started before this page was (re)loaded: its events are read again from the first
  if (S.jobs.has(info.id)) return;
  const job = newJob(info.id, info.title, info.meta || {});
  job.replayed = FINAL.includes(info.state);
  watch(job);
}

function newJob(id, title, meta) {
  const job = { id, title, meta, state: "queued", last: 0, log: [], prompts: [], progress: null, seconds: null, done: null };
  job.card = h("article", { class: "card", id: "card-" + id });
  job.stateEl = h("span", { class: "state queued", text: STATE_WORDS.queued });
  job.titleEl = h("span", { class: "card-title", text: title || "Working" });
  job.body = h("div", { class: "card-body" });
  job.working = h("div", { class: "working" }, h("span", { class: "spin" }), h("span", { text: "Working" }));
  job.body.append(job.working);
  job.foot = h("div", { class: "card-foot" });
  job.foldEl = h("span", { class: "fold", text: "Hide" });
  job.card.append(h("button", { class: "card-head", type: "button", "aria-expanded": "true", onclick: () => { fold(job, !job.card.classList.contains("folded")); select(job); } },
    job.titleEl, job.stateEl, job.foldEl), job.body, job.foot);
  for (const other of S.jobs.values()) fold(other, true);          // the newest answer is the open one
  S.jobs.set(id, job);
  const feed = $("feed");
  if (!feed.firstChild) feed.append(h("div", { class: "feed-title" }, h("h2", { text: "Answers" }), h("span", { class: "muted", text: "Newest first; older ones fold away" })));
  feed.insertBefore(job.card, feed.children[1] || null);
  select(job);
  if (S.view !== "wizard") job.card.scrollIntoView({ block: "nearest" });
  return job;
}

function fold(job, on) {
  job.card.classList.toggle("folded", on);
  job.card.firstChild.setAttribute("aria-expanded", on ? "false" : "true");
  job.foldEl.textContent = on ? "Show" : "Hide";
}

async function watch(job) {
  // the stream first (server-sent events read with fetch, so the key travels in a header); polling if that fails
  try {
    const r = await api("jobs/" + job.id + "/stream?after=" + job.last, { raw: true });
    if (!r.ok || !r.body) throw new Error("no stream");
    const reader = r.body.getReader(), dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let cut;
      while ((cut = buf.indexOf("\n\n")) >= 0) {
        const chunk = buf.slice(0, cut);
        buf = buf.slice(cut + 2);
        const data = chunk.split("\n").filter((l) => l.startsWith("data: ")).map((l) => l.slice(6)).join("\n");
        if (!data) continue;
        if (/^event: end$/m.test(chunk)) return;
        apply(job, JSON.parse(data));
      }
    }
  } catch (e) { /* fall through to polling */ }
  while (!FINAL.includes(job.state) && !S.closed) {
    try {
      const d = await api("jobs/" + job.id + "?after=" + job.last + "&wait=20");
      for (const ev of d.events) apply(job, ev);
      if (FINAL.includes(d.job.state) && d.job.events <= job.last) break;
    } catch (e) { await new Promise((ok) => setTimeout(ok, 1500)); }
  }
}

function apply(job, ev) {
  if (ev.n <= job.last) return;
  job.last = ev.n;
  const add = (el) => job.body.insertBefore(el, job.working.parentNode === job.body ? job.working : null);
  switch (ev.type) {
    case "state":
      job.state = ev.state;
      job.stateEl.className = "state " + ev.state;
      job.stateEl.textContent = STATE_WORDS[ev.state] || ev.state;
      if (ev.note) job.working.lastChild.textContent = ev.note.charAt(0).toUpperCase() + ev.note.slice(1);
      if (FINAL.includes(ev.state)) finish(job);
      break;
    case "text":
      if (ev.text) job.log.push(ev.text);
      if (ev.role === "log" || !ev.text.trim()) break;
      add(paragraph(ev.text, "note"));
      break;
    case "table":
      job.log.push("[table: " + ev.rows.length + " rows]");
      add(table(ev));
      break;
    case "reading":
      job.read = true;
      add(readAs(job, ev.text));
      break;
    case "answer":
      if (ev.reading && !job.read) add(readAs(job, ev.reading));
      for (const b of ev.blocks) {
        if (b.table) add(table(b.table));
        else if (b.p.trim()) add(paragraph(b.p));
      }
      job.read = false;
      break;
    case "seconds":
      job.seconds = ev.seconds;
      break;
    case "progress":
      job.progress = ev;
      if (ev.label) job.working.lastChild.textContent = ev.total ? ev.label + " (" + ev.done + " of " + ev.total + ")" : ev.label;
      break;
    case "prompt":
      job.prompts.push({ ev, answered: false });
      job.log.push("? " + ev.text);
      select(job);
      $("dock").scrollIntoView({ block: "nearest", behavior: "smooth" });      // on a narrow window the panel is below
      break;
    case "reply": {
      const p = job.prompts.find((x) => x.ev.id === ev.id);
      if (p) p.answered = true;
      job.log.push("> " + (ev.text || ""));
      break;
    }
    case "file":
      add(chartsFrame(ev));
      break;
    case "error":
      add(h("div", { class: "err" }, h("div", { text: "That did not work: " + ev.text }),
        ev.detail ? h("details", {}, h("summary", { text: "Technical Details" }), h("pre", { text: ev.detail })) : null));
      break;
  }
  if (S.selected === job) renderDock();
  else renderDockList();
  if (S.view === "wizard" && S.wizardJob === job.id && ev.type === "progress") renderView(true);
}

function finish(job) {
  if (job.working.parentNode) job.working.remove();
  clear(job.foot);
  if (job.seconds) job.foot.append(h("span", { text: job.seconds + " s" }));
  if (job.state === "cancelled") job.foot.append(h("span", { text: "Cancelled; nothing more was run." }));
  if (job.meta && (job.meta.intent || job.meta.q)) {
    job.foot.append(h("button", { class: "link", type: "button", text: "Ask Again With Changes", onclick: () => editJob(job) }));
  }
  if (!job.body.firstChild && job.state === "done") job.body.append(h("p", { class: "note-line", text: "Done." }));
  if (S.wizardJob === job.id) S.wizardJob = null;
  if (!job.replayed) refresh();
}

function editJob(job) {
  const m = job.meta || {};
  if (m.intent) openForm({ intent: m.intent, preset: {}, values: m.args || {}, title: job.title || m.intent });
}

function readAs(job, text) {
  const el = h("div", { class: "read-as" }, h("span", { text }));
  if (job.meta && job.meta.intent) el.append(h("button", { class: "link", type: "button", text: "Edit", onclick: () => editJob(job) }));
  return el;
}

function paragraph(text, kind) {
  text = text.replace(/^\n+|\n+$/g, "");
  if (!text.includes("\n")) text = text.trim();
  const cols = text.split("\n").some((l) => /\S {2,}\S/.test(l.trim()));
  return h("p", { class: "para" + (cols ? " cols" : "") + (kind === "note" && text.trim().startsWith("(") ? " note-line" : ""), text });
}

const NUMERIC = /^[-+~<>]?\s?\d[\d.,]*\s?(%|f|s|ms|frames?|units?|games?)?$/;
function table(t) {
  const rows = t.rows || [];
  const width = Math.max(t.head ? t.head.length : 0, ...rows.map((r) => r.length));
  const num = [];
  for (let c = 0; c < width; c++) {
    const cells = rows.map((r) => (r[c] || "").trim()).filter((x) => x && x !== "-");
    num.push(cells.length > 0 && cells.every((x) => NUMERIC.test(x)));
  }
  const el = h("table", {});
  if (t.head) el.append(h("thead", {}, h("tr", {}, t.head.map((x, c) => h("th", { class: num[c] ? "num" : null, scope: "col", text: titleCase(x) })))));
  el.append(h("tbody", {}, rows.map((r) => h("tr", {}, Array.from({ length: width }, (_, c) => h("td", { class: num[c] ? "num" : null, text: r[c] || "" }))))));
  const copy = h("button", { type: "button", text: "Copy Table", onclick: async () => {
    const tsv = (t.head ? [t.head] : []).concat(rows).map((r) => r.join("\t")).join("\n");
    try { await navigator.clipboard.writeText(tsv); copy.textContent = "Copied"; } catch (e) { copy.textContent = "Copy Did Not Work"; }
    setTimeout(() => { copy.textContent = "Copy Table"; }, 1600);
  } });
  const frag = document.createDocumentFragment();
  frag.append(h("div", { class: "table-wrap", tabindex: "0", role: "region", "aria-label": "Table" }, el), h("div", { class: "table-tools" }, copy));
  return frag;
}

const SMALL = ["a", "an", "and", "at", "by", "for", "from", "in", "of", "on", "or", "the", "to", "vs", "with"];
function titleCase(s) {
  return String(s).split(" ").map((w, n) => (n && SMALL.includes(w.toLowerCase())) || !/^[a-z]/.test(w) ? w : w.charAt(0).toUpperCase() + w.slice(1)).join(" ");
}

function chartsFrame(ev) {
  const frag = document.createDocumentFragment();
  const frame = h("iframe", { class: "charts", title: "Charts", sandbox: "" });
  const link = h("a", { class: "link", target: "_blank", rel: "noopener", text: "Open The Charts In A New Tab" });
  frag.append(h("p", { class: "para", text: ev.text || "" }), frame, h("p", {}, link));
  api("files/" + encodeURIComponent(ev.name), { raw: true }).then((r) => (r.ok ? r.blob() : Promise.reject(new Error("not made")))).then((b) => {
    const u = URL.createObjectURL(new Blob([b], { type: "text/html" }));
    frame.src = u;
    link.href = u;
  }).catch(() => { frame.remove(); link.remove(); });
  return frag;
}

async function cancel(job) {
  try { await api("jobs/" + job.id + "/cancel", { method: "POST", body: {} }); } catch (e) { toast(e.message); }
}

async function reply(job, p, value, shown) {
  if (p.answered) return;
  p.answered = true;
  try { await api("jobs/" + job.id + "/reply", { body: { id: p.ev.id, value, shown } }); }
  catch (e) { p.answered = false; toast(e.message); }
  renderDock();
}

// ---- the dock ---------------------------------------------------------------------------------------------------------
function select(job) {
  if (S.selected && S.selected.card) S.selected.card.classList.remove("selected");
  S.selected = job;
  job.card.classList.add("selected");
  renderDock();
}

function renderDock() {
  const job = S.selected, box = $("dock-job");
  const logOpen = box.querySelector("details.log") ? box.querySelector("details.log").open : false;
  const focusId = document.activeElement && box.contains(document.activeElement) ? document.activeElement.id : null;
  // a draft is kept only for the same prompt: the next prompt can arrive before the last reply's POST returns
  const draft = box.querySelector(".prompt input[type=text]");
  clear(box);
  if (!job) return;
  const live = !FINAL.includes(job.state);
  box.append(h("div", { class: "jt", text: job.title || "Working" }));
  box.append(h("div", { class: "row" },
    h("span", { class: "state " + job.state, text: STATE_WORDS[job.state] || job.state }), h("span", { class: "grow" }),
    live ? h("button", { class: "ghost", type: "button", text: "Cancel", onclick: () => cancel(job) }) : null));
  if (live) {
    const pr = job.progress, known = pr && pr.total;
    const bar = h("div", { class: "bar" + (known ? "" : " busy"), role: "progressbar", "aria-label": "Progress" }, h("i", {}));
    if (known) { bar.firstChild.style.width = Math.round(100 * pr.done / pr.total) + "%"; bar.setAttribute("aria-valuenow", String(Math.round(100 * pr.done / pr.total))); }
    box.append(bar, h("div", { class: "bar-label", text: pr && pr.label ? (known ? pr.done + " of " + pr.total + ": " : "") + pr.label : (job.state === "queued" ? "Waiting for its turn" : "") }));
  }
  const open = job.prompts.find((p) => !p.answered);
  const typed = draft && open && draft.dataset.pid === open.ev.id ? draft.value : null;
  if (open && live) box.append(promptBox(job, open, typed));
  if (job.log.length) {
    const log = h("details", { class: "log" }, h("summary", { text: "Log (" + job.log.length + (job.log.length === 1 ? " line)" : " lines)") }), h("pre", { text: job.log.join("\n") }));
    log.open = logOpen;
    box.append(log);
    if (log.open) { const pre = log.querySelector("pre"); pre.scrollTop = pre.scrollHeight; }
  }
  if (focusId && $(focusId)) $(focusId).focus();
  else if (open && live) { const f = box.querySelector(".prompt input[type=text], .prompt button.primary, .prompt .opts button"); if (f) f.focus(); }
  renderDockList();
}

function renderDockList() {
  const list = clear($("dock-list"));
  const jobs = [...S.jobs.values()].reverse().slice(0, 12);
  $("dock-list-title").hidden = jobs.length < 2;
  if (jobs.length < 2) return;
  for (const j of jobs) {
    list.append(h("li", {}, h("button", { type: "button", onclick: () => { select(j); j.card.scrollIntoView({ block: "nearest", behavior: "smooth" }); } },
      h("span", { class: "n", text: j.title || "Working" }), h("span", { class: "state " + j.state, text: STATE_WORDS[j.state] || j.state }))));
    list.lastChild.firstChild.addEventListener("click", () => fold(j, false));
  }
}

function promptBox(job, p, typed) {
  const ev = p.ev;
  const box = h("div", { class: "prompt" }, h("div", { class: "q", text: ev.kind === "choose" ? titleCase(ev.text) : ev.text }));
  if (ev.kind === "yes") {
    const yes = h("button", { class: ev.default ? "primary" : "ghost", type: "button", id: "p-yes", text: "Yes", onclick: () => reply(job, p, true, "Yes") });
    const no = h("button", { class: ev.default ? "ghost" : "primary", type: "button", id: "p-no", text: "No", onclick: () => reply(job, p, false, "No") });
    box.append(h("div", { class: "btns" }, yes, no));
  } else if (ev.kind === "choose") {
    box.append(h("div", { class: "opts" },
      ev.options.map((label, n) => h("button", { type: "button", id: "p-opt-" + n, text: label, onclick: () => reply(job, p, n, label) })),
      h("button", { type: "button", id: "p-back", text: ev.back || "Back", onclick: () => reply(job, p, null, ev.back || "Back") })));
  } else {
    const input = h("input", { type: "text", id: "p-text", "data-pid": ev.id, autocomplete: "off", spellcheck: "false", value: typed !== null && typed !== undefined ? typed : (ev.default || "") });
    const send = () => reply(job, p, input.value, input.value || "(nothing)");
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); send(); } });
    box.append(input);
    const btns = h("div", { class: "btns" }, h("button", { class: "primary", type: "button", id: "p-ok", text: "OK", onclick: send }));
    if (ev.kind === "path") {
      const kinds = ev.pick === "replays" ? [["folder", "Choose A Folder"], ["zip", "Choose A Zip"]] : [[ev.pick, "Browse"]];
      for (const [kind, words] of kinds) {
        btns.append(h("button", { class: "ghost", type: "button", id: "p-browse-" + kind, text: words, onclick: async () => {
          const path = await browse(kind);
          if (path) input.value = path;
        } }));
      }
    }
    btns.append(h("button", { class: "ghost", type: "button", id: "p-skip", text: "Skip", onclick: () => reply(job, p, "", "(skipped)") }));
    box.append(btns);
  }
  return box;
}

async function browse(kind) {
  try {
    const d = await api("pick", { body: { kind } });
    if (d.error) toast(d.error);
    return d.path || "";
  } catch (e) { toast(e.message); return ""; }
}

// ---- the setup wizard -------------------------------------------------------------------------------------------------
function wizard() {
  const st = S.state;
  const names = ["Your Character", "Disc Image", "Set Up", "Optional Extras"];
  const okStep = [!!st.main, st.ready.gt || st.iso.found, st.ready.gt && !!st.engine, false];
  const steps = h("ol", { class: "steps" }, names.map((n, i) => h("li", {}, h("button", { type: "button", class: okStep[i] ? "ok" : null,
    "aria-current": S.wizardStep === i + 1 ? "step" : null, text: n, onclick: () => { S.wizardStep = i + 1; renderView(); } }))));
  const panel = h("div", { class: "panel" });
  const nav = h("div", { class: "nav" });
  const next = (label, enabled) => h("button", { class: "primary", type: "button", text: label || "Next", disabled: enabled === false,
    onclick: () => { S.wizardStep = Math.min(4, S.wizardStep + 1); renderView(); } });
  const back = () => h("button", { class: "ghost", type: "button", text: "Back", onclick: () => { S.wizardStep = Math.max(1, S.wizardStep - 1); renderView(); } });

  if (S.wizardStep === 1) {
    panel.append(h("h3", { text: "Which Character Do You Play?" }),
      h("p", { class: "muted", text: "\"I\", \"my\" and a move with no owner will mean this character. You can change it later in Setup." }),
      charGrid(st.main && st.main.code, async (code) => { await setMain(code); S.wizardStep = 2; renderView(); }));
    nav.append(next("Next", !!st.main));
  } else if (S.wizardStep === 2) {
    if (!S.wizardIso && st.iso.found) S.wizardIso = st.iso.path;
    const input = h("input", { type: "text", id: "iso-path", spellcheck: "false", autocomplete: "off", value: S.wizardIso,
      placeholder: "C:/Games/Melee.iso", "aria-label": "Path to your disc image", oninput: () => { S.wizardIso = input.value.trim(); go2.disabled = !S.wizardIso; } });
    const go2 = next("Use This File", !!S.wizardIso);
    panel.append(h("h3", { text: "Your Melee Disc Image" }),
      h("p", { text: "The app needs your own copy of the game: an NTSC 1.02 disc image (.iso, .gcm or .ciso). The file is only read, never changed, and nothing from it leaves this PC." }),
      st.iso.found ? h("p", { class: "muted", text: "Found one already: " + st.iso.path }) : null,
      h("div", { class: "path-row" }, input, h("button", { class: "ghost", type: "button", text: "Browse", onclick: async () => {
        const p = await browse("iso");
        if (p) { S.wizardIso = p; input.value = p; go2.disabled = false; }
      } })),
      h("p", { class: "muted", text: "Type or paste the path, or choose the file with Browse." }));
    nav.append(back(), go2);
  } else if (S.wizardStep === 3) {
    panel.append(h("h3", { text: "Set Up" }));
    const running = S.wizardJob && S.jobs.get(S.wizardJob);
    if (st.ready.gt && st.engine && !running) {
      panel.append(h("div", { class: "okbox", text: "The game data is ready, and the engine is " + (st.engine === "sim" ? "the fast one (sim)." : "Dolphin.") }));
      nav.append(back(), next("Next"));
    } else if (running) {
      const pr = running.progress;
      panel.append(h("div", { class: "working" }, h("span", { class: "spin" }), h("span", { text: pr && pr.label ? titleCase(pr.label) : "Setting up" })),
        h("p", { class: "muted", text: "This runs on its own. The Activity panel has the full log and a Cancel button; what is finished stays finished if you stop." }));
      nav.append(back());
    } else {
      const fast = st.can_build_sim;
      panel.append(h("p", { text: "One button does the rest: the decompilation's names (5 MB download), game data read from your disc image, and the Dolphin engine (24 MB download)"
        + (fast ? ", then the fast engine, built on this PC (a portable compiler, 78 MB, and the engine's source, 3 MB; about 550 MB on disk). About 10 minutes in all, most of it the build." : ". This takes a few minutes.") }));
      const gap = st.hints.gt || st.hints.dolphin;
      // the gap in the doctor's own words; what follows " -> " there is the command line fix, which Retry is here
      if (gap && S.wizardTried) panel.append(h("div", { class: "gap" }, h("b", { text: "Not complete yet. " }), gap.split(" -> ")[0]));
      const start = h("button", { class: "primary", type: "button", text: S.wizardTried ? "Retry" : "Set Up Now", disabled: !S.wizardIso && !st.iso.found,
        onclick: async () => {
          const job = await startJob({ kind: "action", method: "first_setup", kwargs: { iso_path: S.wizardIso || st.iso.path }, title: "Set Up" }, { method: "first_setup" });
          if (job) { S.wizardJob = job.id; S.wizardTried = true; renderView(); }
        } });
      if (S.wizardTried) panel.append(h("p", { class: "muted", text: "Retry is safe: steps that are finished are skipped." }));
      nav.append(back(), start);
    }
  } else {
    panel.append(h("h3", { text: "Optional Extras" }),
      h("p", { class: "muted", text: "Each of these adds answers the app cannot give yet. Skip any of them: they stay here, under Setup." }));
    panel.append(h("div", { class: "extras" }, (st.extras || []).map((x) => h("div", { class: "extra" },
      h("div", { class: "x-head" }, h("h4", { text: x.title }), h("span", { class: "state " + (x.done ? "done" : ""), text: x.done ? "Done" : "Not Yet" })),
      h("p", { text: x.text }),
      x.why ? h("div", { class: "why", text: x.why }) : null,
      h("div", {}, h("button", { class: x.done ? "ghost" : "primary", type: "button", disabled: !x.ready, text: x.done ? "Open Again" : "Start",
        onclick: () => runAction({ method: x.method, kwargs: x.kwargs, title: x.title }) }))))));
    nav.append(back(), h("button", { class: "primary", type: "button", text: "Finish", onclick: () => go("home") }));
  }
  if (S.wizardStep !== 4 && !st.first_run) nav.append(h("button", { class: "link", type: "button", text: "Leave The Wizard", onclick: () => go("home") }));
  return h("section", { class: "wizard" },
    h("h2", { text: st.first_run ? "Welcome. Let's Set This Up." : "Setup Wizard" }),
    h("p", { class: "lede", text: "Four short steps. Everything is made or downloaded into the app's own folder (" + st.folder + "); your disc image is only read." }),
    steps, panel, nav);
}

boot();
