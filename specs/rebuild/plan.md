# OMVE rebuild — plan (architecture)
Status: approved (2026-12-09). Requirements: spec.md (AC1-AC22, decisions D1-D7). Steps: tasks.md.

## Where the design lives (read only the file a task names)
| File | Content |
|---|---|
| core.md | package layout, errors, proc/idle/files/omv/apt adapters, step engine, runner, state, ui/log, CLI, install location |
| profile.md | profile folder, every key with default and check, fixed places, apps/app.yaml, secrets.env, regexes |
| blocks/1-preflight-base.md | preflight checks; base steps (omv-extras, Proxmox kernel + reboot, ZFS, ARC, packages, ZRAM, system-disk care) |
| blocks/2-access.md | accounts, sudo policy, lockout, SSH with key confirmation, banner |
| blocks/3-storage.md | disk states, ZFS pools/datasets, owners, OMV shares, Samba, mountpoint guard, grow |
| blocks/4-array.md | XFS labels, OMV mounts, MergerFS, SnapRAID, bind unit, array.json, folders, shares |
| blocks/5-docker-apps.md | Docker official repo, daemon.json, drop-in, apps deploy, `omve apps`, SpyTower changes, templates |
| blocks/6-vms-health-dashboard.md | KVM, SMART, scrubs, snapshots, spindown, system image, mail, SpyTower install, contract files |
| blocks/7-backup-nightly.md | Borg repo, OMV registration, nightly.json, timer, nightly.py order |
| testing.md | unit tests, fakes, VM layouts L1-L3, snapshots, helpers, per-block test, fault injection, full runs |

## Principles
1. Desired state: the profile describes the server; OMVE compares and changes only the difference.
2. Every step = check → apply → verify; verify = check() again must report nothing to change.
3. Fail loudly: exceptions only; nothing runs after a failed step; no `|| true`, no bare except.
4. Wait, then act: idle check before every package/OMV step; known transient errors retried with
   backoff (5, 15, 45, 120 s); unknown errors stop the run with code, step, log tail and a hint.
5. OMV stays in charge of what it manages (users, SSH, Samba, shares, ZFS view, MergerFS,
   SnapRAID, SMART, backup, Borg, KVM) through its RPC; OMVE owns pools, partitions, Docker, apps,
   nightly job.
6. Data first: never format a disk OMVE did not recognise as new; destructive steps only with
   `wipe: true` + the name typed on a terminal; mountpoint guard.
7. One language (Python 3.13, stdlib + PyYAML), helpers only in system/*, tests on error codes,
   per-block VM tests from snapshots.

## Why Python, not Bash or Ansible
Bash caused the 0.18 failures (silent "command not found" inside `if`/`|| true`, SIGPIPE, jq `//`,
mixed Bash + Python). Python raises on every error, ruff catches undefined names, and blocks are
unit-tested on the laptop with fakes. Ansible was rejected: the hard parts are OMV-specific (RPC,
salt races, disks) and would be custom modules anyway, plus a big dependency and Jinja.

## Blocks (fixed order; each a module in src/omve/blocks/)
preflight → base (stage 1 ends in a reboot into the Proxmox kernel) → access → storage (ZFS +
array) → docker → apps → vms → health → dashboard → backup. Optional ones follow `features:`.

## Risks
- OMV plugin RPC parameters change between 8.x releases → every setter is read back (verify);
  tested OMV/plugin versions written in CONTEXT.md after each VM test.
- Mountpoint guard (`chattr +i`) may clash with ZFS/OMV mounts → T4.1 proves it before coding; fallback in 3-storage.md.
- Large scope → phases; each one usable and VM-tested before the next.

## Versions and docs (checked 2026-12-09)
- OMV 8 "Synchrony" = Debian 13 trixie (Python 3.13); top changelog 8.8.4-1 (2026-12-06).
  `openmediavault/rpc.py` (package openmediavault): `call(service, method, params=None)`, socket
  from OMV_ENGINED_SO_ADDRESS, admin context, `RpcException(message, code, trace)`; prints the whole
  response to stdout on error; RuntimeError on socket failures.
- Docker Engine on Debian (docs.docker.com/engine/install/debian): trixie supported; key
  /etc/apt/keyrings/docker.asc; deb822 /etc/apt/sources.list.d/docker.sources; packages docker-ce
  docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin; conflicts docker.io
  docker-compose docker-doc docker-buildx podman-docker containerd runc; published ports bypass
  ufw/firewalld; Docker needs iptables-nft or legacy (nft rules unsupported).
- Compose (docs.docker.com/compose): `compose.yaml` preferred (compose.yml also read; docker-compose.*
  for compatibility); top-level `version:` obsolete; `up --wait [--wait-timeout N]`.
- Plugins at 2026-12: openmediavault-mergerfs 8.0.5 (mergerfs 2.42.0, bug #1686 with msp*),
  openmediavault-snapraid 8.0.3 (SnapRAID 12.4).
- Laptop: Python 3.14.4 + uv (tests run on 3.13 through uv); ruff via uvx (dev only).
