# Block 4 — Docker (was Block 3 "Docker engine" + planned Block 5)
Status: done — tested on VM 2026-11-28 (approved by user, 2026-11-28: "config on the USB, compose files and service data outside")

## Goal
A hardened Docker daemon whose configuration lives on the system USB, owned by OMVE (not
overwritten by the compose plugin), and that stays stopped until Block 4 gives it a place on
the pools for images, compose files and data, so nothing container-related is written to the USB.

## Acceptance criteria
- AC1: The compose plugin's "Docker storage" field is empty, so the plugin never rewrites
  /etc/docker/daemon.json (checked in its salt state: it only writes it when the field is set).
- AC2: /etc/docker/daemon.json is written by OMVE with: no-new-privileges, live-restore false + shutdown-timeout 30 (2026-11-29: with live-restore the
  containers outlived dockerd at power-off; systemd waited 90 s and killed them),
  log driver `local` with rotation (10 MB x 3), icc off on the default bridge, userland-proxy
  off, a private address pool for compose networks (172.20.0.0/14 in /24 subnets), overlay2.
  No data-root yet (Block 4 sets it on a pool).
- AC3: The file is validated with `dockerd --validate` before it is kept; an invalid file stops
  the script and the previous one is restored.
- AC4: Docker (docker.service, docker.socket and containerd) is stopped and disabled until Block 4; the
  empty /var/lib/docker on the USB left by the plugin install is removed if it holds no images,
  containers or volumes.
- AC5: A systemd drop-in makes docker.service start only after ZFS pools are imported and
  mounted (zfs-import.target, zfs-mount.service).
- AC6: The docker group has no members; if it has any, the script stops and names them.
- AC7: Re-running changes nothing.

## Out of scope (Block 4)
data-root on a pool, compose files folder (plugin shared folder), starting Docker, stacks.

## Tested (VM, from bloque2 state)
AC1 plugin field emptied and `omv-salt deploy run compose` leaves daemon.json untouched;
AC2/AC3 file passes `dockerd --validate`; AC4 docker, docker.socket, containerd inactive and
disabled, also after reboot, empty /var/lib/docker removed; AC5 drop-in present; AC6 group
empty; AC7 third run: no changes, no warnings. Not tested: restore path of an invalid file.
Fact: Docker 29.10 with explicit `storage-driver: overlay2` uses the classic graph driver, so
images follow data-root (not /var/lib/containerd).

## v0.3 (2026-11-29): merged with the planned "apps" block, after storage
- Order: install openmediavault-compose → Compose.set (dockerStorage "", sharedfolderref = share
  of the `use: compose` dataset) BEFORE applying (else the plugin starts Docker on the USB) →
  omv_apply (the plugin installs docker-ce here) → daemon.json with data-root = mountpoint of
  the `use: docker-data` dataset → drop-in RequiresMountsFor → start Docker and check
  DockerRootDir. Without a docker-data dataset Docker stays parked (old behaviour).
- Compose plugin facts: each stack lives in <folder>/<name>/<name>.yml + <name>.env with
  compose.yml/.env symlinks and compose.override.yml, regenerated from OMV's config (edit in
  the web UI). Compose.set rejects unknown keys: send only rpc.compose.set's properties.
  doCommand {uuid, command: up, command2: -d} runs in background. importExistingFolder exists
  (restore path when the USB dies).
- Tested: stacks/transmission template deployed through Compose.setFile + doCommand up on its
  own datasets → healthy, web 401, writes to incomplete/; survives reboot.
