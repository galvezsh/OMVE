# 1.0 — Final tests
- [x] T1: Full test from a fresh OMV (snapshot deraid-limpio) with hard disks as a ZFS pool
  (tmp/perfil-vm-zfs: bulk pool + fast pool + backups on).
- [x] T2: Same with the hard disks in array mode (tmp/perfil-vm-array: 2 data + 1 parity).
- [ ] T3: E-mail with a real address and app password (needs the owner's Gmail app password).
- [ ] T4: RELEASE.md: licence, delete tmp/ and the test VM, merge to main and publish (owner).

## Results (2026-12-07)
First run: stage 2 stopped at ZRAM on both layouts: installing systemd-zram-generator starts
zram0 while OMVE restarted it; the cut start left the device initialized without swap ("Can't
change algorithm for initialized device"). Fixed (stop, reset-failed, reset zram0, start; also
heals a half-set device) and both tests run again:
- ZFS layout: stages 1-2 rc=0, rerun 60 s with 0 changes, both pools ONLINE, compression as the
  profile says, every service and timer active, SpyTower 0.23.0 with no issues, `omve backup
  --now` ok (repository on the bulk pool's backups dataset, registered in OMV), timer 01:30,
  shellcheck 0, php -l ok.
- array layout: same, plus bulk-d1/d2/p1 mounted, MergerFS at /mnt/bulk, nightly job: backup
  ok (repository on the first data disk) and parity synced; SpyTower bulk card with 3 disks.
Versions: OMV 8.8.3-1, kernel 6.17.13-21-pve, ZFS 2.4.2, docker 29.10.1, compose 5.8.1,
omv-extras 8.0.4, borgbackup 1.4.0, mergerfs 2.42.0, snapraid 12.4.

## Rename deraid → array (2026-12-07, owner's decision)
Profile key `deraid:` → `array:` ("array" as in Unraid's term; not "unraid": trademark), lib/array.sh,
/etc/omve/array.json, SpyTower texts in 6 languages, specs/array-storage, tests; plugin 0.24.0.
VM snapshot keeps its name `deraid-limpio`. Rerun on the VM, all rc=0: full test array layout
(stages 1-2, rerun 0 changes, backup + parity ok, SpyTower 0.24.0, shellcheck 0, php -l ok),
tmp/arraytest.sh (add a 3rd data disk, mspmfs/epmfs placement, rerun, reboot remounts), full test
ZFS layout (rerun 0 changes, backup ok). The add-disk rerun counts 1 "change": the "ya preparados"
line matched by the test's own filter, as in the previous run.

## apt lock race (2026-12-08)
A full test stopped in stage 1: omv-installproxmox hit "Could not get lock /var/lib/dpkg/lock-frontend
... held by apt-get" (an apt run of the freshly booted system). Fix: `apt_lock_timeout`
(lib/packages.sh, first step of `omve install`) writes /etc/apt/apt.conf.d/90omve-lock-timeout
(`DPkg::Lock::Timeout "600"`), so every apt run, also inside OMV/omv-extras scripts, waits up to
10 min. Full test array layout again: all rc=0, rerun 0 changes, file present, written once.
