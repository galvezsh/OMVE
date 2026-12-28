# App templates

Generic, hardened apps for an OMVE profile. Copy a folder into your profile's `apps/`, set the
values in its `app.yaml` (`env:`) and put the passwords it lists in `secrets.env`
(`<APP>_<NAME>=value`, e.g. `TRANSMISSION_WEB_PASS`). OMVE writes `.env` and `secrets/`, creates
the folders with the right owners and starts the app with `docker compose up --wait`.

| App | What | Port | Needs the hdd tier |
|---|---|---|---|
| duckdns | keeps <name>.duckdns.org on the home IP | none | no |
| filebrowser | FileBrowser Quantum: move/rename media and downloads in a browser | 8080 | yes |
| nextcloud | Nextcloud + PostgreSQL 17 + Redis 7 | 8443 (https) | no |
| plex | Plex Media Server, media read-only | 32400 | yes |
| transmission | torrents: unfinished on the fast pool, finished on the hdd tier | 9091 | yes |
| wireguard | WireGuard VPN + Pi-hole DNS | 51820/udp, Pi-hole 8053 | no |

## Variables OMVE always puts in .env
`TZ`, `PUID` (the app account), `PGID` (its own group, same number), `PGID_MEDIA` (2100,
group omve-media), `PUID_<X>` for each extra account (`omve-nextcloud-db` → `PUID_DB`,
`omve-pihole` → `PUID_PIHOLE`), `FAST`, `HDD`, `APP_DIR`. Then the app's `env:` and `secrets:`.

## Rules every template follows (OMVE checks them)
- Refused: the Docker socket, `privileged` (unless app.yaml says so), host network/pid/ipc/userns,
  devices not listed in app.yaml (and device_cgroup_rules), binds of /, /run, /var/run, /etc and
  other host system folders, capabilities SYS_ADMIN/SYS_MODULE/SYS_PTRACE/SYS_RAWIO/DAC_READ_SEARCH/BPF/SYS_BOOT/ALL,
  `apparmor:unconfined`, `seccomp:unconfined`, `no-new-privileges:false`.
- Warned: no `cap_drop: [ALL]`, no healthcheck, no memory or pids limit, no `restart:`,
  `latest` on a database image.
- Labels: `omve.update: auto|notify` (SpyTower updates: ZFS snapshot first, rollback when it
  does not come back healthy), `omve.critical: "true"` (must always run), `omve.backup.db:
  postgres|mariadb|sqlite:/path` (dumped before the nightly backup).
- Own account per app (IDs: 2000-2099 cloud/net, 2100-2199 media, 2200-2299 virt); media apps
  share the group omve-media. Postgres and Redis run as their own accounts, read-only.
- Passwords that the image can read from a file go in `secret_files` (`*_FILE` variables or a
  command that reads /run/secrets/…): then `docker inspect` does not show them.

## Traps
- filebrowser/filebrowser was archived on 2026-09-01: FileBrowser Quantum is used instead; it
  needs a writable cacheDir (tmpfs here) and sets the admin password at every start.
- linuxserver `occ` goes through a second shell, which breaks values with spaces, `$`, `"`, `#` or `\`:
  call `docker exec -u abc nextcloud php /app/www/public/occ …` instead (apps/nextcloud/app.yaml).
- Plex CPU limit must not exceed the server's CPUs (`CPUS`).
- Nextcloud: one major version per update (restoring 32.x on 35.x needs 33 and 34 first).
