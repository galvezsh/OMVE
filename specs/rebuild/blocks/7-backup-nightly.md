# Block: backup and the nightly job (F9)
Reference (0.18): `git show 8d6dc27:lib/backup.sh`, `8d6dc27:sbin/omve-nightly` (port to nightly.py
step by step; that file is the authority for every detail below; keep the JSON keys exactly:
SpyTower reads them).

## backup block (runs when features.backup or an array exists; else removes the timer)
| # | Step id | check (None when…) | apply | Notes |
|---|---|---|---|---|
| 1 | backup.packages | borgbackup, openmediavault-borgbackup installed | apt install | features.backup only |
| 2 | backup.passphrase | /etc/omve/backup.pass (0600 root) = BACKUP_PASSPHRASE | write | secret missing → E-SECRET-MISSING (never generated: the owner sets every password) |
| 3 | backup.repo | `<backups>/borg/config` exists and `borg info <repo>` opens with the passphrase (env BORG_PASSPHRASE, BORG_BASE_DIR=/root, BORG_EXIT_CODES=modern) | folder must be empty (else Fatal E-BACKUP-NOTREPO); `install -d -m 0700`; `borg init --encryption=repokey-blake2 <repo>` | wrong passphrase on an existing repo → Fatal E-BACKUP-PASS |
| 4 | backup.share | share `omve-backups` → mntent of the backups place, reldirpath `<rel>borg/` | storage.share steps (no smb) | |
| 5 | backup.omv-repo | `conf.service.borgbackup.repo` has one with sharedfolderref = omve-backups | `BorgBackup.setRepo {uuid: NEW_UUID, name: "omve", type: "local", uri: "", sharedfolderref, passphrase, encryption: true, skipinit: true, storquota: ""}` (secret) + apply | skipinit: the plugin's own init would put a keyfile on the system disk |
| 5b | backup.space | free space of the backups place (statvfs) ≥ 1.2 × used bytes of the backed-up fast datasets (`zfs get -Hp used`, minus skip) or the repo already exists | none: WARNING (not fatal) naming both numbers and the `backups.disk` key | first archive ≈ the data (zstd helps text/DB, not photos/video); later nights add only changes (dedup) |
| 6 | backup.conf | /etc/omve/nightly.json equals (below) | json_write_if_changed 0644 | |
| 7 | backup.timer | /etc/systemd/system/omve-nightly.service = `[Unit] Description=OMVE: nightly backups and parity` / `After=zfs-mount.service docker.service` / `[Service] Type=oneshot` / `ExecStart=/usr/local/sbin/omve nightly run` / `Nice=10` / `IOSchedulingClass=idle`; .timer = `OnCalendar=*-*-* <backup.time>:00`, `Persistent=true`, WantedBy timers.target; timer enabled + active | write, daemon-reload, enable, restart timer | |
Backed up: the whole fast pool (apps, their data, databases dumps, folders on fast) except `skip`.
nightly.json: `{backup: {enabled, repo, pools: [<fast pool>], skip: [<F>/vms, datasets/folders with backup: false], exclude: backup.exclude, keep: {daily, weekly, monthly}, check_day, dumps: "<F mp>/omve/dumps", cache: "/var/cache/omve/borg" (system disk; /var/cache/omve 0700 root, step backup.cache), system: ["/etc/omve", "/var/lib/omve", "/etc/openmediavault"] ([] when backup is off: copied by create() as read-only binds at TREE/system<path>, a failed bind = warning; borg paths = pools + `system`; `pp:system/etc/omve/backup.pass` excluded)}, parity: {enabled: <array>, name, conf: "/etc/snapraid/<name>.conf", delete_threshold, scrub: {percent, older_days, weekday}, ignore: "backups/"}}`.

## nightly.py (`omve nightly run|status`; lock /run/omve-nightly.lock; status file /var/lib/omve/nightly.json 0600)
Order (each step records its own result; a failed step does not stop later independent ones):
1. `running: true, started`. 2. dumps (backup.enabled, Docker active): every container with label
   `omve.backup.db` = postgres → `docker exec <c> sh -c 'exec pg_dumpall -U "${POSTGRES_USER:-postgres}"'`;
   mariadb|mysql → `docker exec <c> sh -c` with
   `MYSQL_PWD="${MARIADB_ROOT_PASSWORD:-${MYSQL_ROOT_PASSWORD:-}}"`, `mariadb-dump` (else mysqldump)
   `-uroot --all-databases --single-transaction --routines --events`; `sqlite:/path` → read-only sqlite3 backup via the host path of
   that bind (Python sqlite3 `backup()`); into `<dumps>/<container>.sql.part` → rename; result
   `backup.dumps = [{container, kind, ok, error}]`.
3. backup: `zfs snapshot -r <pool>@omve-nightly` (destroy a leftover first), then in
   `unshare -m --propagation private`: tmpfs tree (mode 0700, size 1M), `mount -t zfs -o ro
   <ds>@omve-nightly <tree>/<ds>` parents first, skipping `skip`; `borg create --json --compression
   zstd,3 <excludes> <repo>::omve-<YYYY-MM-DD_HHMM> <pools>` (cwd tree); destroy snapshots;
   `backup.result ok|failed, error, last_ok, archive, last`.
4. prune: `borg prune --glob-archives 'omve-*' --keep-daily D --keep-weekly W --keep-monthly M`
   then `borg compact`; `backup.archives` (count) + repo size.
5. parity (array): `snapraid -c <conf> diff`; rc 1 → failed; `parity.changes` = counts of added/removed/updated/moved/copied, `parity.removed` =
   `remove ` lines not starting with `remove <ignore>`; removed > delete_threshold →
   `parity.result = "held"` + mail to root (`mail -s`, texts mail_parity_held(_body) from SpyTower's lang files); else `snapraid -c <conf> sync`
   → ok/failed, `last_sync`; "The array is empty." = ok.
6. scrub (array, on scrub.weekday): `snapraid -c <conf> scrub -p <percent> -o <older_days>` → `parity.scrub`.
7. status: `snapraid -c <conf> status` → `parity.errors` ("No error detected" / "The array is
   empty" = 0), `parity.status`; write /var/lib/omve/parity-state.json (0644, public subset for
   the banner: `{result, last_sync}`).
8. check (backup, day of month = check_day): `borg check <repo>` → `backup.check {last, result, error}`.
9. `running: false, finished` (always, also on errors: try/finally).
Borg env for every call: BORG_PASSPHRASE from /etc/omve/backup.pass (env only, never argv),
BORG_BASE_DIR=/root, BORG_CACHE_DIR=<cache>, BORG_EXIT_CODES=modern.
`omve backup now` = `systemctl start omve-nightly.service`, then show the journal lines of that
run and a one-line result.

## VM result 2026-12-10 (b6-L1 → b9-L1)
backup block: 6 changes, re-run 0 (sizes via `zfs get -Hp`). `omve backup now`: postgres dump ok,
archive omve-<date>T<time> (19612 files, 560 MB → 153 MB repo), parity synced (11 added), status
files written; SpyTower getOverview shows the backup. Skipped datasets appear only as empty
folders (their mountpoints) in the archive. Keys kept from 0.18: dumps entries {name, type, ok, error}.
