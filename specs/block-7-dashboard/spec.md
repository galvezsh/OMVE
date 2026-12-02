# Block 7 — Dashboard plugin (openmediavault-omve)
Status: done (v0.6.1, tested on VM) (user, 2026-11-28: free hand on layout; must show pending package updates)

## Goal
A clear, at-a-glance OMV dashboard for a server that is always on: server state, containers,
VMs and storage, each as tidy colour-coded cards. Shipped as an own OMV plugin (.deb) so OMV
upgrades never remove it.

## Acceptance criteria
- AC1: Installing the .deb adds an RPC service `Omve` and dashboard widgets; OMV rebuilds its
  web UI and reloads its engine through the standard dpkg triggers. Removing it cleans up.
- AC2: "Servidor" card: tiles for overall state, CPU, temperature, RAM, ZRAM, pending package
  updates (count, links to the updates page), reboot required (only when true), uptime,
  OMV and kernel versions. Green / yellow / red by thresholds.
- AC3: "Contenedores" card: one tile per container, green running and healthy, yellow
  starting/restarting, red unhealthy or stopped while set to start automatically.
- AC4: "Contenedores · detalle" table: name, state, health, starts automatically, up since,
  CPU, RAM, image (hidden by default).
- AC5: "Máquinas virtuales" table: name, state, autostart, vCPU, RAM; a clear empty message
  when there are none or libvirt is off.
- AC6: "Almacenamiento" card: Root + one tile per ZFS pool with real usage (`zpool list`) and
  health; red if not ONLINE or ≥ 90 %, yellow ≥ 80 %.
- AC7: Works with Docker stopped (empty container cards, no errors) and with no pools.
- AC8: Only administrators can call the RPC methods and see the cards.
- AC9: Each card refreshes on its own (10–30 s); `docker stats` is cached 15 s so the RPC
  answers fast.

## Out of scope
Actions (start/stop) from the dashboard; charts history (OMV already has RRD graphs).

## Implementation notes (2026-11-28)
- RPC `Omve` (engined/rpc/omve.inc): getServer, getContainers, getVms, getStorage; data from
  System.getInformation, docker inspect/stats (stats cached 15 s in /run/omve), virsh,
  df + zpool list. Levels ok/warn/bad/none → classes omv-background-color-pair-success/
  warning/error.
- 5 widgets in workbench/dashboard.d (grid + datatable). dpkg triggers: update-workbench
  (postinst/postrm) and restart-engined (DEBIAN/triggers), as the official plugins do.
- Widget selection is stored per browser (localStorage key `dashboard_widgets`): cannot be
  preset server-side; the user enables the OMVE cards in Dashboard → settings.
- Tested on VM: all methods return real data (8 containers, 2 test VMs, Root + 2 pools,
  23 pending updates); a stopped VM with autostart turns the overall state red.
- Not checked: how it looks in the browser (needs the user), real CPU temperature sensors
  (VM has none), Docker stopped case.

## v0.2 — own page /omve/ (2026-11-28)
- OMV's dashboard lays cards out in equal CSS columns (break-inside: avoid); the widget schema
  has no width/order and OMV loads no custom CSS → wide tables never fit. Decision (user): a full
  page of our own served by OMV's nginx at /omve/ (like kvm's /kvm-monitor/), using the OMV
  session and `Omve.getOverview` through /rpc.php. OMV dashboard keeps 2 compact cards
  (OMVE · Estado with short texts, OMVE · Contenedores tiles).
- nginx: /etc/nginx/openmediavault-webgui.d/omve.conf (conffile) with `location ^~ /omve/`
  (without ^~ OMV's regex location for .html wins → 404 → redirect to /#/404). OMV's salt only
  manages its own files there, so ours survives. postinst/postrm reload nginx.
- Page: plain HTML/CSS/JS, no external resources, light/dark (prefers-color-scheme), phone
  layout (tables become cards). Text via textContent only (no HTML injection).
- Checked: curl /omve/ 200 + assets; rpc without session → "Session not authenticated", with
  session → data; headless Firefox renders at 1400 px (light/dark) and 420 px with real VM data.
- Not checked: the user's own browser; the login redirect flow by hand.

## v0.3 — issues list (2026-11-28)
- `getOverview.issues`: plain-language list of every red/yellow item (containers, VMs, pools,
  updates, reboot), red first; shown as a list on top of the page and as the tooltip
  (`detail`) of the Estado card in the OMV dashboard.

## v0.4 — severity rules, critical items, dismissable issues (2026-11-28)
- Red (always an issue): container running but unhealthy; container restarting in a loop;
  critical container/VM stopped; crashed VM; pool not ONLINE; disk ≥ 90 %.
- Yellow issue: health starting, disk ≥ 80 %, pending updates, reboot required.
- Orange "off" (shown, never an issue): non-critical container/VM stopped (on-demand services,
  test VMs). Paused VM = yellow pill, no issue.
- Critical = Docker label `omve.critical=true` (set in the stacks: nextcloud trio, wireguard,
  plex) or ★ on the page (Omve.setCritical → /etc/omve/dashboard.json). Label stars can't be
  toggled from the page.
- ✕ on an issue → Omve.dismissIssue(id); hidden until the problem disappears (ids pruned on
  each getOverview), "N avisos ocultos · mostrar" → Omve.restoreIssues. Params validated by
  datamodels/rpc.omve.json.
- No counters: header pill says Problema / Atención / Correcto; issues stacked on top.
- Tested on VM: each case above (normal stop silent, critical stop red, star on VM, dismiss,
  reappear after recovery, invalid name rejected, hung container with failing healthcheck red).

## v0.5 (2026-11-28)
- GPU tile: AMD via /sys/class/drm/card*/device/gpu_busy_percent + its hwmon temp1 (the real
  AMD APUs use amdgpu), NVIDIA via nvidia-smi; Intel/virtual GPUs → "—".
- Live meters use 4 levels: green, yellow, orange ("high"), red. CPU 60/75/90 %, temp
  60/70/85 °C, GPU 60/75/90 % and 60/70/85 °C (worst of both), RAM 70/80/90 %, ZRAM 50/70/90 %.
  Storage keeps yellow 80 / red 90. OMV dashboard maps "high" to its warning colour.
- Every ★ toggles; conf stores the user's choice per name (true/false) overriding the compose
  label (old list format migrated). Default critical labels: nextcloud trio, wireguard, duckdns
  (Plex is optional).
- Not checked: real GPU counters (VM has none; amdgpu path verified only by design).

## v0.6 — e-mail alerts, red issues can't be hidden (2026-11-28)
- Only red issues are e-mailed (user's choice; yellow never). `omve-alert` (bash + jq) runs from
  omve-alert.timer every 2 min (OnActiveSec 2 min so the engine has reloaded after install):
  calls `Omve.getAlerts` (red only, dismissal ignored), keeps /var/lib/omve/alerts.json and
  sends one mail per run: "[OMVE] Problema grave" (new), "[OMVE] Sigue sin resolverse"
  (every REMIND_HOURS, default 12, /etc/default/omve-alert), "[OMVE] Resuelto". OMV prefixes
  the subject with the hostname.
- Mail goes to root via OMV's notification system (System → Notification; Gmail needs an app
  password typed by the user in the web UI; OMVE never stores mail credentials).
- OMV facts: with notifications off /usr/sbin/sendmail → /usr/bin/true (mail silently
  dropped); server 127.0.0.1/localhost means "no relayhost"; EmailNotification.set takes flat
  authenable/username/password.
- Red issues have no ✕ and are never hidden (server ignores dismissals for them).
- Tested end to end on the VM with a Mailpit catcher: new / reminder (simulated 13 h) /
  resolved, no repeats, delivered to the configured address. Then cleaned up.
- Not tested: real Gmail delivery (needs the user's app password).

## v0.8 — the page is called Argos (2026-11-29)
- User chose the name "Argos" (the hundred-eyed watcher). Only visible text changes: page
  title `Argos · <host>` and header, OMV cards "Argos · Estado" / "Argos · Contenedores", mail
  subjects "[Argos] ...", installer messages. Package, commands, units, RPC (Omve.*) and paths
  keep "omve".
- Page moves to /argos/ (nginx `location ^~ /argos/`); /omve and /omve/* answer 301 to the same
  path under /argos/ so old links keep working. Alert mails link to /argos/.
- Checked on the VM: 0.8.0 installed over 0.7.1 (conffile replaced), nginx -t ok, /argos/ 200,
  /omve/... 301 → /argos/..., cards renamed in dashboard-widget-config.json, omve-alert runs.

## v0.9 — new-tab link and logo (2026-11-29)
- OMV's SPA has a route `/externalRedirect/<url-encoded>` whose resolver calls
  `window.open(url, "_blank", "noopener")` (same trick the kvm plugin uses for /kvm-monitor/).
- Left menu item "Argos" (navigation.d/argos.yaml, position 15 = right after Dashboard, icon
  mdi:eye, admin only) → /externalRedirect/%2Fargos%2F: opens Argos in a new tab.
- Card "Argos · Estado": `Omve.getServer` gives the "Estado" tile that same url (only for the
  OMV card; the Argos page's own tiles keep their in-OMV links).
- Logo: assets/logo/ (argos.svg mark, favicon.svg simplified for 16-32 px, banner light/dark,
  PNGs 512/192/32 and 900x240). tools/render-logo.py renders PNGs with librsvg (GdkPixbuf) and
  copies argos.svg, favicon.svg, favicon-32.png, argos-192.png to the page. Page header shows
  the mark; favicon and apple-touch-icon are ours (was OMV's /favicon.svg).
- Not done: OMV login page and fastfetch logo stay as they are (OMV regenerates its own files;
  fastfetch layout depends on the 9-column debian_small logo).
- Checked on the VM: 0.9.0 installed, menu entry in navigation-config.json, assets 200,
  getServer Estado url. Not checked: the click in a real browser.

## v0.10 (2026-11-29)
- Renamed Argos → SpyTower (page /spytower/, menu "SpyTower" with mdi:binoculars, cards
  "SpyTower · …", mail subjects "[SpyTower]"). Old /argos, /argos/*, /omve, /omve/* → 301.
- New own logo: watchtower with an eye in the cabin (assets/logo/spytower*).
- Each section links to its OMV page ("Abrir en OMV ↗", target="omv"): Compose containers,
  KVM VMs, ZFS pools. OMV uses hash routes (/#/...).
- Tested on the VM: addresses, redirects, links in the page, alert/update scripts, no old files
  left after the upgrade (from a clean copy of the repo).
- 0.10.1: links opened a login page (OMV keeps the user per tab in sessionStorage): the page now
  stores getOverview.session and opens OMV with window.open so the tab inherits it.

## v0.11 (2026-11-29): Discos view
- Switch Resumen / Discos (remembered as #discos). Discos: one card per pool (state, space,
  last scrub/resilver, ZFS status/action in a <details>, vdev groups "espejo N · mirror-N") with
  per-disk ZFS state, R/W/C errors and SMART (status, temp, realloc/pending/uncorrectable or NVMe
  wear, hours, asleep, notes); "Otros discos" (outside pools: system USB, unused disks).
- omve-smart + timer (30 min): `smartctl -n standby` (never wakes disks), lsblk JSON fallback for
  model/size/USB. Thresholds: HDD 50/55 °C, SSD/NVMe 65/75 °C; failing/pending/uncorrectable =
  red; realloc/CRC increase over baseline = yellow; NVMe critical warning/spare = red, wear
  90/100 %.
- Tested on the VM: real data (QEMU disks report SMART), simulated degraded pool + bad SMART
  (right issues, red ones in getAlerts), restored. tests/test-smart.sh: 8 cases (two bugs
  found: `passed // null` hid false; NVMe shown as rotational).

## v0.12 (2026-11-29): history and power
- Header: refresh pill (2/3/5/10/30 s/Pausa) left of Resumen/Discos, both rounded.
- Historial card (Resumen): 1 h / 24 h / 7 d; CPU % from collectd; power estimate (W) with kWh
  today / 7 days / month; tile "Consumo" with its breakdown as tooltip.
- omve-power + timer (1 min), RRD under rrdcached; dashboard.power in the profile (checked).
- Tested on the VM: CPU chart with real history; power points every minute (~47 W estimated:
  6 HDD spinning); energy totals right (6 min at 47 W = 0.005 kWh). Not testable here: RAPL
  (the VM has no power sensor) -> check `cpu_source: rapl` on the real Ryzen.

## v0.13 (2026-11-29): login, languages, network
- Own login form (Session.login, admins only) + logout; the OMV session is the same.
- Languages es/en/pt/fr/de/it: www/lang/*.json shared by page, RPC (lang param, tile ids) and
  the mail scripts; page follows OMV's UI language; server default /etc/omve/language from the
  profile's `language`.
- Network chart (collectd if_octets, upload up / download down) replaces the power estimate
  (removed: not precise enough). Tiles RAM (without ARC), ARC, ZRAM.
- Refresh measured from the start of each request; getOverview ~0.2 s (own sysInfo, docker
  stats in the background).
- Tested on the VM: tiles/issues in en/de/es/fr from the RPC, network history, mails scripts,
  page in es/en and login screen (headless Firefox against a mock of rpc.php).
