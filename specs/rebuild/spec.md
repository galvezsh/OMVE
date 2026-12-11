# OMVE rebuild — requirements
Status: approved (owner, 2026-12-09)

## Goal
One command turns a freshly installed OpenMediaVault 8 into the home server described by a short
profile (NAS + Docker + VMs on ZFS, optional hard-disk array), and keeps it that way. Rebuilt from
scratch because 0.18 failed in full VM runs on outside races and silent errors: the rebuild puts
**stability** (survives races, re-runs safely, fails loudly) and **safety** (never loses data,
secure by default) before features. Lessons: `CONTEXT.md` "READ FIRST" and the private rebuild notes.

## Users
- The owner: rebuilds the home server from scratch, then grows it (more disks, more apps).
- Other people: same tool on their own hardware (other disk layouts, ZFS-only or array).

## User stories
- As the owner, I want to describe my server in a few short files, so that I understand every line.
- As the owner, I want to see what OMVE will change before it changes it, so that nothing surprises me.
- As the owner, I want to run OMVE again at any time without harm, so that a failed or interrupted
  run is fixed by running it again.
- As the owner, I want my data disks never formatted unless I type their name, so that a mistake in
  the profile cannot erase my films.
- As the owner, I want Docker under my control (official Docker, my own config), so that no plugin
  rewrites it or places data on the system disk.
- As another user, I want ZFS-only or array storage, so that it fits CMR or SMR disks.

## Acceptance criteria
Profile
- AC1: The profile is a folder of short files (machine, storage, apps, keys, secrets); every value
  is validated before any change; an error names the file, the key and a stable error code.
- AC2: Secrets live only in one 0600 file; OMVE stops if it or the profile folder is
  group/other-writable. No secret ever appears in logs, `ps`, the journal or command output.
- AC3: `omve profile` prints the full effective profile (defaults included): nothing is hidden.
Running
- AC4: `omve check` (preflight) and `omve plan` change nothing; `plan` lists every change `apply` would make.
- AC5: `omve apply` runs the blocks in a fixed order; each step checks, changes only what differs,
  then verifies the result on the system (not only the exit code). A re-run reports 0 changes.
- AC6: Before every package or OMV step, OMVE waits until the system is idle (no apt/dpkg/
  unattended-upgrades, OMV's boot salt run finished, omv-engined and monit answering); a known
  transient failure is retried with backoff; anything else stops the run with a clear message.
- AC7: An interrupted run (power cut, Ctrl-C, reboot for the kernel) continues from where it was
  with `omve apply`.
- AC8: Static checks fail the build on any undefined name; tests check error codes, not message text.
Base and access
- AC9: omv-extras, the Proxmox kernel (OMV's way for ZFS), ZFS, tools, microcode, memory limits
  (ARC, ZRAM) and system-disk care are set; the needed reboot is asked or done with `--reboot`.
- AC10: Admin, Samba user, media group and service accounts exist with fixed IDs; SSH becomes
  key-only (root off) only after the owner confirms a key login works; mail alerts are sent.
Storage
- AC11: The fast tier (SSD/NVMe) is always a ZFS pool; the hard-disk tier is a ZFS pool, an array
  (one XFS per disk + MergerFS + SnapRAID through OMV's plugins) or nothing.
- AC12: Existing pools/disks recognised by name or label are reused, never reformatted (a file's
  checksum is equal after a reinstall); wiping happens only after typing the pool/array name.
- AC13: Adding a disk (array) or a vdev (ZFS) and running `omve apply` grows the storage without
  touching existing data.
- AC14: Folders, owners, shares, Samba, snapshots and disk standby are set as the profile says,
  through OMV (visible in its web UI).
- AC15: Nothing is ever written under a mountpoint whose disk is missing (no data on the system disk).
Docker and apps
- AC16: Docker comes from Docker's official apt repository (signed key checked), with OMVE's own
  hardened daemon.json (images and containers always on the system disk, /var/lib/docker),
  AppArmor + seccomp active, and starts only after the storage it needs is mounted.
- AC17: Each app of the profile is deployed with Docker Compose from its folder, under its own
  locked account; its bind folders exist beforehand with the app's owner; its .env is root 0600 and
  its secret files only reachable by root on the host (folder 0700, files 0444 so the container
  accounts can read them); a security lint refuses dangerous options (docker.sock, privileged, host
  namespaces, undeclared devices, dangerous capabilities, unconfined profiles).
- AC18: Containers can be seen (state, health, updates) in the web through SpyTower; `omve apps`
  starts, stops, updates (snapshot first, rollback if unhealthy) and lists them.
Rest
- AC19: VMs (KVM through OMV's plugin) are optional; off = nothing of KVM installed.
- AC20: SMART tests (data disks and the system disk, wear shown in SpyTower), scrubs, the weekly
  system-disk image (without Docker images) and alerts are set; SpyTower is installed.
- AC20b: writecache is on or off as the profile says (default off).
- AC23 (0.20): a system disk on USB is refused (E-PREFLIGHT-USB) unless `--allow-usb-system-disk`
  is given for that run; everything that is not data (OMVE state, events, Borg cache, Docker,
  one SnapRAID content copy) lives on the system disk, and the nightly Borg copies the system state.
- AC24 (0.20): the storage map (/etc/omve/storage-map.json) says where each thing should be and
  how it is protected; `omve apply` stops on a thing in the wrong place (E-MAP-PLACE), `omve plan`
  warns, the nightly job and SpyTower check it (a wrong place is red and mailed), `omve status`
  shows it.
- AC21b: The profile chooses where backups go (hard-disk tier; with an array, which data disk);
  OMVE warns when the place is too small and refuses a backup of the fast pool onto itself.
- AC21: Nightly job in this order: database dumps, ZFS snapshot, encrypted Borg backup, prune,
  SnapRAID sync/scrub; its result is shown in SpyTower and mailed on failure.
Tests
- AC22: Every block has a VM test from the previous block's snapshot (minutes, not 40); the full
  run passes on every layout of the test matrix, with injected races (apt running, monit reloading).

## Out of scope
- Migrating data from the old server (done by hand by the owner).
- Cache/log/special/spare ZFS vdevs (added later with `zpool add`).
- Compatibility with 0.18 profiles or installs (a one-off converter for the owner's profile only).
- OMV's Compose plugin (replaced by OMVE's own Docker setup).

## Decisions (owner, 2026-12-09)
- D1: Python 3 for the installer and the nightly job (SpyTower plugin stays as it is).
- D2: Profile = folder with server.yaml, storage.yaml, apps/, keys/, secrets.env; optional keys
  with defaults, all shown by `omve profile` (replaces "every key mandatory"). Details: profile.md.
- D3: Fixed places decided by OMVE (Docker data, apps, VMs, OMVE data, backups); no `use:` keys.
- D4: MergerFS and SnapRAID stay under OMV's plugins (visible in the web UI).
- D5: Docker from Docker's official repository, configured by OMVE; containers seen in SpyTower,
  managed with `omve apps`; no Portainer/Dockge. One folder per app with its compose.yaml
  (`compose.yaml` is Docker's preferred name; checked in Docker's docs).
- D6: No firewall for now (home LAN behind the router; only the VPN port is open).
- D7: Every test layout runs in the VM: the owner's (fast mirror + array), ZFS hard disks, fast only.
- D8: Docker images and containers on the system SSD (ext4, re-downloadable, excluded from the
  system image); app data stays on the fast pool. (0.20: always /var/lib/docker; the profile key
  `docker:` was removed.)
- D9: writecache stays available but switchable (`system.writecache: true | false`, 0.20); the
  owner turns it off (SSD, no UPS: logs must survive power cuts). System-disk SMART watched.
- D10: Docker security additions: compose security lint, AppArmor/seccomp check, secret files.
- D11: One locked account per app kept (no password exists for them); every password only in secrets.env.
- D12: `backups:` in storage.yaml chooses the place (array: which data disk); the whole fast pool
  is backed up compressed every night (Borg zstd + dedup).
- D13 (owner, 2026-12-10): OMVE is meant for a freshly installed OMV with CLEAN data disks: data
  is copied off beforehand, OMVE creates empty pools/array, the owner copies the data back in.
  Reusing disks/pools (import, recognised labels) stays supported for reinstalls and disaster
  recovery, but is not the recommended first install. After the first install set `wipe: false`
  again (a reinstall then imports, never erases).
- D14 (owner, 2026-12-11; 0.20, change-system-disk.md): no USB system disk; everything that is
  not data on the system SSD (Docker, events, Borg cache, OMVE state, one SnapRAID content copy);
  DB dumps stay on the fast pool; the nightly Borg also copies /etc/omve, /var/lib/omve,
  /etc/openmediavault; a worn system SSD is replaced by an offline dd clone (README); storage map.
