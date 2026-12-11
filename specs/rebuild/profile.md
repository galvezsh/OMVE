# Profile format (rebuild)
Status: approved design (2026-12-09). Implemented in F1 (T1.4). Generic names only in this repo.

## Folder
```
<profile>/                 any folder; `omve ... --profile <profile>` (remembered in state.json)
  server.yaml              the machine: accounts, access, mail, features, schedules
  storage.yaml             the disks: fast tier, hard-disk tier, folders
  apps/<app>/              one folder per app: compose.yaml + app.yaml (+ any file the app mounts)
  keys/*.pub               SSH public keys of the admin (OpenSSH or RFC4716 format)
  secrets.env              every password/token, KEY=value lines (0600). Optional.
```
Safety checks before reading (E-PROFILE-PERM): the folder, every file and sub-folder must be owned
by root (or by the user running `omve check` on the laptop) and not group/other-writable;
`secrets.env` must be mode 0600 or 0400. Symlinks are refused.

## Rules for every file
- YAML parsed with a strict SafeLoader (load.py): only true/false are booleans (`on`, `yes`, `no`
  stay text), no octal/sexagesimal numbers (`0700`, `01:30` stay text), a repeated key →
  E-PROFILE-DUP; a file that is not a mapping → E-PROFILE-YAML.
- Unknown key → E-PROFILE-UNKNOWN (names the file and the dotted key, suggests the closest known
  key with difflib). Missing required key → E-PROFILE-MISSING. Wrong type/value → E-PROFILE-VALUE.
- Every error lists ALL problems found (not only the first), each as `file: key: CODE: text`.
- Optional keys take the defaults below; `omve profile` prints the effective profile (secrets as `***`).
- Booleans must be real YAML booleans (true/false); no "yes"/"no" strings.
- Warnings (not errors): no `mail:`, unused secrets.env keys, `privileged: true`, apps with
  features.docker false.
- keys/: at least one `*.pub` (E-PROFILE-MISSING: key-only SSH would lock the admin out). Accepted:
  ssh-ed25519 (32-byte body), ssh-rsa ≥ 2048 bits, ecdsa-sha2-nistp256/384/521, sk-* ; no options
  before the type (E-PROFILE-VALUE). RFC4716 blocks are converted to OpenSSH lines (keys.py).

## server.yaml
| Key | Type | Default | Check |
|---|---|---|---|
| `language` | auto\|es\|en\|pt\|fr\|de\|it | auto | auto = /etc/default/locale LANG, unknown → en |
| `admin.user` | str | required | NAME |
| `admin.uid` | int | 1000 | 1000-1999 |
| `smb.user` | str | required | NAME, ≠ admin.user |
| `smb.uid` | int | 1001 | 1000-1999, ≠ admin.uid |
| `ssh.port` | int | 22 | 1-65535 |
| `mail.to` | str | (no `mail:` = no mail, warning) | EMAIL |
| `mail.user` | str | = mail.to | EMAIL |
| `mail.cc` | str | "" | "" or EMAIL |
| `mail.server` | str | smtp.gmail.com | HOST |
| `mail.port` | int | 587 | 1-65535 |
| `mail.tls` | none\|ssl\|starttls | starttls | |
| `features.docker` | bool | true | |
| `features.vms` | bool | true | true needs /dev/kvm (preflight) |
| `features.dashboard` | bool | true | |
| `features.backup` | bool | true | true needs BACKUP_PASSPHRASE (secret) |
| `kernel.pve_version` | str | "" | "" or `^[6-9]\.[0-9]{1,2}$` ("" = omv-extras default) |
| `memory.arc_max_gib` | int\|null | null | null = RAM/2 (rounded, min 1); 1-1024 |
| `system.care` | bool | true | system disk: no disk swap, noatime, journal cap, removable EFI path |
| `system.writecache` | true\|false | false | OMV writecache (logs/caches in RAM, flushed daily and at power-off); off keeps logs after a power cut. `auto` was removed in 0.20 (E-PROFILE-VALUE) |
| (removed) `docker:` | — | — | removed in 0.20: Docker always keeps its data on the system disk; a profile that still has it → E-PROFILE-UNKNOWN at `docker` |
| `extra_packages` | list[str] | [] | PKG each (Debian packages or OMV plugins) |
| `vms.shutdown_timeout` | int | 60 | 10-600 s |
| `health.system_image.method` | dd\|ddfull\|fsarchiver\|borg\|rsync | fsarchiver | |
| `health.system_image.keep` | int | 4 | 1-52 |
| `backup.time` | "HH:MM" | "01:30" | 00:00-23:59 |
| `backup.keep` | {daily,weekly,monthly} ints | {7,4,6} | 0-365 each, sum > 0 |
| `backup.check_day` | int | 1 | 0-28 (0 = never) |
| `backup.exclude` | list[str] | [] | EXCLUDE regex, relative to the fast pool |
| `events.keep_months` | int | 12 | 1-120 |

Fixed in code (not in the profile; documented in README): ZRAM 50 % zstd prio 100, journal 64M,
writecache daily flush (when on), tool list, ID ranges, media group, lockout 3 tries / 5 min, Docker
hardening, SMART/scrub schedules, snapshot hours.

## storage.yaml
```yaml
fast:                         # required: the SSD/NVMe tier, always ZFS
  pool: flash                 # POOL
  mountpoint: /mnt/flash      # optional, default /mnt/<pool>
  vdevs:                      # used only when the pool does not exist yet
    - mirror: [nvme-DISK_1, nvme-DISK_2]
  import: true                # optional: false = never import an old pool of that name
  wipe: false                 # optional: true = disks with other data may be erased (typed name)
hdd:                          # optional: the hard-disk tier; omitted = none
  type: array                 # array | zfs
  name: bulk                  # array: TIER (letters/digits, ≤ 8); zfs: POOL
  mountpoint: /mnt/bulk       # optional, default /mnt/<name>
  spindown_minutes: 20        # optional, 0 = never; default 20
  wipe: false
  # type: zfs only
  vdevs: [{mirror: [ata-DISK_1, ata-DISK_2]}]
  import: true
  # type: array only
  data: [ata-DISK_3, ata-DISK_4]        # ≥ 1
  parity: [ata-DISK_5]                   # 1 or 2, each ≥ the biggest data disk (checked live)
  create_policy: epmfs                   # mergerfs create policy (epmfs default; msp* bug noted in README)
  min_free: 50G                          # `^[0-9]+[KMGT]$`
  delete_threshold: 50                   # 0-100000
  scrub: {percent: 12, older_days: 10, weekday: sun}
backups:                      # optional: where the nightly Borg copy and the weekly system image go
  on: hdd                     # hdd (default when an hdd tier exists) | fast (only without features.backup:
                              #   a copy of the fast pool on the fast pool is not a backup → E-PROFILE-VALUE)
  disk: ata-DISK_4            # array only: which DATA disk holds backups/ (default the first data disk)
folders:                      # optional list; folders shared by people (apps use their own)
  - path: media               # FOLDER (relative, ≤ 5 levels, no "..")
    on: hdd                   # fast | hdd (default hdd when hdd exists, else fast)
    subfolders: [movies, series]          # optional, FOLDER each
    owner: {user: root, group: omve-media, mode: "2770", acl: true}   # optional, defaults root:root 0755, acl false
    share: {name: media, smb: true}       # optional: OMV shared folder; smb true = Samba share for smb.user
    snapshots: {hourly: 0, daily: 0, weekly: 4, monthly: 0}   # optional, zfs tiers only (else E-PROFILE-VALUE)
    zfs: {recordsize: 1M, quota: 1T}      # optional dataset properties, zfs tiers only (PROP/PROP_VALUE)
    backup: false                         # optional: leave out of the nightly Borg backup (fast tier)
```
- vdev keys: stripe (≥1), mirror (≥2), raidz1 (≥2), raidz2 (≥3), raidz3 (≥4); cache/log/special/
  spare/dedup → E-PROFILE-VALUE with hint "add later with zpool add".
- A disk name appears once across fast + hdd (E-PROFILE-DUP); names must match DISK and exist under
  /dev/disk/by-id at run time (preflight, E-DISK-MISSING).
- `backups.disk` must be one of `hdd.data` (array only); `backups.on: fast` with features.backup →
  E-PROFILE-VALUE. Free space on the backups place is checked live (backup block, warning).
- Folder `backup` defaults to true on fast, false on hdd (only the fast tier is backed up; setting
  it on an hdd folder → E-PROFILE-VALUE). Share names unique; `backups` is reserved (fixed share).
- Mountpoints of fast and hdd must not be equal or nested (E-STORAGE-OVERLAP).
- Folder paths unique per tier; a folder may not use a fixed place name (`docker`, `apps`, `vms`,
  `omve`, `backups`) at the top level (E-PROFILE-RESERVED).

## Fixed places (made by OMVE, not described in the profile)
| Place | Where | Details |
|---|---|---|
| Docker engine | always /var/lib/docker on the system disk (0.20 removed `docker.data_root`; a profile with `docker:` → E-PROFILE-UNKNOWN) | never backed up (images are downloaded again); excluded from the system image |
| Apps | `<fast>/apps` dataset, child `<fast>/apps/<app>` per app | zstd; snapshots daily 7 (app.yaml can change); backed up |
| VMs | `<fast>/vms` dataset | recordsize 64K; not backed up (features.vms) |
| OMVE data | `<fast>/omve` dataset, 0700 root | `events/`, `dumps/`, `cache/` (Borg cache) |
| Backups | from `backups:` — hdd zfs: `<hdd>/backups` dataset; array: folder `backups/` on `backups.disk` (default first data disk); no hdd: `<fast>/backups` (system image only) | 0700 root; OMV share `backups` (system image + Borg repo `borg/`) |
`<fast>` = fast pool name (dataset paths) or its mountpoint (file paths), by context.

## apps/<app>/
- Folder name = app name: `^[a-z][a-z0-9-]{0,30}$` (compose project name, dataset name).
- `compose.yaml` (Docker's preferred name; `.yml` refused to keep one convention). Validated with
  `docker compose config -q` at apply time (not on the laptop). Must not mount docker.sock
  (E-APP-SOCK), must not use `privileged: true` unless app.yaml says `privileged: true` (E-APP-PRIV).
- `app.yaml`:
```yaml
account: {name: omve-transmission, uid: 2101, groups: [omve-media]}  # uid in the fixed ranges
folders:                         # created under <fast>/apps/<app>/ before start, owner = account
  - {path: config}
  - {path: incomplete, dataset: true, backup: false, snapshots: {}}  # own child dataset
  - {path: db, dataset: true, owner: omve-nextcloud-db, mode: "0700", zfs: {recordsize: 16K, compression: lz4}}
snapshots: {daily: 7}            # optional, default daily 7 on <fast>/apps/<app>
needs_hdd: true                  # optional: app reads/writes the hdd tier (documentation + check)
env:                             # non-secret values written into .env (strings/ints)
  WEB_PORT: 9091
  DOWNLOADS: "{hdd}/downloads"   # placeholders: {fast} {hdd} {app} {uid} {gid} {media_gid} {tz}
secrets: [WEB_USER, WEB_PASS]    # taken from secrets.env as <APP>_<NAME> (app upper, - → _), written to .env
secret_files: [DB_PASSWORD]     # taken from secrets.env the same way, written to secrets/<name lower>
                                #   (0444 root inside secrets/ 0700 root: only root on the host,
                                #   any container account that mounts it) for images that read *_FILE variables;
                                #   compose.yaml mounts it with top-level `secrets: {file: ./secrets/…}`
devices: [/dev/dri]             # optional: devices the app may use (anything else is refused)
privileged: false               # optional, default false; true only if the app really needs it (warned)
```
- app.yaml folders: `owner` defaults to `account.name` and must be one of the app's accounts;
  `mode` defaults to "0750"; `dataset` false, `backup` true; `snapshots`/`zfs` only with
  `dataset: true`. Top-level folder `secrets` is reserved (secret files). Placeholders in env must
  be known; `{hdd}` and `needs_hdd: true` need an hdd tier. compose.yml → E-PROFILE-VALUE.
- Account names: not admin/smb user, not a system name, not omve-media; admin/smb user may not be
  a system name or start with omve- (E-PROFILE-RESERVED).
- Extra accounts (e.g. a database user) go in `accounts:` (list, same shape as `account`).
- Fixed ID ranges: 2000-2099 cloud/net, 2100-2199 media, 2200-2299 virt; a uid/gid used twice →
  E-PROFILE-DUP. Media group fixed: `omve-media` gid 2100.

## secrets.env
`KEY=value` lines, `#` comment lines (no comment after a value), optional `export `, no shell
expansion, no quotes needed (surrounding quotes stripped). Bad line → E-PROFILE-VALUE (the value is
never shown); a key twice → E-PROFILE-DUP. Every value is masked in logs as soon as it is read.
Keys: `ADMIN_PASSWORD`, `SMB_PASSWORD` (≥ 10 chars; only needed when the account is created —
if missing then, OMVE asks twice on the terminal), `MAIL_PASSWORD` (with `mail:`),
`BACKUP_PASSPHRASE` (features.backup; ≥ 20 chars; never generated by OMVE), `<APP>_<NAME>` per app.
Unknown keys → warning only. Values never printed, logged or passed in argv.
Service accounts (omve-*) have NO password at all (locked, no shell, no login): nothing to store.
Every password lives only in secrets.env (never in the YAML files); on the server OMVE copies
them only where a program needs them: app `.env` (0600) / `secrets/` (folder 0700 root, files 0444), /etc/omve/backup.pass (0600),
OMV's own database (admin/smb/mail through RPC). Keep a copy of secrets.env in a password
manager: without BACKUP_PASSPHRASE the backups cannot be read.

## Validation regexes (from 0.18 lib/profile_check.py, kept)
NAME `^[a-z_][a-z0-9_-]{0,31}$` · POOL `^[A-Za-z][A-Za-z0-9_.:-]{0,63}$` · DISK
`^[A-Za-z0-9_.:+-]{1,200}$` · MOUNT `^/[A-Za-z0-9_.:+/-]*$` (no `..`, not /, /boot, /etc, /usr,
/var, /srv, /proc, /sys, /dev, /run, /root, /home) · SHARE `^[A-Za-z0-9_.-]{1,64}$` · PKG
`^[a-z0-9][a-z0-9+.-]{1,100}$` · PROP `^[a-z][a-z0-9_:.]{0,63}$` · PROP_VALUE
`^[A-Za-z0-9_.:,+/=@-]{1,200}$` · MODE `^[0-7]{3,4}$` · EMAIL
`^[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}$` · HOST
`^[A-Za-z0-9]([A-Za-z0-9.-]{0,252}[A-Za-z0-9])?$` · TIER `^[A-Za-z][A-Za-z0-9]{0,7}$` · FOLDER
`^[A-Za-z0-9_.-]{1,64}(/[A-Za-z0-9_.-]{1,64}){0,4}$` · EXCLUDE
`^[A-Za-z0-9_.@-]+(/[A-Za-z0-9_.@ -]+)*$`.

## Example (generic) — becomes profiles/example/ in T1.4
server.yaml: `admin: {user: sysadmin}`, `smb: {user: smbuser}`, `mail: {to: you@example.com}`.
storage.yaml: fast `flash` mirror of 2 NVMe, hdd array `bulk` (2 data + 1 parity), folders
`media` (hdd, subfolders movies/series/photos/music, group omve-media 2770 acl, share media smb)
and `downloads` (hdd, group omve-media 2770 acl). apps/: transmission (from apps/ templates).
