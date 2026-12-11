# Core design (F1): engine, adapters, CLI
Status: approved design (2026-12-09). Python 3.13 (Debian 13), stdlib + PyYAML only on the server.

## Package layout
```
omve                         launcher (bash, 3 lines): exec python3 -I -X utf8 <dir>/src/omve/__main__.py "$@"
                             (__main__ adds src/ to sys.path; -I keeps /usr/lib/python3/dist-packages)
src/omve/
  __init__.py                VERSION = "0.20.0" (rebuild line; 1.0 only with the owner's OK)
  __main__.py                → cli.main()
  cli.py                     argparse, commands, exit codes
  errors.py                  error classes + codes
  ui.py                      terminal output + prompts (/dev/tty) ; log.py: file log + run lock
  redact.py                  known secrets + redact() (lowest level: used by errors, log, proc)
  profile/{load,schema,validate,model,secrets,keys}.py   load_profile() in validate.py
  engine/{step,runner,state,retry}.py
  system/{proc,files,idle,apt,omv,zfs,disks,users,systemd,docker,mail,host}.py
  blocks/{preflight,base,access,storage,array,docker,apps,vms,health,dashboard,backup}.py
  nightly.py                 nightly job (F9)
  apps_cmd.py                `omve apps` (F6)
files/                       static files installed verbatim (banner script, logo, units templates)
```
Rules: blocks never import subprocess (only system/*); system/* never reads the profile; only
cli.py catches OmveError at the top; no `except Exception` except in cli.py (log + exit 1) and in
nightly.py per step (each step records its own failure). Every function: a one-line docstring.

## errors.py
```python
class OmveError(Exception):        # code: str, message: str, hint: str = ""
class ProfileError(OmveError)      # E-PROFILE-*: carries list[Problem(file, key, code, text)]
class PreflightError(OmveError)    # E-PREFLIGHT-*: carries list of failed checks
class CommandError(OmveError)      # E-CMD (-TIMEOUT, -MISSING): argv (redacted), rc, tail of output
class RpcError(OmveError)          # E-RPC: service, method, OMV message (redacted)
class Transient(OmveError)         # retried by the runner (wraps the original error)
class VerifyError(OmveError)       # E-VERIFY: step applied but check() still reports a change
class Busy(OmveError)              # E-BUSY: system never became idle (lists what is busy)
class Aborted(OmveError)           # E-ABORT: the user answered no / wrong typed name
class NeedsReboot(Exception)       # not an error: stop the run, state = reboot pending
```
Codes are constants in errors.py and listed in README ("Error codes"). Tests assert codes only.

## system/proc.py
```python
@dataclass(frozen=True)
class Result: argv: tuple[str, ...]; rc: int; out: str; err: str
def run(argv, *, input=None, timeout=900, check=True, secret=False, env=None, cwd=None) -> Result
```
- Never a shell; argv is a list of str (TypeError otherwise). env = os.environ copy + LC_ALL=C.UTF-8
  + DEBIAN_FRONTEND=noninteractive.
- Logs `RUN <argv>`; with secret=True logs only argv[0] and argv[1] + "(arguments hidden)" and never
  logs input/out/err. Secrets go through `input=` (stdin) or a 0600 temp file, never argv.
- rc ≠ 0 and check → `classify(result)`: Transient if out/err matches TRANSIENT_PATTERNS, else CommandError.
- TRANSIENT_PATTERNS (regex, case-insensitive): `could not get lock`, `unable to acquire the dpkg
  frontend lock`, `/var/(lib/dpkg|cache/apt/archives|lib/apt/lists)/lock`, `failed to remove
  firmware packages`, `invalid rpc response`, `monit\.sock`, `socket connection broken`,
  `failed to connect .*engined`, `temporary failure resolving`, `connection timed out`,
  `could not connect to`, `failed to fetch`, `hash sum mismatch`.
- `redact(text, secrets=None)` (in omve/redact.py, to avoid an import cycle; `add_secret(v)` feeds
  the default set): replaces every known secret value (len ≥ 4) with `***`; used by log,
  CommandError and RpcError. The set of secrets = all values of secrets.env + prompted passwords.

## system/files.py
`write_if_changed(path, content, *, mode=0o644, owner="root", group="root") -> bool` (atomic:
temp file in the same dir, fchmod/fchown, fsync, rename, fsync dir; fixes mode/owner even when
content is equal; a symlink in place is replaced, never followed; True if anything changed) ·
`read_text(path) -> str|None` · `ensure_dir(path, mode, owner, group) -> bool` (a non-directory in
the way → E-FILE) · `json_write_if_changed(path, obj, mode)` (sorted keys, 2-space indent) ·
`write_atomic(path, data, mode, uid, gid)` (used by engine/state). Unknown user/group → E-FILE.

## system/idle.py
`Idle(readers, notify, clock, sleep)`: `check_idle() -> list[str]` (reasons; empty = idle) and
`wait_idle(timeout=1800, settle=2, interval=5, settle_interval=1)` (raises Busy). Idle = ALL true in
`settle` consecutive polls (1 s apart, or `interval` apart once something was busy in this wait):
1. No process named apt, apt-get, aptitude, dpkg, unattended-upgrade(s), omv-upgrade, omv-salt,
   salt-call, omv-installproxmox, omv-aptclean: basename of argv[0], or of argv[1] when argv[0] is
   an interpreter, or comm when not truncated. Exact names: unattended-upgrade-shutdown (always
   running on Debian) is NOT busy.
2. Locks free: open (never create) + `fcntl.lockf(LOCK_EX|LOCK_NB)` then unlock on
   /var/lib/dpkg/lock-frontend, /var/lib/dpkg/lock, /var/lib/apt/lists/lock,
   /var/cache/apt/archives/lock (missing file = free). Needs root.
3. `systemctl is-system-running` not `initializing`/`starting`.
4. If /usr/sbin/omv-engined exists: `omv-rpc -u admin Config isDirty '{}'` (the `{}` is required)
   answers rc 0 within 10 s.
5. If monit.service active: /run/monit.sock exists.
Prints one "Waiting for: <reasons>" line (notify = ui.info) per new reason set. Polls use
`proc.run(..., quiet=True)` (not logged). VM-checked: boot salt run seen; apt race waited.

## engine/step.py
```python
@dataclass(frozen=True)
class Change: text: str; destructive: bool = False; confirm: str | None = None  # name to type
@dataclass
class Step:
    id: str                         # "storage.pool:flash"
    title: str                      # "ZFS pool flash"
    check: Callable[[Ctx], Change | None]   # None = already as wanted; MUST NOT change anything
    apply: Callable[[Ctx], None]
    verify: Callable[[Ctx], None] | None = None   # extra live checks after apply
    idle: bool = True               # wait_idle() before apply (package/OMV steps)
    retries: int = 4
```
`Ctx` (dataclass): profile (model), sys (facade with apt, omv, zfs, disks, users, systemd, docker,
files, host, idle), ui, state, flags (`Flags`: plan, yes, reboot, confirm_ssh_keys).
`Block` (frozen): name, title, steps(ctx) → iterable of Step (consumed lazily), enabled(ctx) → bool.

## engine/runner.py
```
for block in selected blocks (fixed order):           ui.title(block.title)
  for step in block.steps(ctx):                        # generator: later steps may depend on earlier ones
    change = step.check(ctx)
    if change is None: ui.ok(step.title); continue
    if ctx.flags.plan: ui.plan(change.text); continue  # [PLAN] lines, nothing applied
    if change.destructive: ui.confirm_typed(change)    # tty only, never with --yes; else Aborted
    for attempt in 1..retries:
        if step.idle: sys.idle.wait_idle()
        try: step.apply(ctx); break
        except Transient: if last attempt: raise; ui.warn(retrying); sleep(BACKOFF[attempt-1])
    after = step.check(ctx)                            # generic verify: must be None now
    if after is not None: raise VerifyError(step.id, after.text)
    if step.verify: step.verify(ctx)
    ui.done(change.text); state.record(step.id)
  state.block_done(block.name)
```
- BACKOFF = (5, 15, 45, 120) s; clock and sleep injectable (unit tests).
- In plan mode a check whose prerequisite is missing (e.g. pool not created) returns
  Change("… (after <prerequisite>)") instead of failing.
- NeedsReboot from apply: [DONE] line, state.set_reboot_pending(boot_id, reason); with --reboot → `systemctl reboot`, else
  ui tells to reboot and run `omve apply` again. A later run with the same boot_id stops early.
- Exit codes (EXIT_* in runner.py): 0 ok, 1 error, 2 usage/profile error, 3 reboot needed, 4 aborted.
- `--only B` runs preflight + B; in plan mode the E-ORDER check is skipped (plan changes nothing).
- `state.record(step_id)` counts this run's changes (stored as last_run.changes; no per-step list).

## engine/state.py
`/var/lib/omve/state.json` (0600): `{profile, version, blocks_done: [..], reboot_pending: {boot_id,
reason}|null, ssh_keys_confirmed: bool, last_run: {start, end, result, command, changes}}`. Written
atomically (system/files.write_atomic); unreadable = E-STATE. State(path=None) = memory only (plan, laptop).

## ui.py / log.py
- Terminal lines: `== Title ==`, `  [OK]   text`, `  [DONE] text`, `  [PLAN] text`, `  [WARN] text`,
  `  [FAIL] text`, `          info`. Colours only on a tty. English only.
- `ask(question) -> bool` ([y/N], /dev/tty; --yes answers yes except typed confirmations and the
  SSH-key question), `ask_password(label) -> str` (twice, hidden), `confirm_typed(change)`.
- Log /var/log/omve/omve.log (dir 0700, file 0600): timestamps, RUN lines, outputs (redacted),
  every ui line. One run at a time: flock /run/omve.lock (E-BUSY "another OMVE run").
- Every run writes a journal entry for SpyTower Eventos: SYSLOG_IDENTIFIER=omve, OMVE_EVENT=omve_run,
  OMVE_OBJ=omve, OMVE_V={"cmd","version"} (same as 0.18 start_run; via `logger --journald`).

## system/omv.py (OMV adapter)
```python
NEW_UUID = "fa4b1c66-ef79-11e5-87a0-0002b3a176b4"
def call(service, method, params=None, *, secret=False) -> Any
def confdb_read(id, uuid=None) -> Any          # omv-confdbadm read [--uuid U] ID → JSON
def apply_changes() -> None                    # Config.applyChanges {"modules": [], "force": false}; then Config.isDirty must be false
def deploy(*modules) -> None                   # omv-salt deploy run <modules>
def stage_prepare() -> None                    # omv-salt stage run prepare
def installed() -> bool
```
- params None is sent as `{}` (OMV refuses null even for methods without parameters). Socket
  timeouts and broken JSON → Transient. apply_changes(): still dirty afterwards → Transient.
- call() uses OMV's module in-process: `from openmediavault.rpc import call, RpcException`
  (signature `call(service, method, params=None)`, admin context). It PRINTS the whole response on
  error: wrap in `contextlib.redirect_stdout(io.StringIO())`, redact, raise RpcError (or Transient
  when the message matches TRANSIENT_PATTERNS; RuntimeError "Socket connection broken"/"Failed to
  connect" → Transient).
- Callers never log params when secret=True (setUser, EmailNotification.set, BorgBackup.setRepo).
- Each setter is followed by a read-back in the step's check() (generic verify).

## system/apt.py
`installed(pkg) -> bool` (dpkg-query Status "install ok installed") · `version(pkg) -> str|None` ·
`available(pkg) -> bool`
(apt-cache policy Candidate not "(none)") · `install(*pkgs)` (apt-get install -y -o
Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold) · `update()` · `upgrade()`
(= `omv-upgrade`) · `remove(*pkgs)`. Package names are checked (never an option); timeouts 1 h. Apt conf /etc/apt/apt.conf.d/90omve: `DPkg::Lock::Timeout
"600"; Acquire::Retries "5";` (written by base block, step 1).

## cli.py
```
omve check   [--profile DIR]                      preflight only; changes nothing
omve plan    [--profile DIR] [--only BLOCK]       every [PLAN] line; changes nothing
omve apply   [--profile DIR] [--only BLOCK] [--yes] [--reboot] [--confirm-ssh-keys]
omve status                                       state + main live facts; changes nothing
omve profile [--profile DIR]                      effective profile, secrets as ***
omve apps    list | up APP | down APP | restart APP | logs APP [-f] | update APP
omve nightly run | status                         (timer runs `omve nightly run`)
omve backup  now                                  start omve-nightly.service, follow, show result
omve version
```
BLOCKS (order): preflight, base, access, storage, docker, apps, vms, health, dashboard, backup.
`--only B` needs every earlier enabled block in state.blocks_done (E-ORDER), except preflight.
Not yet: apps, nightly, backup (F6/F9). `--profile` defaults to the profile remembered by the last
apply (state.json); none → E-PROFILE-MISSING (exit 2). apply needs root (E-PREFLIGHT-ROOT), takes
the run lock, writes the omve_run journal entry and state.last_run. Root runs log to
/var/log/omve/omve.log. Ctrl-C → exit 4, state result "interrupted".
`check`/`plan`/`profile` run on the laptop too (no root): blocks with `needs_root` (all but
preflight) print "skipped (not root)"; preflight's root-only checks skip themselves. Ctx.root
carries the flag.

## Install location on the server
Base block step `self.install`: copies `omve` + `src/` + `files/` to /usr/local/lib/omve
(root 0755, files 0644) and links /usr/local/sbin/omve → /usr/local/lib/omve/omve; writes
/etc/omve/version. Timers and SpyTower always call /usr/local/sbin/omve.
