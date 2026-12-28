<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo/omve-banner-dark.png">
    <img src="assets/logo/omve-banner.png" alt="OMVE — Open Media Virtual Environment: NAS, Docker and virtual machines on ZFS" width="560">
  </picture>
</p>

# OMVE — Open Media Virtual Environment

Turns a clean **OpenMediaVault 8** install into a complete, configured and hardened home server
from one profile folder. Run it again at any time: it only changes what differs from the profile.

- **NAS** — your files and media on ZFS, shared on your network (Samba).
- **Apps (Docker)** — Nextcloud, Plex, Transmission, WireGuard + Pi-hole, FileBrowser, DuckDNS…
  each with its own locked account, its own ZFS dataset and security checks.
- **Virtual machines (KVM)** — through OMV's KVM plugin, stored on the fast pool.
- **ZFS underneath** — snapshots, integrity checks; an optional array of hard disks (XFS +
  MergerFS + SnapRAID) for disks that ZFS does not suit (SMR).
- **SpyTower** — its own page inside OMV: health of disks, pools, apps and backups, events and
  e-mail alerts, automatic container updates with roll-back.

## What is new in 0.20, and why
0.20 is a rewrite from scratch of the 0.18 installer (Bash). In full test runs 0.18 kept failing
on things outside its control (apt locks, OMV reloading its own services in the middle of a step)
and once on a silent bug. A home server has to be stable, so the tool was rebuilt to be
predictable first:

- **Python and a desired-state engine.** Every step checks the server, changes only what differs
  and checks again. It waits until apt and OMV are idle, retries only temporary failures, stops
  with an error code that says what to do, and `omve plan` shows every change before it is made.
  A second run makes 0 changes.
- **A profile folder instead of one big file** (`server.yaml`, `storage.yaml`, `apps/`, `keys/`,
  `secrets.env`), checked strictly: all problems are listed at once, before anything changes.
- **Docker from Docker's own repository, without OMV's Compose plugin**, so OMVE has full control
  and never fights OMV's configuration. Its data always stays on the system disk.
- **Safer apps.** Each app runs with its own locked account; a security check refuses privileged
  containers, extra powers or devices the app did not declare, the host's network, the Docker
  socket and compose variables that are not set. Passwords live only in `secrets.env`.
- **The system disk holds everything that is not data, and it is never a USB stick** (no SMART,
  it wears out). The nightly backup copies the server's own state too, the array's SnapRAID
  content file is kept on the system disk and on every data disk, a weekly image of the system
  disk is made, and SpyTower warns in red (by e-mail) when the system disk is wearing out.
- **A storage map** (`omve status`, SpyTower) checks that every piece is where it should be, so a
  disk that did not mount is noticed before anything is written in the wrong place.
- **SpyTower 0.29**: the storage map, red alerts for the system disk, events you can mark as
  reviewed, GPU use for AMD, NVIDIA and Intel (i915) graphics.
- **Tested in a virtual machine block by block**, then full runs of three disk layouts, faults
  injected on purpose (disks unmounted, apps crashing, apt busy) and the growth of the pools.

Coming from 0.18: the old profile file is not read any more; write the new profile folder
(`profiles/example` is a complete one) on a fresh OMV 8 install.

## Before you start (by hand)
1. Install OMV 8 from the official ISO on the system disk, an **SSD, NVMe or hard disk — never a
   USB stick** (no SMART, it wears out; OMVE refuses it unless you pass `--allow-usb-system-disk`
   for that run), **with the data disks disconnected** (the installer wipes the disk you choose).
   Everything that is not data lives on the system disk (see "Where things live").
2. **Recommended: start with clean data disks.** Copy your data somewhere else first, let OMVE
   create empty pools (`wipe: true` erases disks that hold anything, after you type the pool
   name), then copy the data back into the shares. Afterwards set `wipe: false` again: a later
   reinstall then imports the pools and never erases them.
3. Write your profile (below) on your computer and check it there: `./omve plan --profile DIR`
   (it lists every problem in the profile at once).

## Install and use
Copy this folder to the server (e.g. `/root/omve`) and your profile folder (e.g. `/root/profile`,
root-owned, not writable by others, `secrets.env` 0600). As root:
```
/root/omve/omve check --profile /root/profile        # is the machine ready? changes nothing
/root/omve/omve plan  --profile /root/profile        # every change it would make; changes nothing
/root/omve/omve apply --profile /root/profile --reboot   # do it (reboots once for the new kernel)
omve apply                                           # later runs: profile remembered, omve installed
omve apply --only storage                            # one block (earlier ones must be done)
omve status                                          # last runs, pending reboot, storage map
omve profile                                         # the effective profile, passwords as ***
omve apps list | up | down | restart | logs [-f] | update APP
omve backup now                                      # the nightly job now, with its result
```
Options of `apply`: `--yes` (answers yes, never to typed confirmations such as wiping a disk),
`--reboot` (reboots by itself when the kernel changes; run `omve apply` again after it),
`--confirm-ssh-keys` (you already log in with your key: passwords off for SSH),
`--allow-usb-system-disk` (also on `check` and `plan`: accept a USB system disk for this run only;
not recommended). Exit codes: 0 done,
3 reboot needed, 1 error, 2 profile problem, 4 aborted. Log: `/var/log/omve/omve.log` (root only).

### The profile folder
```
profile/
  server.yaml     language, admin and Samba user, SSH port, mail, features, kernel, backup time…
  storage.yaml    fast pool (ZFS on SSD/NVMe), optional hdd tier (zfs or array), backups place, folders
  apps/<app>/     compose.yaml + app.yaml (account, folders, env, secrets) per app
  keys/*.pub      the admin's SSH public keys
  secrets.env     every password: ADMIN_PASSWORD, SMB_PASSWORD, MAIL_PASSWORD, BACKUP_PASSPHRASE,
                  <APP>_<NAME> for the apps (0600; never generated: you choose every password)
```
Start from `profiles/example/` (every option with its default) and the app templates in `apps/`
(see `apps/README.md`). The whole profile is checked before anything changes: unknown keys, bad
values, loose permissions and missing secrets are reported all at once.

## What it sets up (blocks, in this order)
1. **preflight** — OMV 8 on Debian 13, root, internet, KVM, the profile's disks present and not the
   system disk.
2. **base** — installs itself to `/usr/local/lib/omve`, updates the system, omv-extras, the Proxmox
   kernel with its ZFS (reboot), ZFS ARC limit, zram swap, system-disk care (noatime, journald).
3. **access** — admin user with sudo (password), Samba user, one locked account per app, lockouts
   after 3 failed logins (web, Samba), SSH with keys only and no root, login banner.
4. **storage** — pools (create from empty disks, or import existing ones: never formats a disk
   holding data unless `wipe: true` and you type its name), datasets, folders with owners and ACLs,
   Samba shares; empty mount folders are made immutable so nothing lands on the system disk when a
   pool is missing. Array mode: one XFS per disk (labels `<name>-dN`/`-pN`), MergerFS pool,
   SnapRAID parity, bound at the array's mountpoint.
5. **docker** — Docker from Docker's own repository (key fingerprint checked), images and
   containers in /var/lib/docker on the system disk, AppArmor/seccomp/no-new-privileges checked,
   empty docker group.
6. **apps** — per app: `.env` and secret files, folders, a security lint of the compose file,
   `docker compose up --wait`.
7. **vms** — OMV's KVM plugin, storage pool `omve-vms`, guests stopped within 60 s at power-off.
8. **health** — SMART (system disk too) with weekly short and monthly long tests, monthly scrubs,
   snapshot jobs, disk spindown (hdparm or hd-idle), weekly image of the system disk
   (fsarchiver, into the `backups` share), e-mail settings.
9. **dashboard** — SpyTower (the `openmediavault-omve` plugin), events, language.
10. **backup** — encrypted Borg repository in the backups place and the nightly job.
11. **map** — the storage map (below): written, then checked; something in the wrong place stops
    the run (E-MAP-PLACE).

### Where things live (the storage map)
| What | Where | Protected by |
|---|---|---|
| OMV, OMVE's settings and state (/etc/omve, /var/lib/omve), events, Borg cache, Docker images | system disk | weekly image; OMVE state also in the nightly Borg |
| One SnapRAID content copy (/snapraid.content) | system disk | one more copy on every data disk |
| Apps' data, database dumps, VMs, fast folders | fast pool | its mirror/raidz, nightly Borg (not VMs) |
| Hard-disk folders | hdd tier | its ZFS redundancy or the array's parity |
| Backups (Borg repository, system images) | backups place | the ZFS redundancy; in an array nothing: the parity leaves `backups/` out, because it changes every night and a dead disk could then not be rebuilt whole |

OMVE writes this map to `/etc/omve/storage-map.json` and checks it after every `omve apply`,
every night and in SpyTower (Discos tab): a thing found on another disk (for example a pool that
did not mount) is red and e-mailed. `omve status` shows each place, how it is protected and the
last good image, backup and parity sync.

### The nightly job (`backup.time`, 01:30)
Database dumps (containers labelled `omve.backup.db`) → ZFS snapshot of the fast pool → Borg
backup of that snapshot plus the system state (/etc/omve, /var/lib/omve, /etc/openmediavault;
the passphrase file is left out) (VM disks and `backup: false` datasets left out) → old
archives pruned (7 daily, 4 weekly, 6 monthly) → with an array: SnapRAID sync (held back and
e-mailed when more than `delete_threshold` files were deleted) and a weekly partial scrub → a
monthly `borg check` → the storage map check. One failed step does not stop the others;
SpyTower shows the result.
**Keep BACKUP_PASSPHRASE in your password manager: without it the backups cannot be read.**

Restoring (also from OMV: Services → Borg Backup, repository `omve`):
```
export BORG_PASSCOMMAND="cat /etc/omve/backup.pass"
R=$(jq -r .backup.repo /etc/omve/nightly.json)
borg list $R                                           # one archive per night: omve-<date>T<time>
mkdir /root/restore && cd /root/restore
borg extract $R::omve-2026-12-07T01:30:00 flash/apps/myapp/config   # a folder (paths start with the dataset)
borg extract $R::omve-2026-12-07T01:30:00 system/var/lib/omve/events  # a piece of the system state
```
Database dumps are in `<fast>/omve/dumps/` inside every archive: PostgreSQL with
`docker exec -i <container> psql -U <user> -d postgres < <name>.sql`, MariaDB with
`docker exec -i <container> mariadb -uroot -p < <name>.sql`, SQLite by replacing the file with the
app stopped.

### Replacing the system disk
When SpyTower says the system disk is near the end of its life (red, e-mailed), clone it while
it still works:
1. Server **off**. Connect the new disk (as big as the old one or bigger) and boot a live USB stick.
2. `lsblk -o NAME,SIZE,MODEL,SERIAL` — find the old and the new disk by model and serial.
3. `dd if=/dev/<old> of=/dev/<new> bs=16M status=progress conv=fsync`
4. Take the **old disk out before the first boot** (both disks have the same UUIDs).
5. Boot from the new disk; `omve apply` must report 0 changes.

A dead disk with no clone: install OMV 8 from the ISO on a new disk and restore the weekly image
from a live USB stick (`fsarchiver restfs`), or install OMV 8, run `omve apply` with the same
profile (pools are imported, never formatted) and `borg extract` the system state (above).

### Replacing a disk of the array
A dead (or missing) data disk takes the whole array down at the next boot: SSH, OMV and the apps that
do not use the array go on, SpyTower names the disk in red and mails you, and the parity is left as it
was. Nothing is lost while you wait for the new disk, and nobody can change the other disks meanwhile.
1. Server **off**. Take the bad disk out (also when it still half works) and connect the new one: at
   least as big as the old one, and no bigger than the parity disk when it is a data disk.
2. In `storage.yaml` put the new disk's name (`ls /dev/disk/by-id`) where the old one was, in `data:`,
   `parity:` and `backups.disk`. If the new disk holds something, set `wipe: true` in `hdd`.
3. `omve apply`, inside `tmux` (it takes hours with big disks): it formats the new disk with the name
   and identity of the old one and rebuilds its files from the other disks. Cut short, run it again: it
   goes on. Until it ends, the nightly job does not touch the parity.
4. Set `wipe: false` again.

If some file cannot be rebuilt (E-ARRAY-REBUILD) the log lists it: they are files whose neighbours on
the other disks changed after the last parity sync. When the dead disk held `backups/`, the backups
start again from zero that night.

## SpyTower
Menu **SpyTower** in OMV (or `http://<server>/spytower/`), with an OMV administrator session:
disks (SMART, wear of SSDs including a SATA system disk, hours and data read and written), pools and the array, apps, VMs, backups,
parity, versions.

### Events: what happened, and when
The **Events** view answers "what happened?" in one place, for the last 24 hours, 7 or 30 days:
- **Security**: failed logins on the OMV web UI, SSH, Samba and sudo (with user and IP; bursts
  grouped: "23 failed SSH attempts from X in 10 min"), accounts locked after failures, and who
  logged in.
- **Containers**: crashes with their exit code, restart loops, out of memory, stopped
  responding / responding again, automatic restarts of essential (★) containers, image changes.
  A **stability table** shows each container's failures over 7 days, so one that is "running
  now" but kept falling does not go unnoticed.
- **System**: unclean shutdowns (power cut, hang), boots, failed services, virtual machines
  started, stopped or crashed, a failed weekly system image, alerts e-mailed.
- **Versions**: package upgrades (OMV, kernel...), container image changes and `omve` runs, to
  match a problem with the change that caused it.
- **Disks**: only changes (pool state, scrub and resilver); the detail stays in the Disks view.

The Security, Containers and System tiles have a **✓ Reviewed** button: what they show now
stops counting (e.g. you mistyped your own password), so the tile turns green and lights up
again only with something new. Nothing is deleted: reviewed events stay in the list, dimmed,
and "Undo" brings the previous mark back. The mark is kept on the server, for every browser.

Each event shows where it came from (hover it) and a "View in OMV ↗" link to the matching OMV
page. Nothing new runs all the time: a small timer (`omve-events`, every minute) reads what the
system already logs from where it stopped last time. Events are kept on the system disk
(`/var/lib/omve/events`, also in the nightly backup), one file per month, for `events.keep_months`
months (12 by default). OMVE also turns on Samba's log of failed logins, which OMV leaves off.

### E-mail alerts
If a serious (red) problem appears, the server sends you an e-mail, reminds you every 12 h while
it lasts and tells you when it is solved. To turn it on, in the profile:

```yaml
mail:                      # server.yaml
  to: you@gmail.com        # who gets the alerts
```
```
MAIL_PASSWORD=abcd efgh ijkl mnop     # secrets.env: a Google app password, not your normal one
```

With Gmail that is all you need (create the app password at myaccount.google.com/apppasswords, with
or without its spaces). If the account that sends is not the one in `to`, put it in `user`. For
another provider add `server`, `port` and `tls`; with `cc` it also goes to a second address. OMVE
configures it in OMV and, when something changes, sends you a test e-mail. Without `mail:` in the
profile, set it up by hand in *System → Notification*.
The reminder interval is changed in `/etc/default/omve-alert`.

### Container image updates
Every day SpyTower checks for new images. Apps labelled `omve.update: "auto"` update themselves
every 14 days (`/etc/default/omve-update`): ZFS snapshot of the app's dataset first, then pull,
start and wait up to 10 minutes for them to be healthy; if not, the app is put back by itself
(dataset rolled back, previous images) and you get an e-mail. `omve apps update APP` does the same
for one app at once. Apps labelled `notify` only show a notice.

## Security: what OMVE does and what is up to you
What it takes care of:
- Nobody logs in over SSH as root or with a password (once you confirm your key); `sudo` asks for
  a password; the docker group is empty (Docker only through `sudo`).
- Each app has its own locked account; Postgres and Redis run as their own accounts, read-only.
  Apps may not mount the Docker socket, run privileged, use host namespaces, risky capabilities
  or disable AppArmor/seccomp (the lint refuses them). Docker runs with AppArmor, seccomp and
  no-new-privileges, no inter-container traffic by default and no TCP socket.
- Passwords live only in `secrets.env` (0600). They reach the apps through `.env` (0600 root) or,
  when the image can read a file, secret files (folder 0700 root): `docker inspect` does not show
  those. They never reach the log, command lines or this repository.
- 3 failed passwords in the web UI or in Samba lock the account for 5 minutes.
- Disks with data are never formatted without `wipe: true` and the typed name; missing pools
  cannot fill the system disk (immutable mount folders).
- The SpyTower page only shows data with an OMV administrator session.

What you must look after:
- Whoever administers the OMV web UI can do anything: use a strong password and do not expose the
  web UI to the Internet. On the router, open only the VPN (WireGuard, 51820/udp).
- The ports your apps publish are open on your local network, and so are OMV's own: rpcbind
  (111, for NFS), LLMNR (5355) and wsdd (5357, so Windows finds the shares).
- Apps whose image only reads passwords from environment variables show them to root in
  `docker inspect` (FileBrowser, DuckDNS, Plex, Pi-hole, Transmission).
- The weekly system image is not encrypted: it stays in the `backups` share (0700).
- omv-extras is installed with its official installer downloaded from GitHub (its sha256 goes
  into the log). System updates are not automatic: SpyTower shows a notice when there are some.

## Error codes
Every failure prints a stable code (scripts and tests rely on the code, never on the text).
| Code | Meaning |
|---|---|
| E-PROFILE (-MISSING, -PERM, -YAML, -UNKNOWN, -VALUE, -DUP, -RESERVED) | Problem in the profile: missing file, loose permissions, bad YAML, unknown key, bad value, duplicate, reserved name |
| E-SECRET-MISSING | A secret the profile needs is not in secrets.env |
| E-PREFLIGHT (-ROOT, -OS, -OMV, -NET, -KVM, -COMPOSE, -DOCKERIO, -USB) | The machine is not ready: not root, wrong OS or OMV, no network, no KVM, conflicting Docker setup, system disk on USB |
| E-CMD, E-CMD-TIMEOUT, E-CMD-MISSING | A command failed, took too long, or is not installed |
| E-RPC | An OpenMediaVault call failed |
| E-VERIFY | A change was made but the system still does not show it |
| E-BUSY | The system never became idle, or another OMVE run is going on |
| E-ABORT | You answered no, typed a wrong name, or no terminal was there to ask |
| E-ORDER | `--only` asked for a block whose earlier blocks are not done |
| E-STATE | OMVE's state file is unreadable |
| E-FILE | A file or folder OMVE manages is in the way (e.g. a file where a folder must be), or an unknown owner |
| E-ADMIN-GROUPS, E-SUDO-NOPASSWD, E-ID-CONFLICT | Accounts: wrong groups, password-less sudo, user or group ID taken |
| E-ZFS-DKMS | The ZFS plugin built ZFS with DKMS instead of using the Proxmox kernel's ZFS |
| E-DISK-MISSING, E-DISK-BUSY, E-DISK-SYSTEM | A profile disk is missing, in use, or is the system disk |
| E-STORAGE-NOTEMPTY, E-STORAGE-OVERLAP | A disk to set up holds data, or two places overlap |
| E-ARRAY-PARITY, E-ARRAY-ROLE | Array: parity disk too small, or a disk changed role |
| E-ARRAY-GONE, E-ARRAY-REBUILD | Array: a disk left the profile without a replacement (or is still connected), or some files of a replaced disk could not be rebuilt |
| E-DOCKER-KEY, E-DOCKER-GROUP, E-DOCKER-SECURITY | Docker: repository key does not match, docker group misuse, security check failed |
| E-APP-PRIV, E-APP-SOCK, E-APP-CAP, E-APP-DEVICE, E-APP-HOST, E-APP-UNCONFINED | An app asks for risky rights (privileged, Docker socket, capabilities, devices, host namespaces, no AppArmor/seccomp) without allowing it in app.yaml |
| E-BACKUP-NOTREPO, E-BACKUP-PASS | Backup place is not a Borg repository, or its passphrase is wrong |
| E-MAP-PLACE | Something OMVE keeps is not on the disk it should be on (a pool or a disk is not mounted?) |

## Known issues
- Turning Docker's live-restore off (OMVE does, on purpose) on a server where it was on stops the
  running containers once: start them with `omve apps up APP`.
- The first nightly backup copies everything (later nights only the changes): make sure the
  backups place has room for the fast pool's data (OMVE warns when it does not).
- SATA SSD wear in SpyTower comes from the drive's device statistics or vendor attributes (202,
  231); some drives report neither.
- When the e-mail settings are wrong the test mail stays queued: OMVE warns; check `postqueue -p`.
- After adding a second parity disk SnapRAID refuses the normal sync once: run `snapraid -c
  /etc/snapraid/<array>.conf --force-full sync` by hand (it rebuilds all parity: hours on big
  disks); until then the nightly parity step fails (red in SpyTower).
- An array installed before `backups/` was left out of the parity: if one disk held only backups,
  SnapRAID sees it empty and refuses the next sync. Once, by hand: `snapraid -c
  /etc/snapraid/<array>.conf --force-empty sync`.
- MergerFS 2.42.0: when no disk of the array has `min_free` left, a write into the array can hang
  instead of failing with "disk full" (seen in the VM with `min_free` bigger than the disks). Keep
  `min_free` well below a disk's size and add a disk before the array fills up.

## For developers
Layout, rules and how to test: `AGENTS.md`; design and decisions: `specs/rebuild/`.
- `tests/run` (lint + unit tests with a fake machine); VM tests: `specs/rebuild/testing.md`.
- The dashboard block builds the plugin on the server; `tools/build-plugin.sh` builds
  `dist/openmediavault-omve_<version>_all.deb` on its own.
- Logos in `assets/logo/` (`omve*` for this README, `spytower*` for the page);
  `tools/render-logo.py` re-renders the PNGs.

## Licence
OMVE and SpyTower are free software under the GNU Affero General Public License v3.0 only
(`LICENSE`): you may use, study, change and share them; if you share a changed version, or run it
for others over a network, you must offer its source code under the same licence.
