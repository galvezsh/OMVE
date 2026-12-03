// SpyTower (OMVE status page). Data from the "Omve" RPC service through OMV's rpc.php, with the
// OMV session (logged in here or in OMV's web UI). Plain JS, no libraries; texts in lang/*.json.
"use strict";
const $ = (id) => document.getElementById(id);
const LANGS = ["es", "en", "pt", "fr", "de", "it"];
const EVERY_KEY = "spytower.every";     // refresh interval (s; 0 = paused), only for this tab
const DEFAULT_EVERY = 5;

// ---- Texts ----------------------------------------------------------------------------------
// Language: the one chosen in OMV's web UI (it keeps it in localStorage "locale", e.g. "es_ES"),
// else the browser's, else English.
const LANG = (() => {
  for (const v of [localStorage.getItem("locale"), navigator.language]) {
    const code = String(v || "").slice(0, 2).toLowerCase();
    if (LANGS.includes(code)) return code;
  }
  return "en";
})();
let TEXT = {};
async function loadTexts() {
  const get = async (code) => { try { return await (await fetch(`lang/${code}.json`)).json(); } catch (_) { return {}; } };
  TEXT = Object.assign(await get("en"), LANG === "en" ? {} : await get(LANG));
}
// Text of a key with {name} replaced; the key itself when missing.
function t(key, vars) {
  let s = TEXT[key] ?? key;
  for (const [k, v] of Object.entries(vars || {})) s = s.split(`{${k}}`).join(String(v));
  return s;
}
function applyTexts() {
  document.documentElement.lang = LANG;
  document.querySelectorAll("[data-i18n]").forEach((e) => { e.textContent = t(e.dataset.i18n); });
  document.querySelectorAll("[data-i18n-title]").forEach((e) => { e.title = t(e.dataset.i18nTitle); });
}
const num = (v) => (v === null || v === undefined ? "—" : Number(v).toLocaleString(LANG));

// Create an element with optional class and text (textContent: never HTML).
function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined && text !== null) e.textContent = String(text);
  return e;
}

// ---- RPC and session ------------------------------------------------------------------------
// Call an OMV RPC method; throws {auth: true} when there is no session.
async function rpc(service, method, params) {
  const res = await fetch("/rpc.php", {
    method: "POST", credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params ? { service, method, params } : { service, method }),
  });
  let body = null;
  try { body = await res.json(); } catch (_) { /* not JSON */ }
  if (res.status === 401 || (body && body.error && /auth|session/i.test(body.error.message || ""))) {
    throw { auth: true };
  }
  if (!res.ok || !body || body.error) throw new Error((body && body.error && body.error.message) || `HTTP ${res.status}`);
  return body.response;
}

// OMV's web UI keeps "who is logged in" per browser tab (sessionStorage: username, permissions),
// while the server session is shared. Keep the same here: a tab opened with window.open() gets a
// copy of this tab's sessionStorage, so the OMV pages behind the links open already logged in.
function rememberOmvSession(s) {
  if (!s || !s.username) return;
  sessionStorage.setItem("username", s.username);
  sessionStorage.setItem("permissions", JSON.stringify(s.permissions));
}
const isAdmin = (p) => [].concat((p && p.role) || []).includes("admin");

// No session: show only the login form (body.locked hides the rest).
function showLogin(message) {
  document.body.classList.add("locked");
  $("login").hidden = false;
  $("error").hidden = true;
  $("issues").hidden = true;
  $("hidden").hidden = true;
  $("loginerr").hidden = !message;
  $("loginerr").textContent = message || "";
  $("host").textContent = ""; $("meta").textContent = "";
  document.title = "SpyTower";
  $("user").focus();
}
function showApp() {
  document.body.classList.remove("locked");
  $("login").hidden = true;
}

// The same login as OMV's web UI (and its lockout after 3 failures). Admins only.
$("login").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const btn = $("login").querySelector("button");
  btn.disabled = true;
  try {
    const r = await rpc("Session", "login", { username: $("user").value, password: $("pass").value });
    if (!r || r.status !== "authenticated") throw new Error("login");
    if (!isAdmin(r.permissions)) {
      await rpc("Session", "logout").catch(() => {});
      showLogin(t("login_admin_only"));
      return;
    }
    rememberOmvSession(r);
    $("pass").value = "";
    showApp();
    refresh();
  } catch (_) {
    showLogin(t("login_bad"));
  } finally {
    btn.disabled = false;
  }
});
$("logout").addEventListener("click", async () => {
  await rpc("Session", "logout").catch(() => {});
  sessionStorage.removeItem("username");
  sessionStorage.removeItem("permissions");
  showLogin();
});

// ---- Overview ---------------------------------------------------------------------------------
const STATE = {
  running: ["c_running", "ok"], restarting: ["c_restarting", "warn"], paused: ["c_paused", "warn"],
  created: ["c_created", "warn"], exited: ["c_exited", "bad"], dead: ["c_dead", "bad"],
};
const HEALTH = { healthy: ["h_healthy", "ok"], starting: ["h_starting", "warn"], unhealthy: ["h_unhealthy", "bad"] };
const VMSTATE = { running: ["v_running", "ok"], paused: ["v_paused", "warn"], "shut off": ["v_shutoff", "none"], crashed: ["v_crashed", "bad"] };

// A coloured pill: red when the item is a problem, orange when stopped but not important.
function pill(map, key, level) {
  const [k, cls] = map[key] || [null, "none"];
  return el("span", "pill " + (level === "bad" ? "bad" : level === "off" ? "off" : cls), k ? t(k) : (key || "—"));
}

// Star button that marks a container or VM as critical (must always be running).
function star(kind, item) {
  const b = el("button", "star" + (item.critical ? " on" : ""), item.critical ? "★" : "☆");
  b.title = t(item.critical ? "star_on" : "star_off");
  b.onclick = async () => {
    b.disabled = true;
    try { await rpc("Omve", "setCritical", { kind, name: item.name, critical: !item.critical }); } catch (e) { showError(e); }
    refresh();
  };
  return b;
}
function nameCell(kind, item) {
  const c = el("td");
  c.append(star(kind, item), el("span", "name", item.name));
  return c;
}
function showError(e) {
  if (e && e.auth) { showLogin(); return; }
  $("error").hidden = false;
  $("error").textContent = t("error_save", { error: e.message || e });
}
function td(label, child, cls) {
  const c = el("td", cls);
  if (label) c.dataset.label = label;
  if (child instanceof Node) c.appendChild(child); else c.textContent = child;
  return c;
}
const yesno = (v) => el("span", v ? "yes" : "no", v ? "✓" : "—");

// Versions, uptime and the overall state go to the header; updates and a pending reboot are
// already issues (with a link), so they are tiles only on OMV's dashboard; the rest become tiles.
const HEADER_ONLY = ["state", "omv", "kernel", "uptime", "updates", "reboot"];
function renderServer(tiles) {
  $("meta").textContent = ["omv", "kernel"].map((id) => tiles.find((x) => x.id === id))
    .filter(Boolean).map((x) => `${x.label} ${x.value}`).join(" · ");
  const up = tiles.find((x) => x.id === "uptime");
  $("uptime").textContent = up ? `⏻ ${up.value}` : "";
  $("uptime").title = up ? up.label : "";
  $("server").replaceChildren(...tiles.filter((x) => !HEADER_ONLY.includes(x.id)).map((x) => {
    const tile = el(x.url ? "a" : "div", "tile " + x.level);
    if (x.url) tile.href = "/#" + x.url;
    if (x.parts) {   // CPU | GPU, RAM | ZRAM, upload | download: one column per part
      tile.classList.add("parts");
      for (const p of x.parts) {
        const col = el("div", "part " + p.level);
        col.append(el("div", "label", p.label), el("div", "value", p.value));
        tile.append(col);
      }
    } else {
      tile.append(el("div", "label", x.label), el("div", "value", x.value));
    }
    tile.title = x.detail || `${x.label}: ${x.value}`;
    return tile;
  }));
  const state = tiles.find((x) => x.id === "state");
  if (state) { $("state").className = "pill " + state.level; $("state").textContent = state.value; }
}

function renderContainers(list) {
  const running = list.filter((c) => c.state === "running").length;
  $("ccount").textContent = list.length ? t("n_running", { a: running, b: list.length }) : "";
  $("cempty").hidden = list.length > 0;
  $("containers").replaceChildren(...list.map((c) => {
    const tr = el("tr");
    tr.append(
      nameCell("container", c),
      td(t("th_state"), pill(STATE, c.state, c.level)),
      td(t("th_health"), c.health === "none" ? el("span", "no", "—") : pill(HEALTH, c.health)),
      td(t("th_autostart"), yesno(c.autostart)),
      td(t("th_since"), c.since),
      td("CPU", c.cpu, "num"),
      td("RAM", c.mem, "num"),
    );
    tr.title = c.image;
    return tr;
  }));
}

function renderVms(list) {
  const running = list.filter((v) => v.state === "running").length;
  $("vcount").textContent = list.length ? t("n_on", { a: running, b: list.length }) : "";
  $("vempty").hidden = list.length > 0;
  $("vms").replaceChildren(...list.map((v) => {
    const tr = el("tr");
    tr.append(
      nameCell("vm", v),
      td(t("th_state"), pill(VMSTATE, v.state, v.level)),
      td(t("th_autostart"), yesno(v.autostart)),
      td("vCPU", v.vcpus, "num"),
      td("RAM", v.mem, "num"),
    );
    return tr;
  }));
}

const zText = (s) => (TEXT["z_" + s] ? t("z_" + s) : String(s).toLowerCase());
function renderStorage(list) {
  $("storage").replaceChildren(...list.map((s) => {
    const row = el("div", "bar-row");
    const bar = el("div", "bar " + s.level);
    const fill = el("span");
    fill.style.width = Math.min(100, s.pct) + "%";
    bar.append(fill);
    const info = el("div", "bar-info");
    info.append(el("b", null, `${s.pct} %`), ` · ${s.used} / ${s.size} · `,
      s.name === "Root" ? el("span", null, s.health) : el("span", "pill " + (s.health === "ONLINE" ? "ok" : "bad"), zText(s.health)));
    row.append(el("div", "bar-name", s.name), bar, info);
    return row;
  }));
}

// What is wrong, in plain words (only when there is something). Yellow ones can be hidden until
// the problem goes away; red ones stay. Hidden ones can be shown again.
// System disk and its mirror (Block 8): two boxes (model · size, SN, /dev, state), the arrow
// "copy to", then how often, the last good copy, what changed and the check.
const everyText = (e) => String(e).replace(/^(\d+)m$/, "$1 min").replace(/^(\d+)h$/, "$1 h");
function agoText(secs) {
  const d = Math.floor(secs / 86400), h = Math.floor((secs % 86400) / 3600), m = Math.floor((secs % 3600) / 60);
  return d ? `${d} d ${h} h` : h ? `${h} h ${m} min` : `${m} min`;
}
function diskBox(role, d, state, level, missing) {
  const box = el("div", "dk" + (missing ? " miss" : ""));
  const top = el("div", "top");
  top.append(el("span", "role", role));
  if (state) top.append(el("span", "pill " + level, state));
  const ids = el("div", "ids", "SN ");
  ids.append(el("b", null, (d && d.serial) || "?"), ` · ${(d && d.dev) || "—"}`);
  box.append(top, el("div", "model", [d && d.model, d && d.size].filter(Boolean).join(" · ") || "—"), ids);
  return box;
}
function renderSystem(sd, now) {
  $("syscard").hidden = !sd || !sd.main;
  if (!sd || !sd.main) return;
  const m = sd.mirror;
  const stale = m && m.present && sd.lastOk && sd.state !== "syncing" && now - sd.lastOk > 3 * sd.everySecs;
  const failed = m && m.present && (["failed", "not_prepared"].includes(sd.state) || stale);
  let pillKey = "sd_in_mirror", pillLevel = "ok";
  if (!m) [pillKey, pillLevel] = ["sd_no_mirror", sd.warn ? "warn" : "none"];
  else if (sd.state === "booted_from_mirror") [pillKey, pillLevel] = ["sd_booted", "bad"];
  else if (!m.present) [pillKey, pillLevel] = ["sd_mirror_off", "warn"];
  else if (failed) [pillKey, pillLevel] = ["sd_fail", "bad"];
  else if (sd.state === "syncing") [pillKey, pillLevel] = ["sd_syncing", "none"];
  else if (sd.state !== "ok") [pillKey, pillLevel] = ["sd_check_pending", "none"];
  $("sdstate").className = "pill " + pillLevel;
  $("sdstate").textContent = t(pillKey);

  const boxes = [];
  if (sd.state === "booted_from_mirror") {
    boxes.push(diskBox(t("sd_running_mirror"), m, t("sd_connected"), "ok"));
  } else {
    boxes.push(diskBox(t("sd_main"), sd.main, t("sd_connected"), "ok"));
    const arrow = el("div", "arrow");
    arrow.append(el("b", null, "⇉"), t("sd_copy_to"));
    if (!m) boxes.push(el("div", "dk miss none", t("sd_none_text")));
    else if (!m.present) boxes.push(arrow, diskBox(t("sd_mirror_wait"), m, t("sd_not_connected"), "warn", true));
    else if (failed) boxes.push(arrow, diskBox(t("sd_mirror_bad"), m, t("sd_error"), "bad"));
    else boxes.push(arrow, diskBox(t("sd_mirror_ready"), m, t("sd_connected"), "ok"));
  }
  $("sysdisk").className = "sysdisk" + (boxes.length === 1 ? " single" : boxes.length === 2 ? " pair" : "");
  $("sysdisk").replaceChildren(...boxes);

  const facts = [];
  const fact = (label, value, cls) => { const s = el("span", null, label + " "); s.append(el("b", cls, value)); facts.push(s); };
  if (m && sd.state !== "booted_from_mirror") {
    fact(t("sd_f_every"), t("sd_every_val", { e: everyText(sd.every) }));
    const when = sd.lastOk
      ? `${now - sd.lastOk < 86400 ? hhmm(sd.lastOk) : dayHour(sd.lastOk)} (${t("sd_ago", { t: agoText(now - sd.lastOk) })})`
      : t("sd_never");
    fact(t(failed ? "sd_f_last_ok" : "sd_f_last"), when);
    if (sd.changed && !failed) fact(t("sd_f_changed"), sd.changed);
    if (sd.check === "ok" && !failed) fact(t("sd_f_check"), t("sd_check_ok"));
    else if (failed || sd.check === "failed") fact(t("sd_f_check"), t("sd_check_failed"), "t-bad");
    else fact(t("sd_f_check"), t("sd_check_pending"));
  }
  $("sdfacts").replaceChildren(...facts);
  $("sdfacts").hidden = facts.length === 0;
}

function renderIssues(list, hidden) {
  const box = $("issues");
  box.hidden = list.length === 0;
  box.replaceChildren(...list.map((i) => {
    const row = el("div", "issue " + i.level);
    row.append(el("span", "dot"), el("span", "text", i.text));
    if (i.url) {   // e.g. updates: straight to the OMV page that does it
      const a = el("a", "goto", i.linkText || t("open_omv"));
      a.href = "/#" + i.url; a.target = "omv";
      row.append(a);
    }
    if (i.level !== "bad") {
      const close = el("button", "close", "✕");
      close.title = t("hide_issue");
      close.onclick = async () => {
        row.remove();
        try { await rpc("Omve", "dismissIssue", { id: i.id }); } catch (e) { showError(e); }
        refresh();
      };
      row.append(close);
    }
    return row;
  }));
  const h = $("hidden");
  h.hidden = !hidden;
  if (hidden) {
    const show = el("button", null, t("show"));
    show.onclick = async () => { try { await rpc("Omve", "restoreIssues"); } catch (e) { showError(e); } refresh(); };
    h.replaceChildren(hidden === 1 ? t("hidden_one") : t("hidden_many", { n: hidden }), show);
  }
}

// "Abrir en OMV" links: open (or reuse) one OMV tab named "omv", keeping the session (see above).
document.addEventListener("click", (ev) => {
  const a = ev.target.closest("a.goto");
  if (!a || ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.button !== 0) return;
  ev.preventDefault();
  const w = window.open(a.href, "omv");
  if (w) w.focus(); else location.href = a.href;
});

// ---- Disks view -------------------------------------------------------------------------------
const ZPILL = { ONLINE: "ok", DEGRADED: "bad", FAULTED: "bad", OFFLINE: "bad", UNAVAIL: "bad", REMOVED: "bad", SUSPENDED: "bad" };
// "mirror-0" -> "espejo 1 · mirror-0" (raidz groups keep their name).
const groupName = (n) => (/^mirror-(\d+)$/.test(n) ? `${t("mirror", { n: Number(n.split("-")[1]) + 1 })} · ${n}` : n);

// Temperature with its colour (same thresholds as the RPC: HDD 50/55 °C, SSD/NVMe 65/75 °C).
function tempCell(d) {
  if (!d || d.temp === null || d.temp === undefined) return td(t("th_temp"), "—", "num");
  const [w, b] = d.type === "HDD" ? [50, 55] : [65, 75];
  return td(t("th_temp"), el("span", d.temp >= b ? "t-bad" : d.temp >= w ? "t-warn" : null, `${d.temp} °C`), "num");
}
// Reallocated / pending / uncorrectable sectors ("0 / 0 / 0"); NVMe shows its wear instead.
function sectorsCell(d) {
  if (!d || !d.smart) return td(t("th_sectors"), "—", "num");
  if (d.type === "NVMe") return td(t("th_sectors"), d.wear === null ? "—" : t("wear", { p: d.wear }), "num");
  const c = el("span", (d.pending > 0 || d.uncorrectable > 0) ? "t-bad" : d.realloc > 0 ? "t-warn" : null,
    [d.realloc, d.pending, d.uncorrectable].map(num).join(" / "));
  c.title = t("sectors_title");
  return td(t("th_sectors"), c, "num");
}
function smartCell(d) {
  if (!d) return td("SMART", el("span", "no", "—"));
  if (d.smart === false) return td("SMART", el("span", "no", t("no_smart")));
  if (d.smart === null) return td("SMART", el("span", "zzz", t("asleep_unread")));
  const c = el("span");
  c.append(el("span", "pill " + d.level, d.level === "none" ? "—" : t("s_" + d.level)));
  if (d.asleep) c.append(" ", el("span", "zzz", t("asleep")));
  return td("SMART", c);
}
function notesCell(d) {
  const c = el("td", "notes");
  c.dataset.label = t("th_notes");
  for (const n of (d && d.notes) || []) c.append(el("span", n.level, n.text));
  if (d && d.checked) c.append(el("span", "none", t("read_ago", { t: d.checked })));
  return c;
}
function diskNameCell(name, d, indent) {
  const c = el("td", "dname" + (indent ? " indent" : ""));
  c.append(el("span", "name", name));
  if (d) c.append(el("span", "model", [d.model, d.size, d.dev].filter((x) => x && x !== "—").join(" · ")));
  return c;
}
function thead(cols) {
  const h = el("thead"), tr = el("tr");
  for (const [text, cls] of cols) tr.append(el("th", cls, text));
  h.append(tr);
  return h;
}

// One card per pool: state, space, last scrub, ZFS message if any, and its disks by group.
const openZfs = new Set();   // pools whose original ZFS message the user opened
function renderPools(pools) {
  if (!pools.length) { $("pools").replaceChildren(el("p", "empty", t("no_pools"))); return; }
  $("pools").replaceChildren(...pools.map((p) => {
    const card = el("section", "card");
    const h = el("h2", null, p.name + " ");
    h.append(el("span", "pill " + (ZPILL[p.state] || "none"), p.stateText),
      el("span", "count" + (p.scanLevel === "warn" ? " t-warn" : ""), p.scan));
    card.append(h);
    if (p.dataErrors > 0) {
      const head = el("div", "pool-head");
      head.append(el("span", "t-bad", t("data_errors", { n: p.dataErrors })));
      card.append(head);
    }
    if (p.status) {
      const msg = el("div", "zfs-msg", t(p.level === "bad" ? "pool_incomplete" : "zfs_says"));
      const det = el("details");
      det.open = openZfs.has(p.name);   // keep it open across refreshes
      det.ontoggle = () => { if (det.open) openZfs.add(p.name); else openZfs.delete(p.name); };
      det.append(el("summary", null, t("zfs_original")), el("div", null, p.status), el("div", null, p.action));
      msg.append(det);
      card.append(msg);
    }
    const table = el("table", "table disks");
    table.append(thead([[t("th_disk")], ["ZFS"], [t("th_errors"), "num"], ["SMART"], [t("th_temp"), "num"],
      [t("th_sectors"), "num"], [t("th_hours"), "num"], [t("th_notes")]]));
    const body = el("tbody");
    for (const r of p.rows) {
      const tr = el("tr", r.kind === "group" ? "group" : null);
      if (r.kind === "group") {
        const c = el("td", null, groupName(r.name) + (r.state !== "ONLINE" ? ` · ${r.stateText}` : ""));
        c.colSpan = 8;
        tr.append(c);
      } else {
        const d = r.disk;
        const errs = el("span", (r.read + r.write + r.cksum) > 0 ? "t-warn" : null, `${r.read} / ${r.write} / ${r.cksum}`);
        errs.title = t("errors_title");
        tr.append(diskNameCell(r.name, d, r.depth > 0), td("ZFS", el("span", "pill " + r.level, r.stateText)),
          td(t("th_errors"), errs, "num"), smartCell(d), tempCell(d), sectorsCell(d),
          td(t("th_hours"), num(d && d.hours), "num"), notesCell(d));
      }
      body.append(tr);
    }
    table.append(body);
    card.append(table);
    return card;
  }));
}

// Disks outside the pools (system USB, unused disks).
function renderOthers(list) {
  $("oempty").hidden = list.length > 0;
  $("others").replaceChildren(...list.map((d) => {
    const tr = el("tr");
    tr.append(diskNameCell(d.name, d, false), td(t("th_type"), d.type), smartCell(d), tempCell(d), sectorsCell(d),
      td(t("th_hours"), num(d.hours), "num"), notesCell(d));
    return tr;
  }));
}

// ---- History charts (inline SVG) ----------------------------------------------------------------
const SVGNS = "http://www.w3.org/2000/svg";
function svg(tag, attrs) {
  const e = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs || {})) e.setAttribute(k, v);
  return e;
}
const hhmm = (s) => new Date(s * 1000).toLocaleTimeString(LANG, { hour: "2-digit", minute: "2-digit" });
const dayHour = (s) => new Date(s * 1000).toLocaleString(LANG, { weekday: "short", hour: "2-digit", minute: "2-digit" });
// Bytes per second in short words: "850 B/s", "1,2 MB/s".
function rate(v) {
  const u = ["B/s", "KB/s", "MB/s", "GB/s"];
  let i = 0;
  while (v >= 1000 && i < u.length - 1) { v /= 1000; i++; }
  return `${v.toLocaleString(LANG, { maximumFractionDigits: i ? 1 : 0 })} ${u[i]}`;
}
// A rounded top for the axis: 1, 2, 5 x 10^n.
function niceTop(v) {
  if (!(v > 0)) return 1;
  const p = 10 ** Math.floor(Math.log10(v));
  return [1, 2, 5, 10].map((m) => m * p).find((x) => x >= v);
}

// Chart of series over time. series: [{ i: column in points, cls, sign: 1 up / -1 down }]. With a
// down series the zero line sits in the middle (network: upload up, download down).
// points: [[time, v1, v2...]] (null = no data, the line breaks). Hover shows every value.
function drawChart(box, points, { series, top, label, fmt }) {
  const known = points.filter((p) => series.some((s) => p[s.i] !== null));
  if (known.length < 2) { box.replaceChildren(el("div", "nodata", t("nodata"))); return; }
  const mirror = series.some((s) => s.sign < 0);
  const W = Math.max(300, Math.round(box.clientWidth || 600)), H = 150, L = 46, B = 18, T = 6;
  const t0 = points[0][0], t1 = points[points.length - 1][0];
  const x = (tm) => L + (tm - t0) / Math.max(1, t1 - t0) * (W - L);
  const mid = mirror ? T + (H - B - T) / 2 : H - B;
  const span = mirror ? (H - B - T) / 2 : H - B - T;
  const y = (v, sign) => mid - sign * Math.min(1, v / top) * span;
  const s = svg("svg", { viewBox: `0 0 ${W} ${H}` });
  const marks = mirror ? [[top, 1], [0, 1], [top, -1]] : [[top, 1], [top / 2, 1], [0, 1]];
  for (const [v, sign] of marks) {
    s.append(svg("line", { class: "grid" + (v === 0 ? " zero" : ""), x1: L, x2: W, y1: y(v, sign), y2: y(v, sign) }));
    const lab = svg("text", { class: "axis", x: L - 4, y: y(v, sign) + 4, "text-anchor": "end" });
    lab.textContent = v === 0 ? "0" : (mirror ? (sign > 0 ? "▲ " : "▼ ") : "") + label(v);
    s.append(lab);
  }
  const fmtT = range === "7d" ? dayHour : hhmm;
  [[t0, "start"], [(t0 + t1) / 2, "middle"], [t1, "end"]].forEach(([tm, a]) => {
    const lab = svg("text", { class: "axis", x: x(tm), y: H - 3, "text-anchor": a });
    lab.textContent = tm === t1 ? t("now") : fmtT(tm);
    s.append(lab);
  });
  for (const se of series) {
    let seg = [];
    const flush = () => {
      if (seg.length > 1) {
        const d = seg.map((p, i) => `${i ? "L" : "M"}${x(p[0]).toFixed(1)},${y(p[se.i], se.sign).toFixed(1)}`).join("");
        s.append(svg("path", { class: "area " + se.cls, d: `${d}L${x(seg[seg.length - 1][0]).toFixed(1)},${mid}L${x(seg[0][0]).toFixed(1)},${mid}Z` }));
        s.append(svg("path", { class: "line " + se.cls, d }));
      }
      seg = [];
    };
    for (const p of points) { if (p[se.i] === null) flush(); else seg.push(p); }
    flush();
  }
  const cursor = svg("line", { class: "cursor", y1: T, y2: H - B, visibility: "hidden" });
  s.append(cursor);
  const tip = el("div", "tip");
  tip.hidden = true;
  s.addEventListener("mousemove", (ev) => {
    const r = s.getBoundingClientRect();
    const tm = t0 + ((ev.clientX - r.left) / r.width * W - L) / (W - L) * (t1 - t0);
    let best = known[0];
    for (const p of known) if (Math.abs(p[0] - tm) < Math.abs(best[0] - tm)) best = p;
    cursor.setAttribute("x1", x(best[0])); cursor.setAttribute("x2", x(best[0]));
    cursor.setAttribute("visibility", "visible");
    tip.hidden = false;
    tip.textContent = `${fmt(best)} · ${fmtT(best[0])}`;
    tip.style.left = (x(best[0]) / W * 100) + "%";
  });
  s.addEventListener("mouseleave", () => { cursor.setAttribute("visibility", "hidden"); tip.hidden = true; });
  box.replaceChildren(s, tip);
}

let range = "1h", historyAt = 0;
async function loadHistory(force) {
  if (!force && Date.now() - historyAt < 60000) return;   // charts: once a minute is enough
  historyAt = Date.now();
  const h = await rpc("Omve", "getHistory", { range });
  const cpu = h.cpu || [], net = h.net || [];
  drawChart($("cpuchart"), cpu, { series: [{ i: 1, cls: "cpu", sign: 1 }], top: 100,
    label: (v) => `${Math.round(v)}%`, fmt: (p) => `${Math.round(p[1])} %` });
  const peak = Math.max(0, ...net.flatMap((p) => [p[1] ?? 0, p[2] ?? 0]));
  drawChart($("netchart"), net, { series: [{ i: 1, cls: "up", sign: 1 }, { i: 2, cls: "down", sign: -1 }],
    top: niceTop(peak), label: rate, fmt: (p) => `▲ ${rate(p[1] ?? 0)} · ▼ ${rate(p[2] ?? 0)}` });
}
document.addEventListener("click", (ev) => {
  const a = ev.target.closest("a[data-range]");
  if (!a) return;
  ev.preventDefault();
  range = a.dataset.range;
  document.querySelectorAll("a[data-range]").forEach((b) => b.classList.toggle("on", b === a));
  loadHistory(true).catch(() => {});
});

// ---- View switch (Overview / Disks), remembered in the address (#discos) ------------------------
let view = location.hash === "#discos" ? "disks" : "overview";
function showView(v) {
  view = v;
  $("view-overview").hidden = v !== "overview";
  $("view-disks").hidden = v !== "disks";
  document.querySelectorAll(".views a[data-view]").forEach((a) => a.classList.toggle("on", a.dataset.view === v));
  history.replaceState(null, "", v === "disks" ? "#discos" : location.pathname);
  if (v === "overview") historyAt = 0;
  refresh();
}
document.addEventListener("click", (ev) => {
  const a = ev.target.closest("a[data-view]");
  if (!a) return;
  ev.preventDefault();
  showView(a.dataset.view);
});

// ---- Refresh ----------------------------------------------------------------------------------
// One refresh at a time: a call made while another runs is done right after it.
let busy = false, again = false;
async function refresh() {
  if (busy) { again = true; return; }
  busy = true;
  try { await load(); } finally {
    busy = false;
    if (again) { again = false; refresh(); }
  }
}

async function load() {
  try {
    const o = await rpc("Omve", "getOverview", { lang: LANG });
    showApp();
    $("error").hidden = true;
    rememberOmvSession(o.session);
    $("host").textContent = o.hostname;
    document.title = `SpyTower · ${o.hostname}`;
    renderIssues(o.issues || [], o.hidden || 0);
    renderServer(o.server);
    renderContainers(o.containers);
    renderVms(o.vms);
    renderStorage(o.storage);
    renderSystem(o.system, o.time);
    if (view === "overview") loadHistory(false).catch(() => {});
    if (view === "disks") {
      const d = await rpc("Omve", "getDisks", { lang: LANG });
      renderPools(d.pools || []);
      renderOthers(d.others || []);
      $("smartfoot").textContent = d.smartAge ? t("smart_foot", { t: d.smartAge }) : t("smart_none");
    }
    const time = new Date().toLocaleTimeString(LANG);
    $("updated").textContent = (every() ? "⟳ " : "⏸ ") + time;
    $("updated").title = every() ? t("updated", { time }) : t("paused", { time });
  } catch (e) {
    if (e && e.auth) showLogin();
    else { $("error").hidden = false; $("error").textContent = t("error_read", { error: e.message || e }); }
  }
}

// Refreshes start every N seconds counted from the START of the previous one (the time the
// answer takes is not added); a slow answer is followed at once, never two at a time.
const every = () => Number(sessionStorage.getItem(EVERY_KEY) ?? DEFAULT_EVERY);
let timer = null;
function schedule(wait) {
  clearTimeout(timer);
  if (every() <= 0) return;
  timer = setTimeout(async () => {
    const t0 = Date.now();
    if (!document.body.classList.contains("locked")) await refresh();
    schedule(Math.max(0, every() * 1000 - (Date.now() - t0)));
  }, wait ?? every() * 1000);
}
$("every").addEventListener("change", (ev) => {
  sessionStorage.setItem(EVERY_KEY, ev.target.value);
  refresh();
  schedule();
});

(async () => {
  await loadTexts();
  applyTexts();
  $("every").value = String(every());
  showView(view);
  schedule();
})();
