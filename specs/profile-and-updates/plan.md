# 0.13 — Plan

## Source
Port, not rewrite: DeRAID (local repo a local repository, its work branch)
commits 46b3240 (T3-T4: single profile, strict check) and 2204399 (T5-T6: KVM check, rollback)
were written on an import of OMVE 2156620 (= this branch's base). Their patches are taken with
the names translated back (array → omve, ARRAY_ → OMVE_, openmediavault-array →
openmediavault-omve, array.update → omve.update). NOT ported: DeRAID's rename, "Eventos hidden",
the removal of ZFS bulk pools / pool spin-down / `disks:` / `use: backup` (health.sh part of
46b3240), ARC 1 GiB and KVM off in the template.

## Profile (AC1-AC4)
- `profiles/profile.yaml` = defaults.yaml + example.yaml in one file: every key with its value and
  a comment. Generic names (sysadmin, smbuser, omve-media, omve-* services, pools tank (bulk,
  HDD, spindown 20) and flash (fast, SSD), TZ-free). `virtualization.enabled: true`,
  `arc_max_gib: null`, `disks.spindown_minutes: 20`. Datasets: tank/media, tank/downloads,
  tank/backups (use: backup, 0700), flash/docker (use: compose, compression zstd),
  flash/docker/_engine (docker-data), flash/docker/transmission, a commented database example
  (lz4, recordsize 16K), flash/vms (use: vms), flash/events (use: events, 0700).
- `lib/config.sh`: config_merge → config_read (profile alone, `python3 -I`); profile required;
  a folder may hold perfil.yaml or profile.yaml.
- `lib/profile_check.py`: SCHEMA + REMOVED + check_structure() run first (missing / unknown /
  removed keys, wrong shapes), then the existing value checks. OMVE's schema adds
  `disks.spindown_minutes` and the optional pool keys `spindown_minutes`, `import`, `wipe`;
  roles bulk|fast stay; `use: backup` stays. REMOVED: `usb` (→ system).
- Code paths that relied on defaults keep working: every `cfg '.x'` key exists in the template
  (checked by the test).
- Delete profiles/defaults.yaml and profiles/example.yaml; update omve --help, AGENTS.md,
  README.md, RELEASE.md, the "new key" rule (template + SCHEMA + value check).

## KVM check (AC3)
- preflight check_virtualization: skipped (ok line) when `virtualization.enabled` is false.
- RPC getOverview: `virt` = /usr/bin/virsh exists; omve.js hides #vmcard without it.

## Image-update rollback (AC5)
- omve-update: record running images (`<id> <tag>`) before pulling; `own` = the stack folder is
  its own dataset; wait_healthy (15 s × 40 = 10 min); on failure roll_back(): compose stop →
  `zfs rollback -r` of the own dataset and its children → re-tag old images → `up -d --pull
  never` → wait_healthy 5 min. updates.json `failed[]` gets `rolled_back`; RPC issue yellow
  (i_upd_rolled_back) when rolled back, red (i_upd_failed) otherwise; e-mail body
  mail_upd_body_rb or mail_upd_body (with the failed step). Journal event carries rolled_back.
- Texts in es/en/pt/fr/de/it (tests/test-lang.py).

## Tests (AC6, AC7)
- tests/test-profile.py (from DeRAID, adapted: role bulk and use: backup valid; removed key
  `usb`; missing `disks.spindown_minutes`).
- Existing tests: test-lang.py, test-events.py, test-smart.sh. shellcheck inside the VM.
- VM: revert `deraid-limpio` (fresh OMV 8.7.1, 4 NVMe + 4 HDD + 2 USB). Helpers from
  a local repository-perfil/vm/ adapted into OMVE's git-ignored tmp/ (omve names, /root/omve).
  VM profile: tmp/perfil-vm converted to the complete format with the VM's NVMe/HDD by-id names.
  Rollback test: a stack with its own dataset, label omve.update=auto, whose "new" image fails
  its healthcheck (local tag swapped), run omve-update with last_auto reset.

## Private profile (AC8)
The owner's private profile converted (its own git): run the check, add every missing
key with the template's value (or the owner's), commit there.

## Versions (checked live 2026-12-05 on OMV 8.8.3, see CONTEXT.md)
Proxmox kernel 6.17, ZFS 2.4.2, docker 29.10.1, compose 5.8.1, python3-yaml from Debian 13.
