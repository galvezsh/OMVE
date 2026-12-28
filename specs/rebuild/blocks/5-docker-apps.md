# Blocks: docker and apps (F6)
Reference (0.18): `git show 8d6dc27:lib/docker.sh` (daemon config, drop-in, start/park, group check),
`8d6dc27:stacks/*` (hardened compose files), `8d6dc27:stacks/README.md` (rules, labels, traps),
plugin `usr/sbin/omve-update` (update + rollback). Docs checked 2026-12-09: docs.docker.com/engine/install/debian
(trixie supported), Compose file name `compose.yaml` is Docker's preferred name (`compose.yml` also
read); top-level `version:` is obsolete; `docker compose up --wait [--wait-timeout N]` waits for
running/healthy.

## docker (features.docker)
Order: config BEFORE packages, so Docker's first start (package postinst) already uses the right
data-root. DATA_ROOT = /var/lib/docker, always on the system disk (0.20; `docker:` left the profile).
| # | Step id | check (None when…) | apply | Notes |
|---|---|---|---|---|
| 1 | docker.key | /etc/apt/keyrings/docker.asc exists, 0644, and its fingerprint = `9DC858229FC7DD38854AE2D88D81803C0EBFCD88` | download https://download.docker.com/linux/debian/gpg (urllib) to a temp file, check the fingerprint with `gpg --show-keys --with-colons <file>` (fpr line), then `install -m 0644` | fingerprint mismatch → Fatal E-DOCKER-KEY. Re-check the fingerprint on docs.docker.com when implementing |
| 2 | docker.repo | /etc/apt/sources.list.d/docker.sources = deb822: `Types: deb` / `URIs: https://download.docker.com/linux/debian` / `Suites: <VERSION_CODENAME>` / `Components: stable` / `Architectures: <dpkg --print-architecture>` / `Signed-By: /etc/apt/keyrings/docker.asc` | write + `apt-get update` | omv-extras docker repo must be off (base step 6) |
| 3 | docker.daemon-json | /etc/docker/daemon.json (parsed) equals: `{"data-root": "<DATA_ROOT>", "storage-driver": "overlay2", "no-new-privileges": true, "live-restore": false, "shutdown-timeout": 30, "log-driver": "local", "log-opts": {"max-size": "10m", "max-file": "3"}, "icc": false, "userland-proxy": false, "default-address-pools": [{"base": "172.20.0.0/14", "size": 24}]}` | write (0644); if dockerd exists: `dockerd --validate --config-file …` else restore previous + Fatal | overlay2 on purpose: Docker 29 may default to the containerd image store (images in /var/lib/containerd on the system disk). NO live-restore (reboot waited 90 s, then killed DBs) |
| 4 | docker.dropin | /etc/systemd/system/docker.service.d/10-omve.conf = `[Unit]` / `After=zfs-import.target zfs-mount.service` / `Wants=zfs-mount.service` / `RequiresMountsFor=<F mp>/apps` | write + daemon-reload | NOT the hdd mountpoint: a missing array must stop only the apps that use it (guard makes their binds fail) |
| 5 | docker.packages | docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin installed | apt install | |
| 6 | docker.running | docker.service + containerd active and enabled; `docker info --format '{{.DockerRootDir}}'` = DATA_ROOT; `{{.Driver}}` = overlay2 | `dockerd --validate --config-file /etc/docker/daemon.json`; stop docker.socket docker.service; enable + start containerd docker.socket docker.service | |
| 6b | docker.security | `docker info --format '{{json .SecurityOptions}}'` contains `name=apparmor`, `name=seccomp` (profile builtin) and `name=no-new-privileges`; no `hosts` in daemon.json (no TCP socket) | none: Fatal E-DOCKER-SECURITY (names what is missing; AppArmor off → hint to check the kernel cmdline / apparmor.service) | check-only |
| 7 | docker.group | `getent group docker` has no members | none: Fatal E-DOCKER-GROUP (docker group = root without password) | check-only |
| 8 | docker.restart-needed | daemon.json/drop-in changed this run → restart done | `systemctl restart docker` (containers stop cleanly: shutdown-timeout) | ask first when containers are running (not with --yes: --yes = yes) |
Turning live-restore off on a running server stops live containers for good: start them once by hand (README).

## apps (features.docker; one group of steps per profile apps/<app>, alphabetical)
Secrets: app.yaml `secrets` → lines of .env; `secret_files` → <app dir>/secrets/<name lower> (0444
root, folder 0700 root: nobody but root reaches it on the host, every container that mounts it can
read it whatever account it runs as — postgres runs as the db account, not the app account) for images that read `*_FILE` variables (postgres
POSTGRES_PASSWORD_FILE, nextcloud NEXTCLOUD_ADMIN_PASSWORD_FILE / POSTGRES_PASSWORD_FILE /
REDIS_HOST_PASSWORD_FILE): then even `docker inspect` does not show them. Use secret files
whenever the image supports them.
Standard .env variables always written (before app env/secrets; app keys may not redefine them):
`TZ` (/etc/timezone), `PUID` (account uid), `PGID` (account uid = private group), `PGID_MEDIA=2100`,
`FAST=<F mp>`, `HDD=<hdd mp or empty>`, `APP_DIR=<F mp>/apps/<app>`, and `PUID_<X>` per extra
account (name minus `omve-` and `<app>-`, upper: omve-nextcloud-db → PUID_DB, omve-pihole →
PUID_PIHOLE). Values with characters other than `[A-Za-z0-9_./:,@+-]` are single-quoted (literal:
no `${}` expansion); a value with `'` or a line break → E-PROFILE-VALUE.
| # | Step id | check (None when…) | apply | Notes |
|---|---|---|---|---|
| 1 | apps.files:<app> | <F>/apps/<app>/compose.yaml (0644 root) and every other profile file of the app (not app.yaml) equal; `.env` (0600 root) equals the rendered env; `secrets/<name>` files equal (0400, account) | write_if_changed each | secrets only in .env / secrets/ (never logged) |
| 2 | apps.folders:<app> | app.yaml folders exist with their owner (default = account); group (owner's) and mode (default 0750) are set when made, not enforced later (linuxserver images chown to PGID, Pi-hole chmods 755 at every start) | ensure_dir | Docker creates missing binds as root (FileBrowser could not open its DB): always pre-create |
| 3 | apps.validate:<app> | `docker compose -p <app> -f compose.yaml --env-file .env config --format json` succeeds and the security lint passes (below) | none: Fatal with the lint code | check-only, runs before step 4; the same lint runs on the laptop in `omve check` with a YAML parse (no docker) |
| 4 | apps.up:<app> | state `app_hash:<app>` = sha256(compose.yaml + .env + files) AND every service container running (healthy when it has a healthcheck) | `docker compose -p <app> -f compose.yaml --env-file .env up -d --wait --wait-timeout 600` (cwd = app dir) | Transient on registry timeouts; record hash after success |
Security lint (per service of the resolved config). REFUSED (Fatal): volume source docker.sock
(E-APP-SOCK); `privileged: true` without app.yaml privileged (E-APP-PRIV); `network_mode: host`,
`pid: host`, `ipc: host`, `userns_mode: host` (E-APP-HOST); `devices` not listed in app.yaml
`devices` (E-APP-DEVICE); cap_add SYS_ADMIN, SYS_MODULE, SYS_PTRACE, SYS_RAWIO, ALL (E-APP-CAP);
`security_opt` with apparmor:unconfined / seccomp:unconfined / no-new-privileges:false
(E-APP-UNCONFINED). WARNED: no `cap_drop: [ALL]`, no healthcheck, no memory or pids limit, no
`restart:`, image tag `latest` on a database image (postgres, mariadb, mysql, redis).
Apps removed from the profile: warning "app <x> is still deployed: `omve apps down <x>`" (never removed automatically).

VM result 2026-12-10 (b3-L1 + all 6 apps): all healthy at the first apply, re-run 0. Pi-hole works
with the daemon's no-new-privileges (port 53 needs no capability: Docker sets
ip_unprivileged_port_start=0). Redis/Postgres read their passwords from secret files; no secret in `docker inspect` or `ps`
(redis hides its argv). .env 0600 root, secrets/ 0700 root, every process as its omve-* account.
Reboot: all back healthy, re-run 0. MergerFS missing at boot: /mnt/bulk = the empty immutable
folder; filebrowser, plex, transmission exit, the other apps stay healthy. Snapshot b4-L1.

## `omve apps` (apps_cmd.py)
`list` (project, services, state, health, image, update label) · `up|down|restart APP` (compose
in the app dir; down keeps data) · `logs APP [-f]` · `update APP` = run the plugin's
`omve-update --project APP` (F6 adds that option to the plugin script: same snapshot → pull → up →
wait healthy ≤ 10 min → roll back path as the automatic updates; no second implementation).

## SpyTower changes (plugin, F6)
- No OMV Compose page any more: `workbench/dashboard.d/omve-02-containers.yaml` url and
  `omve.js` SRC_URL.docker → the SpyTower page (route used by the Estado tile: /externalRedirect/…)
  or no link; remove "Open in OMV" from the containers section. Run tests/test-lang.py.
- omve-update: `--project NAME` option; the ZFS dataset of a project is found from the compose
  label `com.docker.compose.project.working_dir` (= <F mp>/apps/<app>, a dataset) — check it still works.
- Bump plugin version (0.28.0).

## App templates (repo `apps/`, from 0.18 `stacks/`)
Convert each stack: compose.yaml (keep hardening: no-new-privileges, cap_drop ALL + minimal
cap_add, healthcheck, resource limits, internal backend networks, labels `omve.update`,
`omve.critical`, `omve.backup.db`) + app.yaml (account, folders, env, secrets) + `.env.example`
removed (secrets.env keys documented in app.yaml comments). Apps: duckdns, filebrowser, nextcloud,
plex (GPU: commented `devices:` in compose.yaml + `devices: [/dev/dri]` in app.yaml; no second compose file, OMVE runs only compose.yaml), transmission, wireguard (Pi-hole inside it).
Passwords of nextcloud, its postgres and redis move to `secret_files` (*_FILE variables).
FileBrowser Quantum: FILEBROWSER_ADMIN_PASSWORD reset at each start, /health, minLength 12.
Postgres/redis pinned majors; Nextcloud one major per update.
