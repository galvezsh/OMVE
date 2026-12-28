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
// The eye next to the password: show what was typed, or hide it again.
function showPassword(on) {
  $("pass").type = on ? "text" : "password";
  $("pwshow").setAttribute("aria-pressed", String(on));
  $("pwshow").title = t(on ? "hide_password" : "show_password");
}
$("pwshow").addEventListener("click", () => { showPassword($("pass").type === "password"); $("pass").focus(); });

$("login").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const btn = $("login").querySelector("button[type=submit]");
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
    showPassword(false);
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
const HEADER_ONLY = ["state", "omv", "omve", "kernel", "uptime", "updates", "reboot"];
function renderServer(tiles) {
  $("meta").textContent = ["omv", "omve", "kernel"].map((id) => tiles.find((x) => x.id === id))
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
  const i = sd.image || { state: "none" };
  const LEVEL = { ok: "ok", running: "none", failed: "bad", stale: "bad", pending: "none", none: "warn" };
  $("sdstate").className = "pill " + (LEVEL[i.state] || "none");
  $("sdstate").textContent = t("sd_img_" + (LEVEL[i.state] ? i.state : "none"));
  $("sysdisk").className = "sysdisk single";
  $("sysdisk").replaceChildren(diskBox(t("sd_main"), sd.main, t("sd_connected"), "ok"));

  const facts = [];
  const fact = (label, value, cls) => { const s = el("span", null, label + " "); s.append(el("b", cls, value)); facts.push(s); };
  const day = (ts) => new Date(ts * 1000).toLocaleString(LANG, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  const when = (ts) => `${day(ts)} (${t(ts > now ? "sd_in" : "sd_ago", { t: agoText(Math.abs(now - ts)) })})`;
  if (i.state !== "none") {
    fact(t("sd_f_image"), t("sd_image_val", { share: i.share }));
    fact(t("sd_f_last"), i.last ? when(i.last) : t("sd_never"), i.state === "stale" ? "t-bad" : null);
    if (i.count) fact(t("sd_f_kept"), t("sd_kept_val", { n: i.count, k: i.keep }));
    if (i.next && (i.state === "pending" || !i.last)) fact(t("sd_f_next"), when(i.next));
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
    // Red problems that have a history: straight to the "Eventos" view, filtered.
    const kind = /^container:/.test(i.id) ? "containers" : /^(vm:|sys:mirror)/.test(i.id) ? "system" : null;
    if (i.level === "bad" && kind && view !== "events") {
      const a = el("a", "goto events", t("ev_goto"));
      a.href = "#eventos";
      a.onclick = (ev) => { ev.preventDefault(); ev.stopPropagation(); evKind = kind; showView("events"); };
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
  if (d.wear !== null && d.wear !== undefined) c.append(" · " + t("wear", { p: d.wear }));   // SATA SSD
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
// A number with its unit in the page's language ("2 años", "860 GB").
const unit = (v, u, digits = 0) => new Intl.NumberFormat(LANG,
  { style: "unit", unit: u, unitDisplay: u === "year" || u === "day" ? "long" : "short", maximumFractionDigits: digits }).format(v);
// Hours as "2 años y 320 días"; under a year, only the days.
function yearsDays(hours) {
  const days = Math.floor(hours / 24), y = Math.floor(days / 365), d = days % 365;
  if (!y) return unit(days, "day");
  return new Intl.ListFormat(LANG).format([unit(y, "year"), ...(d ? [unit(d, "day")] : [])]);
}
// What the hours mean, line by line: time switched on, and time really working when the disk counts it.
function hoursLines(d) {
  const days = Math.floor(d.hours / 24), long = yearsDays(d.hours);
  const lines = [t("hours_on", { t: days < 365 ? long : `${unit(days, "day")} (${long})` })];
  if (d.spinHours !== null && d.spinHours !== undefined) lines.push(t("hours_spin", { h: num(d.spinHours), t: yearsDays(d.spinHours) }));
  if (d.busyMinutes !== null && d.busyMinutes !== undefined) lines.push(t("hours_busy", { h: num(Math.floor(d.busyMinutes / 60)) }));
  return lines;
}
// Hours; the meaning on hover, or written below on a phone (.more).
function hoursCell(d) {
  if (!d || d.hours === null || d.hours === undefined) return td(t("th_hours"), "—", "num");
  const lines = hoursLines(d), c = el("span"), h = el("span", "tip", num(d.hours));
  h.title = lines.join("\n");
  c.append(h, ...lines.map((x) => el("span", "more", x)));
  return td(t("th_hours"), c, "num");
}
// Bytes in decimal units, as the makers rate their disks: "55,7 TB", "860 GB".
const total = (b) => (b >= 1e12 ? unit(b / 1e12, "terabyte", 1) : unit(b / 1e9, "gigabyte"));
// Total read / written since the disk was made.
function usageCell(d) {
  const vals = d ? [d.readBytes, d.writtenBytes] : [];
  if (!vals.some((v) => v !== null && v !== undefined)) return td(t("th_usage"), "—", "num");
  const c = el("span", null, vals.map((v) => (v === null || v === undefined ? "—" : total(v))).join(" / "));
  c.title = t("usage_title");
  return td(t("th_usage"), c, "num");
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

// One card per pool (group "ZFS"): name + state, ZFS message if any, its disks by group, and
// the protection line at the end (last scrub or resilver), like the array card.
const openZfs = new Set();   // pools whose original ZFS message the user opened
function renderPools(pools) {
  $("g-zfs").hidden = !pools.length;
  $("pools").replaceChildren(...pools.map((p) => {
    const card = el("section", "card");
    const h = el("h2", null, p.name + " ");
    h.append(el("span", "pill " + (ZPILL[p.state] || "none"), p.stateText), omvLink("/storage/zfs/pools", t("open_omv")));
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
      [t("th_sectors"), "num"], [t("th_hours"), "num"], [t("th_usage"), "num"], [t("th_notes")]]));
    const body = el("tbody");
    for (const r of p.rows) {
      const tr = el("tr", r.kind === "group" ? "group" : null);
      if (r.kind === "group") {
        const c = el("td", null, groupName(r.name) + (r.state !== "ONLINE" ? ` · ${r.stateText}` : ""));
        c.colSpan = 9;
        tr.append(c);
      } else {
        const d = r.disk;
        const errs = el("span", (r.read + r.write + r.cksum) > 0 ? "t-warn" : null, `${r.read} / ${r.write} / ${r.cksum}`);
        errs.title = t("errors_title");
        tr.append(diskNameCell(r.name, d, r.depth > 0), td("ZFS", el("span", "pill " + r.level, r.stateText)),
          td(t("th_errors"), errs, "num"), smartCell(d), tempCell(d), sectorsCell(d),
          hoursCell(d), usageCell(d), notesCell(d));
      }
      body.append(tr);
    }
    table.append(body);
    card.append(table);
    const facts = el("div", "facts");
    facts.append(el("b", p.scanLevel === "warn" ? "t-warn" : null, p.scan));
    card.append(facts);
    return card;
  }));
}

// Disks outside the pools (system USB, unused disks).
function renderOthers(list) {
  $("g-others").hidden = !list.length;
  $("oempty").hidden = list.length > 0;
  $("others").replaceChildren(...list.map((d) => {
    const tr = el("tr");
    tr.append(diskNameCell(d.name, d, false), td(t("th_type"), d.type), smartCell(d), tempCell(d), sectorsCell(d),
      hoursCell(d), usageCell(d), notesCell(d));
    return tr;
  }));
}

function omvLink(url, text) {
  const a = el("a", "goto", text);
  a.href = "/#" + url; a.target = "omv";
  return a;
}
// The array tier (group "Arrays", one card): name + state, each disk with its role, space and
// SMART, then the protection line (parity sync, last comparison, weekly scrub, errors).
function renderBulk(b) {
  $("g-array").hidden = !b;
  if (!b) return;
  const card = el("section", "card");
  const lvl = ["bad", "warn"].find((l) => b.sync.level === l || b.scrub.level === l || (l === "bad" && (b.errors > 0 || b.sync.result === "failed"
    || b.sync.result === "held" || b.disks.some((d) => !d.mounted)))) || "ok";
  const h = el("h2", null, b.name + " ");
  h.title = b.mountpoint;
  h.append(el("span", "pill " + lvl, t("s_" + lvl)), omvLink("/services/snapraid", t("open_snapraid")));
  card.append(h);
  const table = el("table", "table disks");
  table.append(thead([[t("th_disk")], [t("th_role")], [t("th_space"), "num"], ["SMART"], [t("th_temp"), "num"],
    [t("th_sectors"), "num"], [t("th_hours"), "num"], [t("th_usage"), "num"], [t("th_notes")]]));
  const body = el("tbody");
  for (const r of b.disks) {
    const tr = el("tr");
    const space = !r.present ? el("span", "pill bad", t("bulk_missing")) : !r.mounted ? el("span", "pill bad", t("bulk_unmounted"))
      : r.size ? el("span", r.pct >= 90 ? "t-bad" : r.pct >= 80 ? "t-warn" : null, `${r.used} / ${r.size} (${r.pct} %)`) : "—";
    tr.append(diskNameCell(`${r.label} · ${r.name}`, r.disk, false), td(t("th_role"), t("role_" + r.role)),
      td(t("th_space"), space, "num"), smartCell(r.disk), tempCell(r.disk), sectorsCell(r.disk),
      hoursCell(r.disk), usageCell(r.disk), notesCell(r.disk));
    body.append(tr);
  }
  table.append(body);
  card.append(table);
  const facts = el("div", "facts");
  const fact = (label, value, cls) => { const s = el("span", null, label + " "); s.append(el("b", cls, value)); facts.append(s); };
  const cls = (l) => (l === "bad" ? "t-bad" : l === "warn" ? "t-warn" : null);
  fact(t("f_parity"), b.sync.text, ["failed", "held"].includes(b.sync.result) ? "t-bad" : cls(b.sync.level));
  if (b.changes) fact(t("f_changes"), b.changes);
  fact(t("f_scrub"), b.scrub.text, cls(b.scrub.level));
  if (b.errors > 0) fact(t("f_errors"), String(b.errors), "t-bad");
  card.append(facts);
  $("bulk").replaceChildren(card);
}

// The storage map (last group of Discos): every place OMVE uses, where it should be, where it was
// at the last check (omve apply or the nightly job), how it is protected; then the last good copies.
const mapName = (id) => (id.startsWith("folder:") ? t("map_folder", { path: id.slice(7) }) : t("map_" + id.replace(/-/g, "_")));
function renderMap(m) {
  $("g-map").hidden = !m || !m.rows.length;
  if (!m || !m.rows.length) return;
  const card = el("section", "card");
  const lvl = m.rows.some((r) => r.state === "wrong") ? "bad" : "ok";
  const h = el("h2", null, t("map_title") + " ");
  h.append(el("span", "pill " + lvl, t("s_" + lvl)));
  if (m.checked) h.append(el("span", "count", t("map_checked", { ago: agoText(Math.max(0, m.time - m.checked)) })));
  card.append(h);
  const table = el("table", "table disks");
  table.append(thead([[t("th_what")], [t("th_path")], [t("th_place")], [t("th_protection")]]));
  const body = el("tbody");
  const stateCls = { ok: "ok", wrong: "bad", absent: "none", unknown: "none" };
  for (const r of m.rows) {
    const tr = el("tr");
    const where = r.state === "wrong" ? t("map_wrong", { found: placeShort(m, r.found, r.label), expect: placeShort(m, r.expect, "") })
      : r.state === "absent" ? t("map_absent") : r.state === "ok" ? placeShort(m, r.found, r.label) : t("map_unknown");
    const place = el("span", "pill " + (stateCls[r.state] || "none"), where);
    tr.append(td(null, mapName(r.id)), td(t("th_path"), r.path), td(t("th_place"), place),
      td(t("th_protection"), r.protection.map((w) => t("prot_" + w)).join(" · ")));
    body.append(tr);
  }
  table.append(body);
  card.append(table);
  const facts = el("div", "facts");
  const fact = (label, ts) => { const s = el("span", null, label + " "); s.append(el("b", null, ts ? t("ago", { ago: agoText(Math.max(0, m.time - ts)) }) : t("never"))); facts.append(s); };
  if (m.image !== null) fact(t("f_image"), m.image);
  if (m.borg !== null) fact(t("f_borg"), m.borg);
  if (m.parity !== null) fact(t("f_parity_sync"), m.parity);
  card.append(facts);
  $("smap").replaceChildren(card);
}
// Short place for the map card (fits a phone): "system", the pool's name, the disk's label (vault-d2).
function placeShort(m, kind, label) {
  if (kind === "system") return t("map_on_system");
  if (kind === "fast" && m.fast) return m.fast;
  if (kind === "hdd" && (label || m.hdd)) return label || m.hdd;
  return placeText(kind, label);
}
// "system disk", "fast pool", "hard disks (vault-d2)", or the device for anything else.
function placeText(kind, label) {
  const k = kind.startsWith("other:") ? "other" : kind;
  return t("where_" + k, { what: kind.slice(6) }) + (label ? ` (${label})` : "");
}

// The nightly backups (one card in Resumen, after the system disk): last good copy, what is kept, the database dumps, the check.
function renderBackup(b) {
  $("backup").hidden = !b;
  if (!b) return;
  const card = el("section", "card");
  const h = el("h2", null, t("backup_title") + " ");
  h.append(el("span", "pill " + (b.level === "none" ? "none" : b.level), b.running ? t("bk_running") : t("s_" + (b.level === "none" ? "ok" : b.level))),
    el("span", "count", b.text), omvLink("/services/borgbackup/repos", t("open_borg")));
  card.append(h);
  const facts = el("div", "facts");
  const fact = (label, value, cls) => { const s = el("span", null, label + " "); s.append(el("b", cls, value)); facts.append(s); };
  if (b.result === "failed") fact(t("f_error"), b.error, "t-bad");
  if (b.warning) fact(t("f_warning"), b.warning, "t-warn");
  fact(t("f_archives"), String(b.archives));
  fact(t("f_repo"), b.repo);
  fact(t("f_data"), b.data);
  if (b.dumps.length) {
    const s = el("span", null, t("f_dumps") + " ");
    b.dumps.forEach((d, i) => {
      if (i) s.append(", ");
      const x = el("b", d.ok ? null : "t-bad", d.name + (d.ok ? " ✓" : " ✗"));
      if (!d.ok) x.title = d.error;
      s.append(x);
    });
    facts.append(s);
  }
  fact(t("f_check"), b.check, b.checkLevel === "bad" ? "t-bad" : null);
  card.append(facts);
  $("backup").replaceChildren(card);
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

// ---- Events view ------------------------------------------------------------------------------
// omve-events writes one event per line; the page asks for 30 days once a minute and filters here.
const KINDS = ["security", "containers", "system", "versions", "disks"];
const GROUPED = ["ssh_fail", "ssh_login", "web_fail", "web_login", "smb_fail", "sudo_fail"];
const FAILS = ["ct_restarted", "ct_died", "ct_oom", "ct_restart_crit", "ct_restart_crit_fail"];
const SYS_BAD = ["unclean", "vm_crash", "unit_failed", "ct_restart_crit_fail"];
// Where "Ver en OMV" goes for each source (OMV routes).
// Docker has no OMV page (no OMV Compose plugin): container events have no link.
const SRC_URL = { journal: "/diagnostics/system-logs/logs",
  libvirt: "/services/kvm/vm", apt: "/system/updatemgmt/updates", zfs: "/storage/zfs/pools" };
let evData = null, evAt = 0, evDays = 7, evKind = "all", lastContainers = [];
let hasDocker = true;   // false when Docker is not installed (docker.enabled: false): no containers anywhere

// Text with a singular form: key_1 when n is 1 and that key exists.
const tn = (key, n, vars) => t(n === 1 && TEXT[key + "_1"] !== undefined ? key + "_1" : key, { n, ...vars });
function dayLabel(ts, now) {
  const d = new Date(ts * 1000), today = new Date(now * 1000);
  const days = Math.round((new Date(today.toDateString()) - new Date(d.toDateString())) / 86400000);
  if (days === 0) return t("ev_today");
  if (days === 1) return t("ev_yesterday");
  return d.toLocaleDateString(LANG, { weekday: "long", day: "numeric", month: "long" });
}
const whenText = (ts, now) => `${dayLabel(ts, now).toLowerCase()} ${hhmm(ts)}`;

// Merge repeated logins/failures of the same user and IP that follow within 10 minutes (the
// collector already groups each minute): "23 intentos fallidos por SSH desde X en 10 min".
function mergeBursts(list) {
  const out = [], open = new Map();
  for (const e of [...list].sort((a, b) => a.ts - b.ts)) {
    if (!GROUPED.includes(e.type)) { out.push(e); continue; }
    const key = `${e.type}|${e.v.user}|${e.v.ip}|${e.acked}`;   // never across a "reviewed" mark
    const g = open.get(key);
    const end = g ? (g.v.last || g.ts) : 0;
    if (g && e.ts - end <= 600) {
      g.v.n = (g.v.n || 1) + (e.v.n || 1);
      g.v.last = e.v.last || e.ts;
    } else {
      const copy = { ...e, v: { ...e.v } };
      open.set(key, copy);
      out.push(copy);
    }
  }
  return out.sort((a, b) => b.ts - a.ts);
}

// Main text and grey detail of one event.
function evText(e) {
  const v = e.v || {}, n = v.n || 1;
  if (e.type === "apt") {    // one apt run: OMV upgrade first, else what it did
    const main = v.omv ? t("ev_apt_omv", { omv: v.omv }) : v.up ? tn("ev_apt_up", v.up)
      : v.inst ? tn("ev_apt_inst", v.inst) : tn("ev_apt_rm", v.rm);
    const d = [];
    if (v.omv) d.push(tn("ev_apt_up", v.up));
    if (v.kernel) d.push(t("ev_d_kernel", { kernel: v.kernel }));
    if (v.pkgs) d.push(v.pkgs);
    return [main, d.join(" · ")];
  }
  const main = tn("ev_" + e.type, n, v);
  const d = [];
  if (e.type === "ct_image" && v.image) d.push(v.image);
  if (e.type === "image_update_fail" && v.snapshot) d.push(t("ev_d_snapshot", { snap: v.snapshot }));
  if (/_end$/.test(e.type) && v.errors) d.push(tn("ev_d_errors", v.errors));
  if (/_end$/.test(e.type) && v.state === "CANCELED") d.push(t("ev_d_canceled"));
  if (e.type === "pool_state") d.push(`${v.from} → ${v.to}`);
  if (["ssh_fail", "web_fail", "smb_fail"].includes(e.type) && v.user) d.push(t("ev_d_user", { user: v.user }));
  if (GROUPED.includes(e.type) && v.last && v.last - e.ts >= 60) d.push(t("ev_d_within", { m: Math.round((v.last - e.ts) / 60) }));
  if (["ssh_login", "web_login"].includes(e.type) && n > 1) d.push(t("ev_d_times", { n }));
  if (e.type === "sudo_fail" && v.cmd) d.push(v.cmd);
  if (e.type === "ct_restarted") {
    d.push(t("ev_d_times", { n }));
    if (v.exit !== undefined) d.push(t("ev_d_code", { code: v.exit }));
  }
  if (e.type === "boot" && v.kernel) d.push(`kernel ${v.kernel}`);
  return [main, d.join(" · ")];
}

// Why a container failed, for the stability table.
function causeText(e) {
  const v = e.v || {};
  if (e.type === "ct_oom") return t("ev_cause_oom");
  if (e.type === "ct_restart_crit" || e.type === "ct_restart_crit_fail") return t("ev_cause_crit");
  if (v.exit !== undefined && v.exit !== 0) return t("ev_cause_exit", { code: v.exit });
  return t("ev_cause_restart");
}

function renderEvents() {
  if (!evData) return;
  const now = evData.time;
  const acks = evData.acks || {};
  const all = mergeBursts((evData.events || []).map((e) => ({ ...e, acked: evEnd(e) <= (acks[e.kind] || 0) })));
  const inPeriod = all.filter((e) => e.ts >= now - evDays * 86400);
  const shown = inPeriod.filter((e) => evKind === "all" || e.kind === evKind);
  const period = t({ 1: "ev_p1", 7: "ev_p7", 30: "ev_p30" }[evDays]);

  // Store state: dataset missing, no dataset, or the collector stopped.
  const note = $("evnotice");
  let msg = "";
  if (evData.store === "spool") msg = t("ev_store_spool");
  else if (evData.store === "none") msg = t("ev_store_none");
  else if (evData.lastRun && now - evData.lastRun > 600) msg = t("ev_stale", { t: whenText(evData.lastRun, now) });
  note.hidden = !msg;
  note.textContent = msg;

  // Kind chips with counts.
  const chip = (k, n) => {
    const a = el("a", evKind === k ? "on" : null, t("ev_k_" + k));
    a.href = "#"; a.dataset.kind = k;
    a.append(el("span", "n", n));
    return a;
  };
  const kinds = KINDS.filter((k) => hasDocker || k !== "containers");
  if (!kinds.includes(evKind) && evKind !== "all") evKind = "all";
  $("evkinds").replaceChildren(chip("all", inPeriod.length),
    ...kinds.map((k) => chip(k, inPeriod.filter((e) => e.kind === k).length)));
  $("evstabcard").hidden = !hasDocker;
  document.querySelectorAll("#evperiod a").forEach((a) => a.classList.toggle("on", Number(a.dataset.days) === evDays));

  renderEvTiles(inPeriod, now);
  renderStability(all, now);

  // Timeline grouped by day.
  $("evcount").textContent = t("ev_count", { n: shown.length, period });
  $("evempty").hidden = shown.length > 0;
  const rows = [];
  let day = "";
  for (const e of shown) {
    const label = dayLabel(e.ts, now);
    if (label !== day) { day = label; rows.push(el("div", "day", label)); }
    const [main, detail] = evText(e);
    const row = el("div", e.acked ? "ev acked" : "ev");
    const text = el("div", "text");
    text.append(el("span", "main", main));
    if (detail) text.append(el("span", "detail", " · " + detail));
    row.append(el("span", "time", hhmm(e.ts)), el("span", "dot " + e.level), el("span", "kind", t("ev_k_" + e.kind)), text);
    const url = SRC_URL[String(e.src || "").split(":")[0]];
    if (url) {
      const a = el("a", "goto", t("ev_view"));
      a.href = "/#" + url; a.target = "omv";
      row.append(a);
    } else row.append(el("span"));
    row.title = (e.acked ? t("ev_acked_row") + "\n" : "") + `${t("ev_source")}: ${e.src}` + (e.raw ? `\n${e.raw}` : "");
    rows.push(row);
  }
  $("evlist").replaceChildren(...rows);
}

// Time an event (or a merged burst) ends: what a "reviewed up to" mark is compared with.
const evEnd = (e) => (e.v && e.v.last) || e.ts;

// "Reviewed" controls under a tile (security, containers, system): a button while it counts
// something, else when it was reviewed in this period with "Deshacer". The mark lives on the server.
function ackControls(tile, kind, counted, now) {
  const at = (evData.acks || {})[kind] || 0;
  const send = async (upTo) => {
    try { evData.acks = await rpc("Omve", "ackEvents", { kind, upTo }); } catch (e) { showError(e); }
    renderEvents();
  };
  const box = el("div", "ack");
  if (counted.length) {
    const b = el("button", null, t("ev_ack"));
    b.title = t("ev_ack_tip");
    b.onclick = () => send(Math.max(...counted.map(evEnd)));
    box.append(b);
  } else if (at > now - evDays * 86400) {
    const b = el("button", null, t("ev_ack_undo"));
    b.onclick = () => send(0);
    box.append(t("ev_acked", { t: whenText(at, now) }) + " · ", b);
  } else return;
  tile.append(box);
}

// The 4 summary tiles: security, containers, system, versions (period of the chips). The first
// three count only what came after their "reviewed" mark.
function renderEvTiles(all, now) {
  const acks = evData.acks || {};
  const after = (kind) => all.filter((e) => evEnd(e) > (acks[kind] || 0));
  let list = after("security");
  const tile = (kind, level, value, sub) => {
    const x = el("div", "tile " + level);
    x.append(el("div", "label", t("ev_k_" + kind)), el("div", "value", value));
    if (sub) x.append(el("div", "sub", sub));
    return x;
  };
  const of = (types) => list.filter((e) => types.includes(e.type));
  const sum = (l) => l.reduce((s, e) => s + (e.v.n || 1), 0);

  const ssh = sum(of(["ssh_fail"])), web = sum(of(["web_fail"])), smb = sum(of(["smb_fail"])), sudo = sum(of(["sudo_fail"]));
  const fails = ssh + web + smb + sudo, locks = of(["locked"]).length;
  const parts = [["SSH", ssh], ["web", web], ["Samba", smb], ["sudo", sudo]].filter(([, n]) => n).map(([k, n]) => `${k} ${n}`);
  if (locks) parts.push(tn("ev_tile_locks", locks));
  const sec = tile("security", fails || locks ? (locks ? "bad" : "warn") : "ok",
    fails ? tn("ev_tile_sec_n", fails) : t("ev_tile_sec_0"), parts.join(" · "));
  ackControls(sec, "security", of(["ssh_fail", "web_fail", "smb_fail", "sudo_fail", "locked"]), now);

  list = after("containers");
  const per = {};
  for (const e of of(FAILS)) per[e.obj] = (per[e.obj] || 0) + (e.type === "ct_restarted" ? (e.v.n || 1) : 1);
  const worst = Object.entries(per).sort((a, b) => b[1] - a[1])[0];
  let ct;
  if (worst) {
    const c = lastContainers.find((x) => x.name === worst[0]);
    const sub = c ? t(c.state === "running" ? "ev_tile_ct_running" : "ev_tile_ct_down") : "";
    ct = tile("containers", "warn", tn("ev_tile_ct_n", worst[1], { name: worst[0] }), sub);
  } else ct = tile("containers", "ok", t("ev_tile_ct_0"), "");
  ackControls(ct, "containers", of(FAILS), now);

  list = after("system");
  const unclean = of(["unclean"]), bad = of(SYS_BAD);
  let sys;
  if (unclean.length) sys = tile("system", "bad", tn("ev_tile_sys_unclean", unclean.length), whenText(unclean[0].ts, now));
  else if (bad.length) sys = tile("system", "warn", tn("ev_tile_sys_n", bad.length), whenText(bad[0].ts, now));
  else sys = tile("system", "ok", t("ev_tile_sys_0"), "");
  ackControls(sys, "system", [...unclean, ...bad], now);

  const ver = all.filter((e) => e.kind === "versions");
  const vt = tile("versions", "none", ver.length ? tn("ev_tile_ver_n", ver.length) : t("ev_tile_ver_0"),
    ver.length ? whenText(ver[0].ts, now) : "");
  $("evtiles").replaceChildren(...[sec, hasDocker ? ct : null, sys, vt].filter(Boolean));
}

// Container stability over 7 days, whatever the chosen period: failures 24 h / 7 d, a bar per
// day, last failure with its cause. Containers that exist now plus any that failed.
function renderStability(all, now) {
  const week = all.filter((e) => e.ts >= now - 7 * 86400 && FAILS.includes(e.type));
  const names = [...new Set([...lastContainers.map((c) => c.name), ...week.map((e) => e.obj)])].sort();
  $("evstabempty").hidden = names.length > 0;
  const weight = (e) => (e.type === "ct_restarted" ? (e.v.n || 1) : 1);
  $("evstab").replaceChildren(...names.map((name) => {
    const mine = week.filter((e) => e.obj === name);
    const d1 = mine.filter((e) => e.ts >= now - 86400).reduce((s, e) => s + weight(e), 0);
    const d7 = mine.reduce((s, e) => s + weight(e), 0);
    const perDay = Array.from({ length: 7 }, (_, i) => mine
      .filter((e) => e.ts < now - (6 - i) * 86400 && e.ts >= now - (7 - i) * 86400).reduce((s, e) => s + weight(e), 0));
    const top = Math.max(1, ...perDay);
    const bars = el("span", "days");
    for (const n of perDay) {
      const b = el("span", n ? null : "zero");
      b.style.height = `${Math.max(3, Math.round((n / top) * 16))}px`;
      b.title = String(n);
      bars.append(b);
    }
    const c = lastContainers.find((x) => x.name === name);
    const last = mine[0];
    const tr = el("tr");
    tr.append(
      td(null, el("span", "name", name)),
      td(t("ev_th_now"), c ? pill(STATE, c.state, c.level) : el("span", "no", "—")),
      td("24 h", String(d1), "num"),
      td(t("days7"), el("span", "n" + (d7 ? " t-warn" : ""), String(d7)), "num"),
      td(t("ev_th_perday"), bars),
      td(t("ev_th_last"), last ? `${whenText(last.ts, now)} · ${causeText(last)}` : "—"),
    );
    return tr;
  }));
}

async function loadEvents(force) {
  if (!force && Date.now() - evAt < 60000) { renderEvents(); return; }   // new events: once a minute
  evAt = Date.now();
  evData = await rpc("Omve", "getEvents", { days: 30 });
  renderEvents();
}
document.addEventListener("click", (ev) => {
  const k = ev.target.closest("#evkinds a[data-kind]");
  const p = ev.target.closest("#evperiod a[data-days]");
  if (!k && !p) return;
  ev.preventDefault();
  if (k) evKind = k.dataset.kind;
  if (p) evDays = Number(p.dataset.days);
  renderEvents();
});

// ---- View switch (Overview / Disks / Events), remembered in the address (#discos, #eventos) -----
const VIEW_HASH = { disks: "#discos", events: "#eventos" };
let view = Object.keys(VIEW_HASH).find((k) => VIEW_HASH[k] === location.hash) || "overview";
function showView(v) {
  view = v;
  $("view-overview").hidden = v !== "overview";
  $("view-disks").hidden = v !== "disks";
  $("view-events").hidden = v !== "events";
  document.querySelectorAll(".views a[data-view]").forEach((a) => a.classList.toggle("on", a.dataset.view === v));
  history.replaceState(null, "", VIEW_HASH[v] || location.pathname);
  if (v === "overview") historyAt = 0;
  if (v === "events") evAt = 0;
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
    lastContainers = o.containers || [];
    $("vmcard").hidden = !o.virt;
    $("cols").classList.toggle("single", !o.virt);   // Storage takes the whole width alone
    hasDocker = o.docker !== false;
    $("ctcard").hidden = !hasDocker;
    renderVms(o.vms);
    renderStorage(o.storage);
    renderSystem(o.system, o.time);
    renderBackup(o.backup || null);
    if (view === "overview") loadHistory(false).catch(() => {});
    if (view === "disks") {
      const d = await rpc("Omve", "getDisks", { lang: LANG });
      renderPools(d.pools || []);
      renderBulk(d.bulk || null);
      renderOthers(d.others || []);
      renderMap(await rpc("Omve", "getStorageMap", { lang: LANG }).catch(() => null));
      $("smartfoot").textContent = d.smartAge ? t("smart_foot", { t: d.smartAge }) : t("smart_none");
    }
    if (view === "events") await loadEvents(false);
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
