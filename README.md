<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo/omve-banner-dark.png">
    <img src="assets/logo/omve-banner.png" alt="OMVE — Open Media Virtual Environment: NAS, Docker and virtual machines on ZFS" width="560">
  </picture>
</p>

# OMVE — Open Media Virtual Environment

Turns a clean **OpenMediaVault 8** install into a complete, configured and hardened home server
from a single profile file. No manual steps, and the same result every time you install it.

- **NAS** — the heart of it all: your files and your media, shared on your network.
- **Docker** — services (Nextcloud, Plex, Transmission…) deployed simply, each one with its own
  user, permissions and space.
- **Virtual machines (KVM)** — virtualization built into the Linux kernel itself, for when you
  need it.
- **ZFS** — underneath everything: data integrity, snapshots and the ability to roll back.

Everything is integrated into the OMV web UI, with its own dashboard (**SpyTower**) that watches
the server and sends e-mail alerts.

## Why OMVE
OMVE starts from a simple idea: a **NAS first**, with services in containers and virtualization
as an extra, all in **a single system**.

| | Approach | Difference from OMVE |
|---|---|---|
| **Proxmox VE** | Virtualization platform | The NAS usually runs inside a VM with the disks passed through to it: two systems to maintain and more layers between the data and the disks. OMVE uses the disks directly. |
| **TrueNAS SCALE** | Closed NAS on its own platform | Less room to change the system and more limited container management. OMVE uses standard Docker Compose on Debian. |
| **Unraid** | Paid NAS with independent disks | No ZFS by default and no real disk pooling. OMVE is free and open source, with ZFS as its base. |

OMVE does not replace OpenMediaVault: it installs, configures and extends it with OMV's own
tools, so everything is still managed from its web UI.

> Status (0.18, NOT stable yet): every block was tested end to end in a virtual machine, but the
> latest changes are not fully verified and a rework is planned. Do not use it on a real server yet.
> The `omve` command's messages are in English; SpyTower speaks 6 languages.

## Before you start (by hand)
1. Install OMV 8 from the official ISO on the system disk (a USB stick, SSD or NVMe), **with the
   data disks disconnected** (the installer wipes the disk you choose).
2. That's it: OMVE updates the system and installs omv-extras, the Proxmox kernel and everything
   else.

## Usage
Copy the OMVE folder to the server (for example to `/root/omve`) and your profile (a `.yaml`
file; start from a copy of `profiles/profile.yaml`). As root:

```
/root/omve/omve status  --profile /root/server.yaml   # check, without changing anything
/root/omve/omve install --profile /root/server.yaml   # stage 1: reboots when done
/root/omve/omve install                             # stage 2: blocks 2 to 9 (remembers the profile)
/root/omve/omve storage --dry-run                   # see what block 3 would do, touching nothing
/root/omve/omve storage                             # run block 3 again on its own
/root/omve/omve health                              # run block 6 again on its own
/root/omve/omve backup --now                        # run block 9 again and the nightly job now
```

Options: `--profile PROFILE`, `--reboot` (reboots by itself only when needed), `--yes` (answers
"yes"; never to the SSH key question or to wiping disks), `--confirm-ssh-keys` (when you already
log in with a key: turns off SSH passwords), `--dry-run` (`storage`), `--now`
(`backup`: also run the nightly job at once).

It is safe to run again: every step checks first and only changes what is missing.

### The profile
- `profiles/profile.yaml` has **every** option, each with its value and a comment. Copy it
  outside OMVE and edit your copy: OMVE reads only that file (no hidden defaults), so what you
  see is exactly what you get.
- Before changing anything, OMVE **checks the whole profile** (names, paths, numbers,
  permissions) and, if something is wrong, tells you what and changes nothing. A missing key, an
  unknown or misspelt key is an error too, naming the key (when OMVE gains an option, the check
  tells you which line to copy from the template).
- Only you should be able to modify it: the profile, its folder and `keys/` must not be writable
  by group or others (`chmod go-w`). If it holds passwords, `chmod 600` the profile.
- Administrator SSH keys: `admin.ssh_keys` or `keys/*.pub` files next to the profile.
- Passwords (at least 10 characters): in the profile (0600), in `/root/omve.secrets` (root, 0600)
  or it asks you for them.

Log of everything it does: `/var/log/omve/omve.log` (only root can read it).

## What each block does
**1 · Base system** (stage 1, reboot, stage 2)
- Checks the machine is suitable: root, 64-bit Debian 13, OMV 8, virtualization enabled (only with
  `virtualization.enabled: true`), access
  to the repositories.
- Updates the system, installs omv-extras (its official installer) and the Proxmox kernel;
  after the reboot it removes the Debian kernels.
- ZFS built into the kernel (nothing to compile), ZFS ARC cache limited to half the RAM, ZRAM
  (compressed swap in RAM), tools and packages for your CPU/GPU.
- Care for the system disk, whatever it is (USB stick, SSD, NVMe or even a hard disk, which can
  then stay stopped longer): writecache, no swap on it (ZRAM instead), `noatime`, a capped
  journal and the removable EFI path (a copy of the disk boots on any machine).
  `system: {care: false}` leaves the disk as OMV installed it.

**2 · Identity and access**
- Your administrator (`sysadmin` by default): SSH with a key only, `sudo` with a password, OMV web
  UI; kept out of the docker and libvirt groups (they are equivalent to root).
- An account just for Samba (`smbuser` by default) and one locked account per service (`omve-*`),
  with IDs by area: 20xx cloud and network, 21xx media (group `omve-media`), 22xx virtualization.
- Locks the web UI's `admin` user; SSH without root, without X11, without port forwarding and
  only for the `_ssh` group. Before removing password logins it asks you to prove you can log in
  with your key.
- Against brute force: 3 wrong passwords in the OMV web UI or in Samba lock that account for
  5 minutes, then it unlocks by itself (stock OMV locked it forever). It does not affect SSH with
  a key or `sudo`, so you can always get in to fix it.
- System summary (Hardware / Software) when you log in over SSH, with the OMVE logo in colour
  the OMV version with its name and the OMVE version (e.g. 8.7.1-1 (Synchrony) - OMVE 0.18.0);
  the disks line lists the system disk, every ZFS pool with its state and the array with
  OK, WARNING (parity not synced for 2 days, or held back) or ERROR (a disk missing, the
  last sync failed or 7 days without one). Language: `language` in the
  profile (es, en, pt, fr, de, it); `auto` uses the server's and, if it is not in the list,
  English.

**3 · Storage** (from the profile's `pools:` and `datasets:`)
- Checks, imports or creates the pools. Creates them only with the disks you list by ID, never
  if they are in use. To **rebuild** an old pool: `import: false` + `wipe: true` in the profile,
  and type the pool's name when asked (without a terminal it wipes nothing).
- Pool types (`create:`): one disk or several added together (`stripe`), mirror (`mirror`),
  RAID-Z (`raidz1`, `raidz2`, `raidz3`) and combinations, for example two mirrors joined (like
  RAID 10). That covers almost every home server. The extras added on top of a pool (cache SSD,
  log, `special`, spare disks) are left out on purpose: for storing films and series they add
  nothing. If you ever want them, add them by hand with `zpool add`.
- lz4 compression, no atime, POSIX ACLs and block cloning on every pool; the template uses
  zstd on the Docker datasets (many small text files) and lz4 with a small record size for databases.
- Datasets with their properties, folders, owner, permissions and inherited ACL; registers them
  in OMV and creates the shared folders and Samba shares. It never deletes or moves data.
- Optional **array mode** for the hard disks (`array:` in the profile, instead of a ZFS pool of
  hard disks): each disk gets its own XFS, so a dead disk loses only its own files and only one
  disk spins up to watch a film; MergerFS (OMV plugin) shows them as one folder at
  `/mnt/<name>`, and SnapRAID (OMV plugin) keeps parity on 1 or 2 disks, each at least as big as
  the biggest data disk. A new folder goes to the disk with most free space and its files stay
  on that disk. To grow it, add a disk to `array.data` and run `omve storage`: it is formatted
  and added, nothing is moved. The SSD/NVMe pool stays ZFS (it also keeps a SnapRAID content
  file). Parity is synced every night after the backups (Block 9).
  Known bug: mergerfs 2.41–2.42.0 hangs (100 % CPU, the folder stops answering until a reboot)
  with the `msp*` create policies (`mspmfs`...) once every data disk has less than `min_free`
  left ([mergerfs #1686](https://github.com/trapexit/mergerfs/issues/1686), fixed after 2.42.0).
  The default `epmfs` is not affected; with `mspmfs`, add a disk before they all fill up.

**4 · Docker**
- Compose plugin; images and containers on the `use: docker-data` dataset, the Compose folder on
  `use: compose`. Each stack folder (a dataset right under it) is the plugin's: it sets its owner
  and mode (root, 700 by default) and OMVE leaves it alone; a dataset `owner` there only applies
  to its `folders` (e.g. `data` for a container that runs as its own user). Leave "Docker
  storage" empty in the plugin's settings: OMVE writes daemon.json. Hardened Docker (no new privileges, rotated logs, containers isolated from each
  other), always starting after the pools are mounted. At power-off Docker stops the containers
  cleanly (30 s each at most; databases close properly) and brings them back at boot.
- You create the containers in the web UI (*Services → Compose → Files*); `stacks/` has hardened
  templates. Declare a dataset per service in your profile first.

**5 · Virtualization**
- KVM plugin; the `use: vms` dataset as the store for the VMs' disks (you create the VMs in the
  web UI).
- When the server shuts down, each VM gets 60 s to power off (`virtualization.shutdown_timeout`);
  Debian waited 5 minutes for every VM that did not respond.

Blocks 4, 5 and 7 can be turned off in the profile (`docker: {enabled: false}`, etc.).

**6 · Health and backups** (`omve health` runs only this block again)
- SMART on every disk without waking sleeping ones (short test weekly, long test monthly).
- Monthly scrub of every pool and snapshots following each dataset's `snapshots:`.
- The hard disks of pools and of array spin down after 20 min idle (`spindown_minutes` on the
  pool, else `disks.spindown_minutes`; 0 = never; SSDs never; fast pools get TRIM: autotrim). If the disk supports APM it is set in OMV (Storage → Disks); otherwise with
  hd-idle.
- Weekly image of the system disk on the `use: backup` dataset (must be `mode: "0700"`: it
  holds the whole system) and a warning if OMV's e-mail is off.

**7 · SpyTower, the dashboard**
<p>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo/spytower-banner-dark.png">
    <img src="assets/logo/spytower-banner.png" alt="SpyTower — watch your server" width="330">
  </picture>
</p>

- Own plugin `openmediavault-omve`: the **SpyTower** page (`http://server/spytower/`, with your
  OMV session) showing the state of the server, containers, virtual machines and storage, plus
  2 cards for the OMV dashboard (SpyTower · Status and SpyTower · Containers).
- Each section (containers, virtual machines, storage) has an "Open in OMV ↗" link that goes
  straight to that OMV page, always in the same OMV tab.
- Refreshes itself every 5 s; in the header (↻) you can pick 2, 3, 5, 10 or 30 s or "Pause"
  (just for that tab, while it is open). The header also shows the OMV, OMVE and kernel versions,
  ⏻ uptime and ⟳ the time of the last refresh (⏸ when paused); on a phone these two get their own
  row.
- **Own login**: if you are not logged in, SpyTower asks for your user name and password (the same
  as the OMV web UI, with its lockout after 3 failures; administrators only), with an eye button to
  see the password you typed. "Log out" button.
- **Live tiles** (they change with every refresh):
  - **CPU │ GPU │ Temp**: CPU use, integrated graphics use (if any) and the chip's temperature.
  - **Dedicated GPU │ Temp** (only if there is one): the busiest one; with several, hover to see
    them all. If it is handed over to a virtual machine (passthrough), it shows "in VM" in grey.
  - **RAM │ ZRAM │ ARC**: RAM without the ZFS cache, ZRAM (compressed swap) and ARC (the ZFS
    cache, which frees itself when needed; no colours, it is never a problem).
  - **▲ Upload │ ▼ Download**: network traffic right now.
- **History** for the last hour, 24 hours or 7 days: CPU use and network use (upload up,
  download down). These are the statistics OMV already keeps: no extra load.
- System updates and a pending reboot show up as a **yellow notice**; the updates one has an
  "Update in OMV ↗" link.
- **Languages**: Spanish, English, Portuguese, French, German and Italian. The page uses the
  language set in the OMV web UI; the e-mails and the OMV dashboard cards use the profile's
  (`language`). To add a language, just translate a copy of `plugin/.../www/lang/en.json`.
- **System disk** card at the end of the Overview: the disk OMV boots from (model, size, serial
  number, `/dev` path) and its weekly image (Block 6): where it goes, the last one, how many are
  kept and, before the first, when it will be made. Red when the last image failed or the newest
  is more than 9 days old; yellow when no image is set up.
- Three views: **Overview** (everything at a glance), **Events** (below) and **Disks**, in up to
  three groups (each only when there is something in it): **ZFS** (each pool with its state, its
  disks grouped by mirror with the ZFS errors (read / write / checksum) and SMART health (status,
  temperature, bad sectors, hours, whether it is asleep), and its last scrub or resilver at the
  end; if a pool has problems, the original ZFS message can be expanded and stays open when the
  page refreshes), **Arrays** (the hard disks: data or parity, space used, SMART, then the last
  parity sync, last comparison and weekly scrub) and **Other disks**. Each tool keeps its own state
  words. Parts that are not installed (Docker, virtual machines, array, backups) do not show
  up at all, and every view fits on a phone. With backups, the Overview ends with a card after the system disk: the last good backup,
  how many are kept, the space they use, the database dumps and the monthly check. Reading never
  wakes a sleeping disk.
- Backup and parity alerts: backup failed or none good for 2 days, a database not dumped, the
  check failed (red); parity sync held back after many deletions (yellow), not synced for 2 days
  (yellow) or 7 days (red), sync or scrub failed, a array disk missing or not mounted (red).
- Disk alerts: pool degraded or faulted (naming the disk), disk with ZFS errors, damaged files,
  failing SMART, pending or uncorrectable sectors (red); growing reallocated sectors or cable
  errors, high temperature, scrub with errors (yellow).
- SMART is read every 30 minutes in the background **without waking sleeping disks** (for those
  the last reading is shown). At the bottom of "Disks", a button opens OMV's SMART page.
- Opens in a new tab from **SpyTower** in OMV's left menu or from the "Status" box of its card.
  To show the cards: Dashboard → settings icon → tick them.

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
system already logs from where it stopped last time. Events are kept on a dataset marked
`use: events` in the profile (an SSD pool is best; `owner: {mode: "0700"}`), one file per month,
for `events.keep_months` months (12 by default). If that pool is missing they wait on the system
disk and move there when it is back. OMVE also turns on Samba's log of failed logins, which OMV
leaves off.

### E-mail alerts
If a serious (red) problem appears, the server sends you an e-mail, reminds you every 12 h while
it lasts and tells you when it is solved. To turn it on, in the profile:

```yaml
mail:
  to: you@gmail.com
  password: "abcd efgh ijkl mnop"   # Google app password, not your normal one
```

With Gmail that is all you need (create it at myaccount.google.com/apppasswords). For another
provider add `server`, `port`, `tls` and, if the user name is not the address, `user`; with `cc`
it also goes to a second address. The password can live in `/root/omve.secrets`
(`OMVE_MAIL_PASSWORD=...`) instead of the profile. OMVE configures it in OMV and, when something
changes, sends you a test e-mail. Without `mail:` in the profile, set it up by hand in *System →
Notification*.
The reminder interval is changed in `/etc/default/omve-alert`.

### Container image updates
Every day it checks for new versions. Services with the label `omve.update: "auto"` update
themselves every 14 days (`/etc/default/omve-update`), with a ZFS snapshot first and a check that
they come back healthy within 10 minutes. If not, OMVE puts them back by itself: it stops them,
rolls their own dataset back to that snapshot (data included), starts the previous images again
and tells you by e-mail (yellow notice). A service without a dataset of its own gets only its
previous images back. If even that fails, the notice is red and the e-mail gives the manual
steps. The rest only show
up as a yellow notice in SpyTower and you update them yourself from Compose.

**8 · (removed)** There is no second system disk any more (removed 2026-12-08: one more moving
part for little gain at home). If the system disk dies: a new disk, OMV from the ISO, `omve
install` with the same profile, and the stacks again; all data lives on the pools. The weekly
image of the system disk (Block 6) is the faster way back: restore it from a live USB stick.

**9 · Backups and the nightly job** (`backup:` and `nightly:`; `omve backup [--now]`)
- Every night at `nightly.time` (01:30), in this order: database dumps (containers labelled
  `omve.backup.db`, see stacks/README.md) → one ZFS snapshot of the fast pools → an encrypted,
  versioned backup (BorgBackup) of that snapshot → old copies pruned (7 daily, 4 weekly, 6 monthly)
  → with array: parity sync and, once a week, a parity scrub → once a month a full check of the
  backups. One step failing does not stop the next ones; SpyTower shows the result.
- What is copied: every dataset of the fast pools except Docker's engine (`use: docker-data`), VM
  disks (`use: vms`) and datasets with `backup: false` (and their children), plus
  `backup.exclude`. The hard disks themselves are not copied (SnapRAID or the ZFS pool protect them
  from a dead disk; media can be obtained again).
- Where: `<use: backup folder>/borg` on the hard disks (with array, on the first data disk, next
  to the weekly system image). Encrypted: the passphrase comes from `backup.passphrase`, or
  `OMVE_BACKUP_PASSPHRASE` in /root/omve.secrets; if there is none OMVE creates one there. **Keep
  it in your password manager: without it the backups cannot be read.**
- Parity (array): if more than `array.delete_threshold` (50) files were deleted since the last
  sync, the sync is held back and you get an e-mail: if you deleted them on purpose, sync in OMV
  (Services → SnapRAID → Sync); if not, bring them back with `snapraid -c /etc/snapraid/<name>.conf
  fix -m` (missing files only) before the next night. Files Borg removes from its own repository do
  not count.

Restoring (the backups are also in OMV: Services → Borg Backup, repository `omve`, where you can
list, mount or extract archives):
```
export BORG_PASSCOMMAND="cat /etc/omve/backup.pass"
R=$(jq -r .backup.repo /etc/omve/nightly.json)
borg list $R                                        # archives, one per night: omve-<date>
mkdir /root/restore && cd /root/restore
borg extract $R::omve-2026-12-07T01:30:00 flash/docker/myapp/config.yml   # one file
borg extract $R::omve-2026-12-07T01:30:00 flash/docker/myapp              # a whole folder
```
Paths start with the dataset (`flash/docker/...`). Databases: the dumps are in
`<pool>/.omve-dumps/` inside every archive. A PostgreSQL dump goes into a fresh database
container with `docker exec -i <container> psql -U <user> -d postgres < <name>.sql`; MariaDB with
`docker exec -i <container> mariadb -uroot -p < <name>.sql`; an SQLite copy just replaces the
file (with the container stopped).

## Security: what OMVE does and what is up to you
What it takes care of:
- Nobody logs in over SSH as root or with a password (once you confirm your key); `sudo` asks for
  a password; the docker group is empty (Docker only through `sudo`).
- Each service has its own locked account and its folders; Samba only with its own account.
- 3 failed passwords in the web UI or in Samba lock the account for 5 minutes.
- The profile is checked before use and cannot be writable by others; passwords are never
  written to the log, which only root can read.
- The SpyTower page only shows data with an OMV administrator session.

What you must look after:
- Whoever administers the OMV web UI can do anything (including creating containers): use a
  strong password and do not expose the web UI to the Internet. On the router, open only the VPN
  (WireGuard).
- The ports your containers publish are open on your local network.
- The weekly system image is not encrypted: keep it only on the backup dataset (0700).
- omv-extras is installed with its official installer downloaded from GitHub (its sha256
  fingerprint goes into the log).
- System updates are not automatic: SpyTower shows a yellow notice when there are some.

## For developers
Layout, rules and how to test: `AGENTS.md`.
- Plugin: block 7 builds and installs it by itself. To get the package on its own,
  `tools/build-plugin.sh` creates `dist/openmediavault-omve_<version>_all.deb`.
- Logos in `assets/logo/` (SVG and PNG, light and dark banners): `omve*` is OMVE's (header of
  this README) and `spytower*` is the SpyTower page's. `tools/render-logo.py` re-renders the PNGs.
