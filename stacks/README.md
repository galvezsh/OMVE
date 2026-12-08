# Stacks

Hardened compose files for the OMVE services, **tested on the VM** (2026-11-28). Each stack lives
in its own folder under the Docker tree on the fast pool, e.g. `/mnt/flash/docker/plex/`, next
to its data. Copy `.env.example` to `.env` (root-only, 0600) and fill it.

## Layout on the server (one ZFS dataset per service)
```
<fast pool>/docker/              compose plugin "Compose files" folder
├── _engine/                     Docker data-root (images, containers) — no snapshots, quota
├── plex/        config/  transcode/ (dataset, no snapshots)
├── transmission/ config/ watch/  incomplete/ (dataset, no snapshots)
├── nextcloud/   config/  data/ (dataset) db/ (dataset, recordsize 8K) — snapshotted together
├── wireguard/   config/
├── duckdns/
└── filebrowser/ data/
<bulk pool>/media/  movies/ series/ cartoons/ photos/    group omve-media, setgid + default ACL
<bulk pool>/downloads/                                     same pool: moves to media are instant
```

## Rules applied to every stack
- Relative paths for the service's own data; only shared media paths come from `.env`.
- Own UID per service (IDs by domain, see specs/block-2); media services share `omve-media`.
- `no-new-privileges`, `cap_drop: ALL` + only what is needed (linuxserver images: CHOWN,
  DAC_OVERRIDE, FOWNER, SETUID, SETGID; WireGuard adds NET_ADMIN, NET_RAW).
- Postgres, Redis and FileBrowser run directly as their UID; Postgres and Redis read-only.
- Media is read-only where writing is not needed (Plex). Nextcloud sees no media at all.
- CPU, memory and PID limits; DB and cache on an `internal` network.
- Majors pinned where upgrades need steps (postgres:17).
- `omve.critical: "true"` label (nextcloud, nextcloud-db, nextcloud-redis, wireguard, duckdns):
  the OMVE dashboard treats them as must-run (stopped = red issue) and SpyTower restarts them
  when they stay unhealthy (Docker never does). The ★ on the page can
  override it either way.
- `omve.backup.db` label on database containers (`postgres`, `mariadb` or `sqlite:/path/in/the/
  container`): the nightly backup (Block 9) dumps them first, so the copy holds a database that
  can really be restored (nextcloud-db has `postgres`).
- `omve.update: "auto"` on every stack: updated every 14 days with a ZFS snapshot first (use
  "notify" to only be told). Postgres (17) and Redis (7) have their major pinned, so they only
  get patches. Nextcloud: give it its own dataset with data/ and db/ as children so the
  pre-update snapshot (recursive) covers files and database at the same instant.
- Healthchecks on every long-running service (Plex /identity, Nextcloud status.php not in
  maintenance, Transmission RPC answers, WireGuard wg0 up, Postgres pg_isready, Redis ping,
  FileBrowser from its image). DuckDNS has none: it is only a cron that calls DuckDNS.
  Docker does NOT restart unhealthy containers by itself; health feeds depends_on and the
  OMVE dashboard.

## Verified on the VM
All 8 containers up and back after reboot (Docker starts after zfs-mount); every process runs as
its own UID on the host; Plex 200, Nextcloud 200 (35.0.3 on PostgreSQL 17 + Redis + APCu +
cron, setup checks clean), Transmission 401 without password, FileBrowser 200; FileBrowser can
move between downloads and media (instant), Plex reads but cannot write.

## Notes / traps
- filebrowser/filebrowser was archived on 2026-09-01: use FileBrowser Quantum
  (`ghcr.io/gtsteffaniak/filebrowser:stable`), needs a writable `cacheDir` (tmpfs here).
- linuxserver `occ` eats backslashes: write `'\\OC\\Memcache\\APCu'`.
- Plex CPU limit must not exceed the host's CPUs: `CPUS` in `.env`.
- Moving across datasets as non-root: owner becomes the mover, group `omve-media` and rw stay.
- WireGuard logs CoreDNS HINFO timeouts on the VM (its upstream DNS ignores HINFO); real
  queries work.
- Nextcloud image is 35.x: restoring a 32.x instance needs stepping through 33 and 34 first.

## Not ported (backed up only)
jellyfin, portainer, watchtower, nginx, mariadb (nomadic), minecraft — in
`backups/server-2026-11-28/inactive/` (git-ignored).
