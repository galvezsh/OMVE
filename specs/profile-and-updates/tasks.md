# 0.13 — Tasks

- [x] T1: profiles/profile.yaml (complete template, zstd on Docker datasets), config_read,
  strict profile_check (SCHEMA), defaults.yaml + example.yaml removed (AC1, AC2, AC4).
  Check: tests/test-profile.py passes.
- [x] T2: tests/test-profile.py adapted to OMVE (AC6). Check: it passes and catches missing,
  unknown, removed and wrong keys; every cfg key read by the code is in the template.
- [x] T3 (VM check in T6): KVM check only when enabled; SpyTower hides the VM card without libvirt (AC3).
  Check: test-lang.py; on the VM with virtualization.enabled false (preflight ok line).
- [x] T4 (VM check in T6): omve-update automatic rollback + 6-language texts + issue levels (AC5).
  Check: test-lang.py, bash -n; VM test in T6.
- [x] T5: Docs: omve --help, AGENTS.md, README.md, RELEASE.md, CONTEXT.md (AC1).
  Check: no reference to defaults.yaml/example.yaml left outside old specs.
- [x] T6: VM full test from `deraid-limpio` with tmp/ helpers adapted: stage 1, stage 2, third
  run changes nothing; rollback test stack; shellcheck in the VM (AC6, AC7).
- [x] T7 (owner copies tmp/perfil-privado-0.13.yaml to the private profile repo): Owner's private profile converted to the complete format (AC8). Check: profile_check
  passes on it.

## Results (2026-12-05, VM from `deraid-limpio`, OMV 8.8.3)
Stage 1 rc=0 (kernel 6.17.13-21-pve), stage 2 rc=0, third run 67 s with 0 changes; ZFS 2.4.2,
ARC 4096 MiB (null = half of 8 GiB), docker 29.10.1, compose 5.8.1, omv-extras 8.0.4; flash/docker
zstd (inherited by _engine, transmission), nextcloud-db lz4 + 16K, the rest lz4; KVM installed
(enabled), SpyTower 0.22.0 (virt true, no issues), mirror syncing; Debian kernel meta-packages
gone (state "un"). shellcheck 0, php -l OK. Rollback (tmp/rbtest.sh, local registry, own
dataset, unhealthy "new" image): after 651 s back on the previous image, healthy, data from the
snapshot (no v2 line), updates.json rolled_back true, yellow issue i_upd_rolled_back.
Not tested: the red path (rollback itself fails), a stack without its own dataset, the e-mails
(no mail on the VM), virtualization.enabled false on the VM.
