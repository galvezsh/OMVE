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

> Status: all 8 blocks are tested end to end in a virtual machine (including a fresh install).
> The `omve` command's own messages are in Spanish for now; SpyTower speaks 6 languages.

## Before you start (by hand)
1. Install OMV 8 from the official ISO on the system disk (a USB stick, SSD or NVMe), **with the
   data disks and the future mirror disk disconnected** (the installer wipes the disk you choose).
2. That's it: OMVE updates the system and installs omv-extras, the Proxmox kernel and everything
   else.

## Usage
Copy the OMVE folder to the server (for example to `/root/omve`) and your profile (a `.yaml`
file; start from `profiles/example.yaml`). As root:

```
/root/omve/omve status  --profile /root/server.yaml   # check, without changing anything
/root/omve/omve install --profile /root/server.yaml   # stage 1: reboots when done
/root/omve/omve install                             # stage 2: blocks 2 to 8 (remembers the profile)
/root/omve/omve storage --dry-run                   # see what block 3 would do, touching nothing
/root/omve/omve storage                             # run block 3 again on its own
/root/omve/omve health                              # run block 6 again on its own
/root/omve/omve system-mirror                       # run block 8 (system disk mirror) on its own
```

Options: `--profile PROFILE`, `--reboot` (reboots by itself only when needed), `--yes` (answers
"yes"; never to the SSH key question or to wiping disks), `--confirm-ssh-keys` (when you already
log in with a key: turns off SSH passwords), `--dry-run` (`storage` and `system-mirror`).

It is safe to run again: every step checks first and only changes what is missing.

### The profile
- `profiles/defaults.yaml` has **every** option with its default value. Your profile only holds
  what you want different, so it stays short and easy to review, and when OMVE is updated you get
  the new options without touching it (maps are merged, lists are replaced).
- `profiles/example.yaml` is a commented example profile. Keep yours outside OMVE.
- Before changing anything, OMVE **checks the whole profile** (names, paths, numbers,
  permissions) and, if something is wrong, tells you what and changes nothing.
- Only you should be able to modify it: the profile, its folder and `keys/` must not be writable
  by group or others (`chmod go-w`). If it holds passwords, `chmod 600` the profile.
- Administrator SSH keys: `admin.ssh_keys` or `keys/*.pub` files next to the profile.
- Passwords (at least 10 characters): in the profile (0600), in `/root/omve.secrets` (root, 0600)
  or it asks you for them.

Log of everything it does: `/var/log/omve/omve.log` (only root can read it).

## What each block does
**1 · Base system** (stage 1, reboot, stage 2)
- Checks the machine is suitable: root, 64-bit Debian 13, OMV 8, virtualization enabled, access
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
  and the OMV version with its name (e.g. 8.7.1-1 (Synchrony)). Language: `language` in the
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
- lz4 compression, no atime, POSIX ACLs and block cloning on every pool.
- Datasets with their properties, folders, owner, permissions and inherited ACL; registers them
  in OMV and creates the shared folders and Samba shares. It never deletes or moves data.

**4 · Docker**
- Compose plugin; images and containers on the `use: docker-data` dataset, the Compose folder on
  `use: compose`. Hardened Docker (no new privileges, rotated logs, containers isolated from each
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
- The pools' hard disks spin down after 20 min idle (`spindown_minutes` on the pool; 0 = never;
  SSDs never). If the disk supports APM it is set in OMV (Storage → Disks); otherwise with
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
  (just for that tab, while it is open). The header also shows the OMV and kernel versions,
  ⏻ uptime and ⟳ the time of the last refresh (⏸ when paused); on a phone these two get their own
  row.
- **Own login**: if you are not logged in, SpyTower asks for your user name and password (the same
  as the OMV web UI, with its lockout after 3 failures; administrators only). "Log out" button.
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
- **System disk** card at the end of the Overview: the main disk and its mirror (model, size,
  serial number and `/dev` path, to check the right stick is plugged in), how often it is copied,
  the last good copy, what changed and the check.
- Three views: **Overview** (everything at a glance), **Events** (below) and **Disks**: each pool with its state, the
  last scrub or resilver right after it, and its disks grouped by mirror, with the ZFS errors (read / write / checksum) and
  SMART health (status, temperature, bad sectors, hours, whether it is asleep). If a pool has
  problems, the original ZFS message can be expanded and stays open when the page refreshes.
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
  started, stopped or crashed, system disk mirror problems, alerts e-mailed.
- **Versions**: package upgrades (OMV, kernel...), container image changes and `omve` runs, to
  match a problem with the change that caused it.
- **Disks**: only changes (pool state, scrub and resilver); the detail stays in the Disks view.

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
they come back healthy; if not, you get an e-mail explaining how to roll back. The rest only show
up as a yellow notice in SpyTower and you update them yourself from Compose.

**8 · System disk mirror** (`omve system-mirror` runs only this block again)
- OMV boots from **one** disk: if it dies, the server does not boot until you reinstall. With
  `system.mirror.disk` (a second disk always plugged in, by its `/dev/disk/by-id/` name) OMVE
  keeps it as a **bootable copy** of the system: every hour by default (`every`: 15m to 24h),
  copying only what changed (little wear on a USB stick).
- The copy has its own identifiers, so both disks can stay plugged in; the computer's firmware
  boots from it when the main one fails (put both in the boot order). Tested by removing the main
  disk: the server boots from the mirror as if nothing happened.
- The first time the disk is erased: if it holds anything, OMVE shows its model, size and serial
  number and asks you to type the last 4 characters of the serial (in a terminal). A sync never
  formats anything, and never writes when the server is running **from** the mirror.
- After each copy it checks the mirror can boot on its own (its fstab, GRUB, kernels, EFI loader).
  SpyTower shows both disks and the last copy, and warns: no mirror (yellow, `warn: false` hides
  it), mirror unplugged (yellow), copy or check failed, no good copy for 3 intervals, or server
  booted from the mirror (red, with an e-mail).
- A smaller replacement disk works too: it only needs the space the system uses plus 2.5 GiB.
  Put the new disk's name in the profile and run `omve system-mirror`.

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
