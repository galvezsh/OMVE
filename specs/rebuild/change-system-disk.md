# Change request: no USB system disk; OMVE's own files on the system disk
Status: APPROVED (owner, 2026-12-11, second session): points 2-4 confirmed as recommended. The
section "Approved design" at the END is the reference for coding (tasks.md, phase F11); the
sections before it are the history of the request.

## Owner decisions 2026-12-11
- USB system disks are FORBIDDEN for everyone (preflight Fatal `E-PREFLIGHT-USB`). Bypass only by
  a CLI flag on every run, `omve apply --allow-usb-system-disk` (loud warning, "not recommended";
  never in the profile, never implied by --yes).
- The system SSD is the third pillar (with flash and the hdd tier): system, OMVE's own state,
  events, caches, Docker images/containers — everything that should not take room on the pools;
  watched by SMART/wear and kept by the weekly system image.
- App folders stay on the fast pool, compose files included (small; keeps each app's structure in
  one place; no moving files between disks).

## Why
A USB stick has no SMART: its wear cannot be watched. With an SSD/HDD system disk (SMART + wear
in SpyTower) everything that is not user data can live there, covered by the weekly system image.
Pools keep only data: app folders/datasets (compose.yaml, .env, secrets, app data), VM disks,
shares, backups.

## Inventory today (2026-12-11, code at 710ebfb)
On the fast pool `F` (mountpoint `<F>`):
| What | Where | Code | Move? |
|---|---|---|---|
| App folders + datasets (compose, .env, secrets, data) | `<F>/apps/<app>` | storage.places, apps.app_dir | stay (data) |
| Docker images/containers (`docker.data_root: fast`) | `<F>/docker` | storage.places, docker.data_root | option goes away: always system |
| VM disks | `<F>/vms` | vms.pool_dir | stay (data) |
| SpyTower events history | `<F>/omve/events` | dashboard.events_dir, events.conf | → `/var/lib/omve/events` |
| Nightly DB dumps | `<F>/omve/dumps` | backup.nightly_conf | open point 2 |
| Borg cache | `<F>/omve/cache/borg` | backup.nightly_conf | → `/var/cache/omve/borg` |
| SnapRAID content copy (array) | drive `<name>-content` on F's mount entry | array.wanted_drives | → system disk folder (open point 3) |
| Backups share when there is no hdd tier | `<F>/backups` | storage.places | stay |
On the hdd tier: the `backups` share (system image + Borg repo) — stays (must not be on the system disk).
Already on the system disk: /etc/omve/*, /var/lib/omve/* (state, nightly status, alerts, events
spool, parity state), /var/log/omve, /usr/local/lib/omve, Docker with `data_root: system`.

## Bug found (fix with this change)
`omve-events` (plugin, 0.18 design) treats the events folder as usable only when it is a
mountpoint (`store_ok`: `os.path.ismount`). In 0.19 it is a plain folder inside `F/omve`, so the
events always go to the 4 MB spool `/var/lib/omve/events.spool.jsonl` and SpyTower always shows
"ev_store_spool" (events folder not available). Moving events to `/var/lib/omve/events` (root fs)
and accepting a plain folder on the root filesystem fixes it; the spool logic can go.

## Proposed changes
1. Preflight: system disk on USB → Fatal `E-PREFLIGHT-USB` (replaces E-PREFLIGHT-DOCKERUSB);
   `--allow-usb-system-disk` turns it into a warning for that run.
2. `docker.data_root` removed (always the system disk, /var/lib/docker; excluded from the image).
3. `system.writecache`: `auto` loses its meaning (it meant "on only for USB") → `true|false`,
   default false.
4. Events → `/var/lib/omve/events` (0700 root); events.conf DIR there; omve-events store_ok =
   folder exists and is writable; plugin version bump.
5. Borg cache → `/var/cache/omve/borg` (excluded from the system image like Docker).
6. SnapRAID content copy: on the system disk instead of F (a content drive on OMV's hidden mount
   entry for `/`), or drop the extra copy (data disks hold one each): open point 3.
7. Nightly Borg also backs up the small system-disk state (/etc/omve, /var/lib/omve minus the
   spool) so events/state survive with 1-day RPO, not 1 week (open point 4).
8. Test VM rebuilt like the owner's server (section below); fixtures: drop
   `docker: {data_root: fast}`.
9. Docs: README ("SSD, NVMe or a USB stick" → no USB), spec D8/D9/AC16/AC20b, profile.md,
   blocks 1, 3, 5, 6, 7.

## Open points (owner)
1. ANSWERED 2026-12-11: yes, for everyone, with the `--allow-usb-system-disk` bypass.
2. DB dumps: keep on `F/omve/dumps` (they are copies of app data; Borg reads them from the
   fast-pool snapshot) — recommended — or move to the system disk and add them to Borg by path?
3. SnapRAID content copy on the system disk, or no extra copy (one per data disk is enough)?
   Note: OMV already has a mount entry for `/` (hidden), so a SnapRAID content drive can point at
   it (content file `/snapraid.content`). Recommended: that (one copy off the array, on the SSD).
4. Add the system-disk state to the nightly Borg backup (recommended, a few MB)?

## Test VM rebuild (owner 2026-12-11: "like my server")
Target `omve-test`: NO USB disks at all; system disk = 120 GB virtual SATA SSD (rotation_rate 1,
model like the Crucial BX500, serial fake); 6 WD 4 TB-like SATA HDDs (the 4 of private.env, the owner's
serials, + 2 new ones with model WDC WD40EFAX-68JH4N1 and fake serials,
e.g. WD-TESTEXTRA1/2, also in private.env); 4 NVMe (2 for `flash` + 2 to grow it with a second
mirror). All thin qcow2 in ~/VMs/OMVE-test/.
How (recommended, no installer needed): power off; `qemu-img convert` the current system disk
(usb1, OMV 8.8.3 of omv8-clean) into a new 120G qcow2, grow the root partition
(`virt-resize --expand` or growpart inside), attach it as SATA (bus sata, rotation_rate 1),
remove usb1/usb2, add the 2 extra HDDs; boot, check OMV, take the new `omv8-clean`. Fallback:
install OMV 8 from the ISO on the new disk. Old snapshots (omv8-clean, b1…b9, deraid-limpio,
limpio-sin-extras, completo-v013, omve-1.0-final) belong to the old disk set: delete them only with
the owner's OK. The domain XML lives in /etc/libvirt (outside $HOME): show the owner the virsh
commands first.
Tests on it (after the code change): (a) full run with the owner's copy (flash mirror N1+N2,
vault 4 WD — roles: open point 5); (b) GROW flash: add `{mirror: [N3, N4]}` to fast.vdevs →
`omve apply` asks the typed name, `zpool add`, data checksums equal before/after; (c) EXTEND
vault: add the 2 extra WD to hdd.data → formatted, MergerFS branch live, SnapRAID drives added,
checksums of existing files equal; (d) reboot → 0 changes; (e) L2/L3 fixtures on the new VM.

5. ANSWERED 2026-12-11: vault = 3 data + 1 parity now; later maybe 5 + 1 or 4 + 2 (owner keeps a
   second, off-site copy of the media). Parity size does not grow with more data disks (it equals
   the biggest data disk); the risk of 5+1 is a second failure during a rebuild (SMR disks rebuild
   slowly) — SnapRAID then loses only the failed disks' files. Test also ADDING a 2nd parity disk
   (label <name>-p2, paritynum 2): not tested yet.

## Recommendations given to the owner 2026-12-11 (points 2-4; to confirm when coding starts)
2. DB dumps stay on flash (`F/omve/dumps`): they are app data, inside the snapshot Borg copies
   every night (versioned, on vault, under parity). On the SSD they would only be in the weekly image.
3. SnapRAID content: one copy on the system SSD (OMV's mount entry for `/`) instead of flash, plus
   one on every data disk (3+ copies; SnapRAID needs more copies than parity disks).
4. Yes: the nightly Borg also copies the system state: /etc/omve, /var/lib/omve (events, state,
   results) and OMV's config (/etc/openmediavault/config.xml) → 1-day loss at most, not 1 week.
New (owner wants to SEE where everything is and that OMVE controls it): a "storage map" in
`omve status` and a SpyTower card: each item (apps, Docker, VMs, events, dumps, Borg repo, system
image, SnapRAID content, OMVE state) → path, disk, protection (mirror / parity / snapshots / Borg
nightly / weekly image) and last good time; `omve apply` verifies each item is on the disk it
should be (wrong disk = error, never silent).


## Approved design (owner OK 2026-12-11, second session) — F11 codes exactly this
Owner answers: (2) DB dumps stay on flash; (3) SnapRAID content = one copy on the system SSD +
one per data disk; (4) the nightly Borg also copies the system state, so at most one day of it is
lost. Owner's plan for a worn system SSD: SMART warns → clone it to a new disk with `dd` (README
procedure, server off). No migration code anywhere (D13: installs start on clean disks; a 0.19
test server is reinstalled). Versions: OMVE 0.20.0, plugin 0.29.0.

A. USB system disk. Preflight check `system disk` (replaces `docker on USB`): transport of
   `disks.system_disk()` is `usb` → Problem `E-PREFLIGHT-USB` "system disk <dev> is on USB: not
   supported (no SMART, wears out); use an SSD/HDD (or --allow-usb-system-disk)". The flag
   `--allow-usb-system-disk` exists on `omve check`, `omve plan` and `omve apply`
   (`Flags.allow_usb_system_disk`); with it the check passes and prints `[WARN] system disk <dev>
   is on USB: allowed for this run by --allow-usb-system-disk (not recommended)`. Never in the
   profile, never implied by `--yes`. `E-PREFLIGHT-DOCKERUSB` is deleted.
B. Profile. `docker:` (server.yaml) removed from schema and model (`Docker`, `Server.docker`).
   A profile that still has it → `E-PROFILE-UNKNOWN` at key `docker` with the text "removed in
   0.20: Docker always keeps its data on the system disk (/var/lib/docker); delete this key".
   `system.writecache`: `true | false`, default `false`; the value `auto` → `E-PROFILE-VALUE`
   "auto was removed in 0.20: use false (recommended for an SSD) or true". Removed keys live in
   one table `REMOVED` in profile/schema.py (key path → text), checked in `_map` before the
   generic "unknown key" text.
C. Docker. data-root always `/var/lib/docker`; dataset `<F>/docker` never created; drop-in
   `RequiresMountsFor=<F>/apps`; backup skip list without `<F>/docker`; the code that removes an
   unused /var/lib/docker goes away.
D. Events. `DIR=/var/lib/omve/events` (0700 root:root) in /etc/omve/events.conf. omve-events
   `store_ok(d)` = `bool(d) and os.path.isdir(d) and os.access(d, os.W_OK)` (no ismount). The
   spool stays only as the fallback (no events.conf yet, folder missing). Lang texts
   `ev_store_spool` ("The events folder /var/lib/omve/events is missing: run omve apply.") and
   `ev_store_none` ("Events are not set up yet: run omve apply.") in the 6 languages.
E. Borg cache `/var/cache/omve/borg` (folder /var/cache/omve 0700 root, made by the backup
   block). nightly.json `backup.cache` = that path; `backup.exclude` loses `<pool>/omve/cache`.
F. System state in Borg. nightly.json `backup.system` = `["/etc/omve", "/var/lib/omve",
   "/etc/openmediavault"]` (fixed in the code, not in the profile; empty list when backup is
   off). Nightly.create(), inside the private namespace, after the snapshots: for each path that
   exists, `mkdir -p TREE/system<path>`, `mount --bind <path> TREE/system<path>`, then `mount -o
   remount,bind,ro TREE/system<path>`; a missing path or a failed mount = warning (rc 1, like an
   unmounted dataset). Borg paths: the pools + `system`. Extra exclude `pp:system/etc/omve/backup.pass`
   (the passphrase never goes inside the repo it opens). Restore of one piece:
   `borg extract <repo>::<archive> system/var/lib/omve/events` (README).
G. SnapRAID content. The content drive `<name>-content` uses OMV's mount entry whose `dir` is
   `/` instead of the fast pool's entry → content file `/snapraid.content` on the system SSD; data
   disks keep theirs. ONLY IF the experiment T11.2 proves it (entry exists, plugin accepts it,
   config line, sync and status work, a missing copy is tolerated); otherwise stop and ask the
   owner. SSD writes: about the content size per sync (well under 1 GB per night for the owner's
   array; the BX500 120 GB is rated 40 TBW): fine.
H. Weekly image (fsarchiver) excludes: /var/lib/docker, /var/lib/containerd, /var/cache/omve,
   /snapraid.content* (dd copies the whole disk: nothing can be excluded).
I. Storage map ("where is each thing, protected how, checked").
   - /etc/omve/storage-map.json (0600, written by the new LAST block `map`, from the profile):
     `{"version": 1, "items": [{"id", "paths": [{"path", "expect": "system|fast|hdd",
     "label": "<array disk label>"?}], "protection": [words]}]}`.
   - Items (only those that apply to the profile, in this order): system `/` (system; image) ·
     omve-state `/etc/omve`, `/var/lib/omve` (system; image, borg) · events
     `/var/lib/omve/events` (system; image, borg; features.dashboard) · docker `/var/lib/docker`
     (system; none; features.docker) · borg-cache `/var/cache/omve/borg` (system; none; backup
     on) · apps `<F>/apps` (fast; fast redundancy, borg) · dumps `<F>/omve/dumps` (fast; fast
     redundancy, borg; backup on) · vms `<F>/vms` (fast; fast redundancy; features.vms) ·
     folder:<path> per storage.folders (its tier; tier redundancy, + borg when on fast, backup on
     and the folder's backup is not false) · backups = the backups place (its tier; array:
     `label` = backups.disk's label) · borg-repo `repo(ctx)` (same; backup on) · system-image
     `<backups place>/omvbackup` (same) · snapraid-content `/snapraid.content` (system) +
     `<disk dir>/snapraid.content` per data disk (hdd + label) (array only).
     The words "borg" and "image" appear only when backup / the weekly image are on.
   - Protection words: `image`, `borg`, `mirror`, `raidz1`, `raidz2`, `raidz3`, `stripe` (from
     the tier's vdev types, unique, in order), `parity1` / `parity2` (array: number of parity
     disks), `none`.
   - Verify (one pure function, src/omve/storage_map.py, used by the map block, the nightly job
     and `omve status`): a path that does not exist → `absent`; else `findmnt -n -o SOURCE,FSTYPE
     -T <path>`: fstype zfs → `fast` if the pool (source before the first "/") is the fast pool,
     `hdd` if it is the hdd ZFS pool; fstype `fuse.mergerfs` → `hdd`; any other fstype → the
     source's parent disk: = system disk → `system`; LABEL matching `<hdd name>-(d|p)<n>` → `hdd`
     (+ that label); else `other:<source>`. State `ok` when found = expect (and the label matches
     when one is wanted), else `wrong`. Result file /var/lib/omve/storage-map.json (0600):
     `{"checked": <unix time>, "by": "apply|nightly", "items": [{"id", "path", "expect",
     "found", "label", "state"}]}`.
   - `omve apply`: any `wrong` → `E-MAP-PLACE` (Fatal) listing `<id>: <path> is on <found>,
     should be on <expect>`, hint "a pool or a disk is not mounted? fix it, then omve apply".
     `omve plan`: the same list as [WARN] lines, no error.
   - Nightly: last step `map` (verify + write the result file; any `wrong` = step warning).
   - `omve status`: one line per path: state, id, path, found (disk/pool name), protection words,
     and the last good time of borg/parity (from /var/lib/omve/nightly.json) and of the image
     (newest `backup-omv-*` set in `<backups place>/omvbackup`). Missing map file → "run omve apply".
   - SpyTower: RPC `getStorageMap` (admin) = both files + the last good times (image from
     sysDisk(), borg/parity from nightly.json, same keys the Backup card uses); a card "storage
     map" at the end of the Discos tab (rows stack at 390 px); every `wrong` item = a RED issue
     `map:<id>` in getServer/getAlerts (so omve-alert mails it).
J. Test VM like the owner's server: section "Test VM rebuild" above + task T11.1.

Owner answers 2026-12-11 (second session, closed):
- Q1 weekly image of the OWNER'S profile: `fsarchiver` (dd would store the whole 120 GB disk
  each time; only 10-15 GB are used). Only the private profile changes.
- Q2 yes, but simpler than a mail exception: the SYSTEM disk's own notes become RED (= mailed by
  omve-alert, which mails only red), because it has no mirror. K below.
K. SpyTower levels for the system disk only (pool disks keep yellow: they have a mirror or
   parity): `diskAssess($d, bool $system)`; with `$system`: SSD/NVMe wear >= 90 % → `bad` (text
   `n_sys_wear`: "near the end of its life ({p} %): clone it to a new disk soon (README,
   Replacing the system disk)"), reallocated sectors going up → `bad`. CRC errors (cable) and
   unsafe shutdowns (power cuts) stay yellow. The system disk = the smart.json entry whose `dev`
   equals `sysDisk()["main"]["dev"]`.
L. Two more SpyTower levels (owner OK 2026-12-11, after the full list of yellow/red notices):
   - Nightly backup finished with warnings (`nightly.json` backup `result == "warning"`, text in
     `backup.warning`, e.g. a dataset left out): today no notice at all → YELLOW issue
     `backup:warning`, text `i_backup_warning` "Last night's backup finished with warnings:
     {warning}" (Spanish: "La copia de anoche terminó con avisos: {warning}").
   - Parity sync held because many files were deleted (`bulk:<name>:sync-held`): yellow → RED
     (it needs the owner's decision, and new files stay unprotected meanwhile). Text unchanged.
