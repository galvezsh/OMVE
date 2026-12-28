# Block: storage — array tier (hdd type: array) (F5)
Reference (0.18): `git show 8d6dc27:lib/array.sh` (all functions), `8d6dc27:lib/storage.sh`
(share_setup). Plugins: openmediavault-mergerfs (mergerfs 2.42.0 at 2026-12), openmediavault-snapraid.
Layout: one XFS per disk, label `<name>-dN` (data) / `<name>-pN` (parity); OMV mounts them at
/srv/dev-disk-by-uuid-<fsuuid>; MergerFS pool /srv/mergerfs/<name>; OMVE bind-mounts it at the
array mountpoint (e.g. /mnt/bulk); SnapRAID config /etc/snapraid/<name>.conf (`snapraid -c`).

| # | Step id | check (None when…) | apply | Notes |
|---|---|---|---|---|
| 1 | array.packages | openmediavault-mergerfs, openmediavault-snapraid, xfsprogs, gdisk installed | apt install | |
| 2 | array.disk:<byid> (data then parity, profile order) | `<byid>-part1` is XFS with label `^<name>-[dp][0-9]+$` of the right kind (d for data, p for parity) | prepare (below) | label of the wrong kind → Fatal E-ARRAY-ROLE (never relabel). Reused disks are NEVER formatted (AC12) |
| 2b | (prepare) | — | state missing → Fatal; busy → Fatal; data → wipe: true + typed `<name>` (one confirmation for all dirty disks, destructive Change); then on the /dev/sdX path (readlink -f): `wipefs -qa`, `sgdisk --zap-all`, `sgdisk -o -n 1:0:0 -t 1:8300 -c 1:<label> /dev/sdX`, `partprobe /dev/sdX`, `udevadm settle`, wait ≤ 20 s for `<byid>-part1`, `mkfs.xfs -f -q -L <label> <byid>-part1`, `udevadm settle` | label = next free N of that kind among existing labels. `sgdisk -q --new` once wrote no partition: use exactly this form |
| 3 | array.parity-size | every parity disk size (`blockdev --getsize64`) ≥ the biggest data disk | none: Fatal E-ARRAY-PARITY | check-only, runs before step 2 creates anything |
| 4 | array.mount:<label> | `conf.system.filesystem.mountpoint` has fsname `/dev/disk/by-uuid/<fsuuid>` | `FileSystemMgmt.setMountPoint {id: "/dev/disk/by-uuid/<fsuuid>"}` | then step 5 applies |
| 5 | array.apply-mounts | Config.isDirty false and every data/parity dir is a mountpoint | apply_changes | Fatal if OMV did not mount a disk |
| 6 | array.mergerfs | `conf.service.mergerfs.pool` entry <name> has paths ⊇ all data dirs, createpolicy, minfreespace+unit = min_free | create: `Mergerfs.set {uuid: NEW_UUID, name, paths: "<dir1>:<dir2>", createpolicy, minfreespace: <n>, minfreespaceunit: "<K|M|G|T>", options: "cache.files=off,dropcacheonclose=true,category.search=ff"}`; existing: same with its uuid, mntentref and options, paths = union (OMVE never removes a disk) | |
| 7 | array.mergerfs-live | /srv/mergerfs/<name>/.mergerfs `getfattr -n user.mergerfs.srcmounts --only-values` (sorted) = wanted paths | `setfattr -n user.mergerfs.branches -v <paths> …/.mergerfs` | adds a new disk without remount |
| 8 | array.snapraid | `conf.service.snapraid.array` has <name>; `conf.service.snapraid.drive` has one per data/parity mntent + content drive `<name>-content` on OMV's mntent of `/` (dir `/`, hidden; T11.2) | `SnapRaid.setArray {uuid: NEW_UUID, name}`; per drive `SnapRaid.setDrive {uuid: NEW_UUID, arrayref, mntentref, name: <label or <name>-content>, paritysplit: false, data: d, parity: p, content: not p, paritynum: N (parity) else 1}` | content files on data disks + `/snapraid.content` on the system disk |
| 9 | array.apply | Config.isDirty false; /srv/mergerfs/<name> mounted; /etc/snapraid/<name>.conf exists | apply_changes | |
| 10 | array.bind | /etc/systemd/system/<escaped mp>.mount equals the unit below, enabled, mp mounted | guard (storage.md) on the empty mp; write unit; daemon-reload; enable; restart | unit: `[Unit] Description=OMVE array <name> at <mp>` / `Requires=<srv-mergerfs-<name>.mount>` / `After=` same / `[Mount] What=/srv/mergerfs/<name> Where=<mp> Type=none Options=bind` / `[Install] WantedBy=local-fs.target` (unit names via `systemd-escape -p --suffix=mount`) |
| 11 | array.info | /etc/omve/array.json equals `{name, mountpoint, pool: "/srv/mergerfs/<name>", conf: "/etc/snapraid/<name>.conf", disks: [{label, role: data|parity, id: <byid>, dir}]}` | json_write_if_changed (0644) | SpyTower + banner read it |
| 12 | array.folder:<path> | on EVERY data disk dir: folder + subfolders exist with owner/mode/ACL | as storage.owner (mkdir, chown, chmod, setfacl) | epmfs needs the folder on every disk |
| 13 | array.backups | folder `backups/` on `backups.disk` (default the first data disk; 0700 root) and share `backups` → mntent of that disk, reldirpath `backups/` | storage.share steps with that mntent | system image + Borg repo stay on one disk, outside MergerFS, left out of the parity (step 15). Choose a disk with room: the first data disk may already be full of media |
| 15 | array.parity-skip (runs after 8) | `conf.service.snapraid.rule` has an exclude `/backups/` | `SnapRaid.setRule {rule1: "/backups/", prepend: false, rtype: 0}` | the backups change every night: inside the parity they would spoil the rebuild of a dead disk (specs/review-2026-12-22.md, R7) |
| 16 | array.rebuild (last) | /etc/omve/array-rebuild.json absent | `snapraid fix -d <disk>` per replaced disk, then owner/modes/ACL | replacing a disk: specs/review-2026-12-22.md, R6; codes E-ARRAY-GONE, E-ARRAY-REBUILD |
| 14 | array.share:<name> | share → mntent of the MergerFS pool (`conf.service.mergerfs.pool` .mntentref), reldirpath `<path>/` | storage.share + privs + smb-share steps | |
| 15 | array.apply-shares | Config.isDirty false | apply_changes | |

Grow (AC13): a new by-id in `data` → steps 2-12 add it (label next dN, mounted, MergerFS union +
live branches, SnapRAID drive, folders). Removing a disk from the profile → warning only (never removed).

## VM results (2026-12-10)
- L1 from empty disks, re-run 0; grow with b2 as data 3 (bulk-d3, branch added live); reuse
  without OMVE state: no mkfs/sgdisk/wipefs, sha256 equal.
- OMV's applyChanges does NOT remount MergerFS: step mergerfs-live sets branches, minfreespace and
  category.create through the .mergerfs xattrs.
- Guards (chattr +i, set before the first mount) on every /srv/dev-disk-by-uuid-<uuid>,
  /srv/mergerfs/<name> and the array mountpoint; OMV mounts on them fine. Missing data disk at
  boot (its mount unit masked): its empty folder stays empty and immutable, writes into existing
  folders go to the other disks, a new top-level folder fails (EPERM): nothing reaches the system disk.

## Traps (keep)
- mergerfs 2.41-2.42.0 bug #1686: msp* create policies loop forever when no branch passes
  minfreespace (fixed after 2.42.0 by PR #1687). Default epmfs; README documents it.
- SnapRAID "The array is empty." is not an error (nightly). SnapRAID refuses a sync when a disk
  lost ALL its files (reported failed; owner uses --force-empty by hand).
- Run anything that binds/unmounts inside `unshare --mount --propagation private`.
- OMV ShareMgmt `mode` does not chmod existing folders.

## T11.2 result (2026-12-11, VM omve-test, OMV 8 + openmediavault-snapraid): GO
Experiment for design G (change-system-disk.md): SnapRAID content drive on OMV's mount entry of `/`.
Started from the new omv8-clean + `tests/vm/fullrun.sh l1` (current code; green: re-run and after
reboot 0 changes, no failed units).
1. OMV's `/` entry (`conf.system.filesystem.mountpoint`, `dir == "/"`): uuid
   `79684322-3eac-11ea-a974-63a080abab18` (OMV's fixed uuid for the system root), fsname
   `/dev/disk/by-uuid/<root fs uuid>`, type ext4, `hidden: true`. It exists on a fresh install.
2. `SnapRaid.setDrive` with `mntentref` = that uuid (uuid = omv.NEW_UUID, data/parity false,
   content true, paritynum 1, paritysplit false) is accepted; `Config.applyChanges` → dirty false.
3. Config line written by the plugin: `content //snapraid.content` (double slash: the plugin joins
   the dir `/` with `/snapraid.content`). File = `/snapraid.content` (root 0600). `snapraid -c
   /etc/snapraid/<name>.conf sync` rc 0 ("Verified //snapraid.content"), `status` rc 0, "No error
   detected".
4. `/snapraid.content` moved away: `status` rc 0 (no error, it loads the first data disk's copy);
   `sync` rc 0 and recreates the file ("Saving state to //snapraid.content").
5. `SnapRaid.getDriveList` lists it (path `/`, label empty: the `/` entry has no label);
   `omv-salt deploy run snapraid` leaves the config byte-identical; no failed units.
Notes for T11.7: match the existing drive by `mntentref` (the line text has `//`); the UI label is
empty, so SpyTower/docs should name it by path (`/`), not by label.
