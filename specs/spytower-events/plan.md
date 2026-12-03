# Plan — SpyTower "Eventos"
Checked on the test VM 2026-12-03 (OMV 8, Debian 13): Python 3.13, systemd 257, OpenSSH 10,
zstd/gzip present, Samba logs to syslog.

## Collector: `omve-events` (plugin, /usr/sbin, Python 3 stdlib only)
Python instead of Bash: parsing, grouping and per-source state are clearer and testable with
fixtures (tests/test-events.py). Python 3 is on every OMV (salt needs it).
- Timer omve-events.timer: OnBootSec 1min, OnUnitActiveSec 1min; service oneshot, Nice 10,
  IOSchedulingClass idle, After openmediavault-engined.
- One run: read every source from its saved state → list of events → group bursts → append
  once → save state. Each source is a function `collect_<name>(state) -> events`, pure parsing
  split from I/O so the tests feed it sample lines/JSON.
- State /var/lib/omve/events.state.json (0600): journal cursor, boot id, last container/VM/
  mirror snapshots. Written only when it changed (~1 small write/min on the system disk).

### Sources (phase 1)
| Source | How | Events |
|---|---|---|
| journal | `journalctl -o json --after-cursor C --show-cursor` (first run: last 24 h; bad cursor → `--since` last run). MESSAGE may be a byte array: decode. | below |
| ↳ sshd-session / sshd | "Invalid user U from IP", "Connection closed by (invalid\|authenticating) user U IP … [preauth]", "Failed password for", "Accepted (publickey\|password) for U from IP" | ssh_fail (warn), ssh_login (info) |
| ↳ openmediavault-webgui | "Unauthorized login attempt from IP (username=U, …)", "Authorized login from IP (username=U, …)" | web_fail (warn), web_login (info) |
| ↳ sudo | "U : N incorrect password attempt(s) ; … COMMAND=C" | sudo_fail (warn) |
| ↳ smbd | "Auth: … user [D]\\[U] … status [NT_STATUS_X] … remote host [ipv4:IP:port]" (needs auth_audit:2) | smb_fail (warn) |
| ↳ pam_faillock (any id) | "Consecutive login failures for user U account temporarily locked" | locked (bad) |
| ↳ systemd MESSAGE_ID d9b373ed55a64feb8242e02dbe79a49c | unit entered failed state | unit_failed (warn) |
| ↳ OMVE_EVENT field | own scripts log structured entries (`logger --journald`): omve-alert (critical restart, alerts mailed) | ct_restart_crit (warn), ct_restart_crit_fail (bad), alert_new (info), alert_fixed (info) |
| boot | new boot id → the boot id we saw last (state) must be in `journalctl --list-boots` (OMV keeps /var/log in RAM: a power cut loses that boot's journal = unclean) and have MESSAGE_ID 98268866d1d54a499c4e98921d93bc40 (logind "System is powering down") or UNIT=shutdown.target. Unclean time = our last run. | boot (info) or unclean (bad) |
| docker | `docker inspect` of all containers, compared by name with the last snapshot (id, StartedAt, FinishedAt, ExitCode, OOMKilled, RestartCount, Health). New id = recreated (no event). Exit codes of restarted containers come from `docker events --filter event=die` since the last run (inspect shows 0 while running). | ct_died (bad, exit code), ct_oom (bad), ct_restarted (warn, n = RestartCount delta), ct_stopped (info: exit 0/137/143 and not running), ct_unhealthy (warn), ct_healthy (info, after unhealthy) |
| libvirt | `virsh list --all --name` + `domstate --reason`, compared with the snapshot | vm_start, vm_stop (info), vm_crash (bad) |
| mirror | /var/lib/omve/mirror.json state compared with the last one | mirror_bad (bad: failed/not_prepared/booted_from_mirror), mirror_ok (info, after bad) |

Phase 3 adds: apt history.log (offset + inode) → upgrade; omve-update → image_update/
image_rollback; omve runs → omve_run; zpool status JSON snapshot → pool_state, scrub_start/
scrub_end, resilver.

### Event record (one JSON line, ~200-400 B)
`{"ts":1733220000,"kind":"security","level":"warn","type":"ssh_fail","obj":"192.168.1.5",
"v":{"user":"root","ip":"192.168.1.5","n":23},"src":"journal:sshd-session","raw":"Invalid user …"}`
- kind: security | containers | system | versions | disks; level: info | warn | bad.
- Text = page language key `ev_<type>` with `{name}` placeholders from v (6 languages).
- raw: original line (first one of a group), max 300 chars.
- Bursts: within one run, same (type, user, ip) → one event with n and ts of the first.
  The page merges consecutive events with the same key within 10 min ("23 … en 10 min").

### Storage
- /etc/omve/events.conf (written by Block 7 from the profile): DIR=<mountpoint of the
  `use: events` dataset or empty>, KEEP_MONTHS=12.
- DIR usable = configured, a mountpoint (os.path.ismount) and writable → append to
  DIR/YYYY-MM.jsonl (0600). Else append to /var/lib/omve/events.spool.jsonl; when DIR is back,
  spool lines go to their month files and the spool is removed.
- Month change: previous months → YYYY-MM.jsonl.gz (gzip, stdlib; PHP reads it with
  compress.zlib://); files older than KEEP_MONTHS deleted.
- Profile: USES gets `events`; the dataset must be owner.mode "0700" (like backup);
  `events: {keep_months: 12}` (1-120) in defaults.yaml, example.yaml, profile_check.py.
- Block 3 (storage.sh smb_enable): if OMV's Samba extra options have no `auth_audit`, append
  `log level = <OMV loglevel> auth_audit:2` (keeps the user's own extra options).
- Block 7 (dashboard.sh): write /etc/omve/events.conf (mountpoint via dataset_mount_for).

### omve-alert
Rename "autoheal" (CONTEXT decision): AUTOHEAL_MINUTES → RESTART_MINUTES, autoheal.json →
critical-restarts.json; log with `logger --journald` (MESSAGE + SYSLOG_IDENTIFIER=omve-alert +
OMVE_EVENT + OMVE_OBJ); also one OMVE_EVENT per alert mail (new/fixed, with the issue text).

## Page (phase 2)
- RPC Omve.getEvents {days: 1|7|30} (admin only, like the rest): reads the month files that
  cover the period (+ spool), returns {events, store: ok|spool|none, keep_months}.
- View "Eventos" (#eventos): chips per kind with counts, period selector, 4 tiles, container
  stability table (restarts 24 h / 7 d, bars per day, last failure + cause), timeline by day;
  tooltip = src + raw; "Ver en OMV ↗" → OMV's system logs page (route checked in phase 2).
- Red issues with related events link to "Ver en Eventos".
- Mock: tmp/mock gets events.json; screenshots with tmp/mock/shot.sh.

## Tests
- tests/test-events.py: every parser on real VM lines (fixtures in tests/events/), grouping,
  container/VM/mirror diffs, storage (spool, month rollover, gzip, retention) in a temp dir.
- VM: cause each failure for real (bad SSH/web/Samba/sudo logins, faillock lock, container
  crash + restart loop + OOM + unhealthy, critical restart, VM crash (`virsh destroy`), failed
  unit, hard power-off (`virsh destroy omve-test`), pool missing → spool → flush).

## Versions
Plugin 0.19.0 (phase 1) → 0.20.0 (page) → 0.21.0 (versions/disks). OMVE 0.12.0.

## Risks / traps
- Journal MESSAGE can be a list of bytes in JSON output: decode before matching.
- Journal vacuumed past the cursor: journalctl fails → fall back to --since last run.
- Found while checking (not this feature): OMV's /etc/systemd/journald.conf.d/
  90-openmediavault.conf (SystemMaxUse=1G) is read after OMVE's 60-omve.conf (64M) and wins:
  `system.journal_max` has no effect. Tell the user; fix separately.
