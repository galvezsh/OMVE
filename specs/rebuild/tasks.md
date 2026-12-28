# OMVE rebuild — tasks
Status: approved (2026-12-09). Branch `rebuild`. One task at a time: read CONTEXT.md, this file,
and ONLY the design file the task names. Check = the command that proves it; tick it, commit
(signed; leave staged if no one can type the passphrase). Merge into main only after F11 + owner OK.

Effort (Claude Opus): **M** = medium (porting a well-specified step table, tests, docs),
**H** = high (foundations, data safety, security, concurrency). Raise to xhigh only to debug a
failure that is still unexplained after two attempts (races, boot problems). Never low.

## F0 Preparation
- [x] T0.1 Branch, spec, plan (owner approved 2026-12-09).
- [x] T0.2 Design files: profile.md, core.md, blocks/*.md, testing.md; AGENTS.md rewritten.
- [x] T0.3 0.18 installer removed from the branch (omve, lib/, sbin/, profiles/, tests/test-profile.py);
      kept: plugin/, assets/, tools/, stacks/ (→ apps/ in F6), plugin tests, specs history.
- [x] T0.4 Dev scaffold: pyproject.toml, ruff config, tests/run, src/omve/__init__.py. Check: `tests/run`.
- [x] T0.5 (M) VM base: revert deraid-limpio, start, `omv-upgrade`, root key, off, `snap omv8-clean`;
      tests/vm/vm.sh + private.env (from the old tmp/vm-disknames.sh, git-ignored). Check:
      `tests/vm/vm.sh revert omv8-clean && tests/vm/vm.sh start && tests/vm/vm.sh ssh true`.

## F1 Core (core.md, profile.md) — no system changes
- [x] T1.1 (H) errors.py, system/proc.py (+ redact, classify), log.py, ui.py; unit tests. (AC2, AC8)
- [x] T1.2 (H) engine: step.py, runner.py, retry, state.py; tests with fake clock + FakeSys skeleton
      (tests/fake.py). (AC5, AC7)
- [x] T1.3 (H) system/idle.py with injectable readers; tests for every busy reason. (AC6)
- [x] T1.4 (H) profile: load (perm checks), schema, validate (all problems, codes), model
      (frozen dataclasses), secrets.env; fixtures l1/l2/l3 + bad-*; profiles/example/. (AC1-AC3)
- [x] T1.5 (M) cli.py: check, plan, apply, status, profile, version; lock; exit codes; launcher
      `omve`; blocks registry with empty blocks. Check: `./omve plan --profile tests/fixtures/profiles/l1`
      on the laptop prints "skipped (not root)" lines and exits 0. (AC4)
- [x] T1.6 (M) system/files.py, system/omv.py (call with stdout capture, confdb_read, apply_changes,
      deploy), system/apt.py; unit tests with fakes (no OMV on the laptop).
- [x] T1.7 (M) Owner's profile converter (done 2026-12-09; owner review of the REVISAR lines pending): script in the owner's PRIVATE profile repo,
      0.18 perfil.yaml → new folder; owner reviews it. Not in this repo.

## F2 Base (blocks/1-preflight-base.md) — VM from omv8-clean → b1-base
- [x] T2.1 (M) preflight block + tests. Check: VM `omve check` all OK; laptop fixtures.
- [x] T2.2 (M) base steps 1-8 (to the kernel reboot) + tests; VM apply → NeedsReboot, exit 3.
- [x] T2.3 (M) base steps 9-19 (writecache auto/on/off) + tests; VM: second apply after reboot; re-run 0 changes. (AC9)
- [x] T2.4 (H) race test (testing.md §5 apt race) on stage 1 and stage 2; fix what breaks. (AC6)

## F3 Access (blocks/2-access.md) → b2-access
- [x] T3.1 (M) accounts steps 1-9 + tests.
- [x] T3.2 (H) lockout + SSH steps 10-14, key confirmation flow; VM: key login works, password
      login refused after confirmation, `sshd -T` values. (AC10)
- [x] T3.3 (M) banner (files/banner/ from 8d6dc27:lib/banner.sh) step 15; VM: login shows it.

## F4 Storage ZFS (blocks/3-storage.md) → b3-L2, b3-L3
- [x] T4.1 (H) Mountpoint guard experiment in the VM (chattr +i with ZFS import, OMV shares,
      Docker binds); write the result into 3-storage.md before coding it. (AC15)
- [x] T4.2 (H) system/disks.py (states) + system/zfs.py + pool steps (import/create/typed wipe)
      + tests for every disk state. (AC11, AC12)
- [x] T4.3 (M) datasets, owners/ACL, discover, Samba, shares + tests. (AC14)
- [x] T4.4 (H) grow by vdev + reuse test (sha256) on L2; L3 run. (AC13)

## F5 Array (blocks/4-array.md) → b3-L1
- [x] T5.1 (H) disk prepare (labels, sgdisk form, typed wipe, parity size) + tests. (AC12)
- [x] T5.2 (M) OMV mounts, MergerFS (+ live branches), SnapRAID, apply + tests.
- [x] T5.3 (M) bind unit, array.json, folders on every disk, backups folder on backups.disk, shares + tests.
- [x] T5.4 (H) VM: L1 apply, re-run 0, grow with b2, reuse test, missing-disk boot. (AC13, AC15)

## F6 Docker + apps (blocks/5-docker-apps.md) → b4-L1
- [x] T6.1 (H) docker steps 1-8 (key fingerprint, repo, daemon.json before packages, drop-in,
      data_root system|fast, root dir check, AppArmor/seccomp check, group) + tests. (AC16)
- [x] T6.2 (M) apps/ templates from stacks/ (compose.yaml + app.yaml), docs; stacks/ removed.
- [x] T6.3 (H) apps steps 1-4 (.env + secret files, folders, security lint, up --wait) + tests for
      every lint rule. (AC17)
- [x] T6.4 (M) `omve apps` + plugin changes (links, omve-update --project, version 0.28.0);
      tests/test-lang.py. (AC18)
- [x] T6.5 (H) VM: deploy all 6 apps on L1; security checks (testing.md §6 list); missing array →
      only hdd apps fail.

## F7 VMs (blocks/6-vms-health-dashboard.md) → b5-L1
- [x] T7.1 (M) vms steps + tests; VM: pool omve-vms, a test VM shuts down within the timeout. (AC19)

## F8 Health + dashboard → b6-L1
- [x] T8.1 (M) health steps 1-6, 8-9 + tests (SMART incl. system disk, scrubs, snapshots, spindown, mail).
- [x] T8.2 (H) system image with fsarchiver: run it, prove the image is restorable (list/mount);
      exclude /var/lib/docker + /var/lib/containerd; else switch the default to dd and note why. (AC20)
- [x] T8.3 (M) dashboard steps + contract files; SpyTower system-disk wear for SATA SSDs (plugin);
      VM: SpyTower page shows everything (390 px too). (AC20)

## F9 Backup + nightly (blocks/7-backup-nightly.md) → b9-L1
- [x] T9.1 (M) backup block steps 1-7 (space warning, backups place) + tests. (AC21b)
- [x] T9.2 (H) nightly.py port (dumps, snapshot + unshare + borg, prune, parity, scrub, status,
      check) + tests with fakes; VM: `omve backup now` ok, SpyTower cards. (AC21)

## F10 Full runs and release
- [x] T10.1 (H) Full runs L1, L2, L3 from omv8-clean with races (testing.md §6). (AC22)
- [x] T10.2 (H) Security review + fixes.
- [x] T10.3 (M) README (install, profile, commands, error codes, security, known issues),
      AGENTS.md, RELEASE.md; owner's OK → merge into main.

## F11 System disk change (change-system-disk.md, "Approved design" A-L) → OMVE 0.20.0, plugin 0.29.0
Owner wants F11 coded at Opus **high** (M tasks may use medium). Before each task read: CONTEXT.md,
this task, change-system-disk.md "Approved design", and ONLY the files the task names. One task =
one signed commit (`tests/run` green first); tick it here and update CONTEXT.md in the same commit.
No migration code (D13). Unit tests assert codes/keys, never message text. Owner questions Q1/Q2
answered 2026-12-11 (end of change-system-disk.md: fsarchiver; system-disk warnings red = K).

- [x] T11.1 (H, with the owner) Test VM like the owner's server; new `omv8-clean`.
      Files: tests/vm/vm.sh, tests/vm/private.env (git-ignored), specs/rebuild/testing.md §2-3.
      1. VM off (`virsh -c qemu:///system domstate omve-test` = shut off). Keep a copy of the
         domain: `virsh -c qemu:///system dumpxml --inactive omve-test > tmp/omve-test-old.xml`.
      2. In ~/VMs/OMVE-test (new names; the old files are owned by libvirt-qemu, never overwrite
         them): `qemu-img convert -p -O qcow2 usb1.qcow2 sys-ssd.qcow2` (copies the active
         layer = omv8-clean, no snapshots) + `qemu-img resize sys-ssd.qcow2 120G`; blank disks
         `qemu-img create -f qcow2 hddN.qcow2 16G` (N = 1..6) and `nvmeN.qcow2 16G` (N = 1..4).
      3. private.env VM_DISKS, in this order (the order = placeholder order, see 6):
         `sys-ssd.qcow2|ua-sys-ssd|CT120BX500SSD1|OMVE-SSD-0001|ssd`, then hdd1..hdd6 with model
         `WDC WD40EFAX-68JH4N1`: the 4 serials of the owner's disks (only in private.env) then
         WD-TESTEXTRA1, WD-TESTEXTRA2 (aliases ua-hdd1..ua-hdd6).
      4. New domain XML from the old one (python3 -I + ElementTree, script in tmp/): remove both
         `bus='usb'` disks; add sys-ssd as SATA disk with `<boot order='1'/>`; point the 4 HDD
         and 4 NVMe disks at hdd1..4 / nvme1..4; add hdd5, hdd6 as SATA disks; drop the
         `<address>` of every SATA disk (libvirt assigns ports: 2 SATA controllers = 12 ports;
         cdrom + SSD + 6 HDD = 8). SHOW THE OWNER the diff and these commands, run them only after
         their OK (libvirt keeps the XML in /etc/libvirt): `virsh -c qemu:///system snapshot-delete
         omve-test omv8-clean --metadata` (the old snapshot names removed disks) and `virsh -c
         qemu:///system define tmp/omve-test-new.xml`.
      5. vm.sh: new command `names` (= apply_disk_names: serials, models, rotation_rate 1 for the
         `ssd` line); run it; `cmd_revert` keeps calling it.
      6. vm.sh push: map placeholders by serial, not by sdX: `ata-DISK_A1, A2, B1, B2, C1, C2` =
         the 1st..6th non-ssd VM_DISKS line; inside the VM resolve each serial with
         `ls /dev/disk/by-id/ata-*_<serial>` (whole disk, no -partN). No private.env → push stops
         with a clear message. NVMe mapping stays (by sorted serial).
      7. `tests/vm/vm.sh start`. If UEFI does not boot (the NVRAM entry may point at the USB
         path): in the OVMF shell `fs0:\EFI\debian\shimx64.efi`, then in the VM
         `grub-install --target=x86_64-efi --removable` + `update-grub`. Check in the VM:
         `findmnt /` on the SSD; `lsblk -d -o NAME,TRAN,ROTA,MODEL,SERIAL` = 1 sata SSD (ROTA 0,
         CT120BX500SSD1), 6 sata WD (ROTA 1), 4 nvme, no usb; `systemctl --failed` empty; OMV web
         login works.
      8. Root size: if the root partition is the LAST one, grow it (`growpart` or `sfdisk -N`,
         then `resize2fs`); if swap sits after it, leave the partitions alone. Write the root
         size in testing.md §2.
      9. `omv-upgrade` (reboot if a new kernel), `tests/vm/vm.sh off`, `tests/vm/vm.sh snap
         omv8-clean`. Check: `tests/vm/vm.sh revert omv8-clean && tests/vm/vm.sh start &&
         tests/vm/vm.sh ssh true`; snapshot-list = only omv8-clean.
      10. Ask the owner before deleting usb1.qcow2, usb2-espejo.qcow2, core-nvme1..4,
          vault-a1..b2 and the unattached virtual-1/2.qcow2 (~110 GB).
      11. testing.md §2-3: new disk set, placeholder mapping, `names`; the layout table (L1-L3)
          keeps the fixture names.

- [x] T11.2 (H) VM experiment: SnapRAID content drive on OMV's mount entry of `/` (design G).
      From the new omv8-clean: `tests/vm/fullrun.sh l1` (current code; the VM is SATA now).
      In the VM: (1) `omv-confdbadm read conf.system.filesystem.mountpoint | jq '.[] |
      select(.dir == "/")'` → write down uuid, fsname, hidden. (2) Add a content drive by RPC the
      way array.py `_snapraid_apply` does (`SnapRaid setDrive`, uuid = omv.NEW_UUID, arrayref,
      mntentref = that uuid, name `<name>-content2`, data false, parity false, content true,
      paritynum 1, paritysplit false) + apply changes like array.py. (3) /etc/snapraid/<name>.conf
      has a `content` line for `/snapraid.content` (note the exact text); `snapraid -c <conf>
      sync` then `status` OK; the file exists. (4) Move /snapraid.content away: `status` and
      `sync` still work (note whether it is recreated); move it back. (5) The OMV SnapRAID page
      lists the drive; `omv-salt deploy run snapraid` leaves the config the same.
      Write the result into blocks/4-array.md (section "T11.2 result"). GO → T11.7 as designed;
      NO-GO → stop F11 at T11.7 and ask the owner. Revert the VM.

- [x] T11.3 (M) Profile + preflight (design A, B).
      Files: profile/schema.py, profile/model.py (+ wherever Server/System/Docker are built),
      errors.py, blocks/preflight.py, blocks/base.py (`writecache_wanted`), engine/step.py
      (Flags), cli.py, tests/fixtures/profiles/{l1,l2,l3,bad-*}/server.yaml,
      profiles/example/server.yaml, tests/unit/test_profile.py, test_blocks_base.py, test_cli.py.
      - schema: drop `"docker"`; writecache `OneOf(True, False, default=False)`; `REMOVED` table
        (`docker` → its text; writecache `auto` → E-PROFILE-VALUE with its text).
      - model: delete `Docker` and `Server.docker`; `System.writecache: bool`.
      - errors: `E_PREFLIGHT_USB` already exists (added with the spec); delete `E_PREFLIGHT_DOCKERUSB`
        and `-DOCKERUSB` from the README error table.
      - preflight: `_system_usb(ctx)` replaces `_docker_usb`, check name "system disk"; flag →
        [WARN] and pass. Flags gets `allow_usb_system_disk: bool = False`; cli: the option on
        check, plan and apply, passed into Flags for all three (check/plan build Flags(plan=True, ...)).
      - base: `writecache_wanted` = `ctx.profile.server.system.writecache` (no USB logic).
      - fixtures: remove every `docker: {data_root: ...}` line; example server.yaml: remove the
        docker block, writecache line `writecache: false  # true = logs in RAM, flushed daily`.
      Tests: USB system disk → E-PREFLIGHT-USB; same with the flag → passes + one [WARN];
      `--yes` alone does not pass; profile with `docker:` → E-PROFILE-UNKNOWN at `docker`;
      writecache `auto` → E-PROFILE-VALUE; default false; replace test_writecache_auto_on_usb_*
      by true/false tests. Check: `tests/run`.

- [x] T11.4 (M) Docker always on the system disk (design C).
      Files: blocks/docker.py (`data_root` → constant `DATA_ROOT = "/var/lib/docker"`,
      `dropin_text` only `<F>/apps`, `_running_apply` without the remove-unused-root branch),
      blocks/storage.py `places` (no `<F>/docker`), blocks/backup.py `skip` (no `<F>/docker`),
      system/docker.py (delete `root_dir_used`/`remove_root` if nothing else uses them; grep),
      tests/unit/test_blocks_docker.py (the fast-root test goes; daemon.json data-root is
      /var/lib/docker), test_blocks_storage.py, test_blocks_backup.py. Check: `tests/run`;
      `command grep -rn data_root src tests` = nothing.

- [x] T11.5 (M) Events on the system disk (design D) — fixes "events folder not available".
      Files: blocks/dashboard.py (`EVENTS_DIR = "/var/lib/omve/events"`, events_text, check/apply
      with `/var/lib/omve` made 0755 root first if missing), plugin usr/sbin/omve-events
      (`store_ok`, module docstring lines 7-9), engined/rpc/omve.inc (comment of EVENTS_SPOOL;
      the `store` logic stays), www/lang/*.json (`ev_store_spool`, `ev_store_none`, 6
      languages), plugin DEBIAN/control Version 0.29.0, tests/test-events.py (a plain folder =
      ok; missing folder = spool), tests/unit/test_blocks_dashboard.py.
      Check: `tests/run`; `python3 tests/test-lang.py`.

- [x] T11.6 (H) Borg cache + system state in the nightly Borg (design E, F, H).
      Files: blocks/backup.py (`nightly_conf`: cache `/var/cache/omve/borg`, exclude without
      `<pool>/omve/cache`, new key `system` = `SYSTEM_STATE` constant or [] when backup off; a
      step makes /var/cache/omve 0700 root), nightly.py `create()` (bind mounts after the
      snapshots, `system` added to the borg paths, exclude `pp:system/etc/omve/backup.pass`),
      system/nightly_ops.py (`mount_system_path(src) -> bool`: mkdir, bind, remount ro; never
      raises), blocks/sysimage.py `EXCLUDES` (+ /var/cache/omve, /snapraid.content*),
      tests/unit/test_nightly.py (fake ops: create() calls the binds, borg args end with the
      pools + "system", the passphrase exclude is there, a failed bind → rc 1), test_blocks_backup.py,
      test_blocks_health.py (excludes). Check: `tests/run`.

- [x] T11.7 (M) SnapRAID content on the system SSD (design G; only after T11.2 = GO).
      Files: blocks/array.py (`fast_mntent` → `root_mntent`: the entry with `dir == "/"`;
      `wanted_drives` uses it; docstrings), blocks/4-array.md step 8 text,
      tests/unit/test_blocks_array.py (FakeSys mount entries get a `/` entry; content drive
      mntentref = it; no `/` entry → the content drive is missing and the check reports it).
      Check: `tests/run`.

- [x] T11.8 (H) Storage map core (design I): expected + verify + block `map` + E-MAP-PLACE.
      Files: new src/omve/storage_map.py (pure: `verify(doc, place_of, system_disk) -> list[dict]`,
      `write_result(...)` helper data only; no subprocess), system/disks.py (`place_of(path) ->
      tuple[str, str] | None` = findmnt SOURCE,FSTYPE -T; `label_of(dev)` via blkid if missing),
      new blocks/map.py (`expected(ctx) -> dict` reusing storage/array/backup helpers: places,
      pool_dir, disk_dir, backup.place/repo; steps `map.expected` (file /etc/omve/storage-map.json
      0600) and `map.verify` (idle False: plan → [WARN] lines; apply → E-MAP-PLACE; writes
      /var/lib/omve/storage-map.json with by "apply")), blocks/__init__.py (map LAST, always
      enabled, needs_root), errors.py `E_MAP_PLACE` (already exists), tests/fake.py (place_of),
      new tests/unit/test_storage_map.py (every found kind: zfs fast/hdd, mergerfs, xfs label,
      system ext4, other, absent; label mismatch = wrong) + tests/unit/test_blocks_map.py
      (expected items for l1/l2/l3: ids and expect values; plan warns, apply raises
      E-MAP-PLACE). AGENTS.md block order + layout lines. Check: `tests/run`.

- [x] T11.9 (M) Storage map surfaces: `omve status`, nightly step, SpyTower card + red issue.
      Files: cli.py `status` (reads /etc/omve/storage-map.json, verifies live, one line per
      path, last good times; no file → "run omve apply"), nightly.py (last step `map`, isolated
      like the others, writes the result file with by "nightly"), engined/rpc/omve.inc
      (`getStorageMap` + registerMethod + datamodel if params; issues `map:<id>` red in the
      same place other red issues are built), www/omve.js (card at the end of the Discos tab;
      reuse the existing card/row helpers), www/omve.css only if needed (390 px: rows stack),
      www/lang/*.json (keys: map_title, map_<id> for every item id with "-" → "_", map_ok,
      map_wrong, map_absent, prot_<word> for every protection word, i_map_wrong with {name}
      {path} {found} {expect}; 6 languages), tests/unit/test_cli.py, test_nightly.py,
      tests/test-lang.py passes. Check: `tests/run`; then in the VM (T11.11).

- [x] T11.10 (M) SpyTower levels: system-disk warnings red (design K) + backup warning yellow and
      parity held red (design L). All in plugin/.../engined/rpc/omve.inc + www/lang/*.json; no
      change to omve-alert (it already mails every red issue, reminds every 12 h, says when fixed).
      1. K: `diskAssess(array $d, bool $system = false)`; with $system: the SATA-SSD wear note and
         the NVMe wear note at >= 90 % use level `bad` and text `n_sys_wear`; `realloc` growing
         uses `bad`; CRC and unsafe stay `warn`. Every caller passes `$system` = (`$d["dev"]` ===
         `$sys["main"]["dev"]`), with `$sys = $this->sysDisk()` computed once per request
         (`issues()` already receives `?array $sys`; diskInfo/getDisks need it too).
      2. L1: in `nightlyIssues()`, inside `if ($b)`, after the `backup:failed / old / never`
         chain: `if ($b["result"] === "warning") $add("backup:warning", "warn",
         $this->t("i_backup_warning", ["warning" => $b["warning"]]), $borg, $this->t("open_borg"));`
      3. L2: the `bulk:$n:sync-held` line: level `"warn"` → `"bad"` (text unchanged).
      4. Lang, 6 languages (es, en, pt, fr, de, it), same keys in all:
         `n_sys_wear` (en "near the end of its life ({p} %): clone it to a new disk soon (README,
         Replacing the system disk)"; es "cerca del final de su vida útil ({p} %): clónalo pronto
         a un disco nuevo (README, Cambiar el disco de sistema)"), `i_backup_warning` (en "Last
         night's backup finished with warnings: {warning}"; es "La copia de anoche terminó con
         avisos: {warning}"); pt/fr/de/it translated the same way.
      Check: `tests/run` (test-lang). VM checks in T11.11 g.

- [x] T11.11 (H) VM runs on the new VM (change-system-disk.md "Tests on it" a-e + map + USB).
      a. Owner's copy (private, git-ignored; see CONTEXT "Plan that was followed"; remove its `docker:`
         line first) with `tests/vm/fullrun.sh <copy>`: stage1 rc 3, stage2 rc 0, re-run 0
         changes, reboot 0 changes, no failed units, apps healthy. Then check: `docker info`
         root /var/lib/docker; /etc/omve/events.conf DIR=/var/lib/omve/events and SpyTower
         events show "ok" (no ev_store_spool); /snapraid.content exists after `omve backup now`;
         `borg list` of the last archive has `system/etc/omve`, `system/var/lib/omve`,
         `system/etc/openmediavault/config.xml` and NOT backup.pass; `omve status` map all ok;
         SpyTower map card (also at 390 px).
      b. Grow flash: copy add `{mirror: [nvme-DISK_N3, nvme-DISK_N4]}` to fast.vdevs → apply asks
         the typed name, `zpool status` 2 mirrors; sha256 of the files before = after (T4.4 method).
      c. Extend vault the way the owner will (the owner's migration plan): data + 2 more disks →
         3 data + 1 parity; then WD-TESTEXTRA1 as data 4 and WD-TESTEXTRA2 as parity 2 (label
         `vault-p2`, paritynum 2): MergerFS branches live, SnapRAID drives added, `snapraid sync`
         OK, sha256 equal, map shows the content copies on SSD + every data disk.
      d. Reboot → `omve apply` 0 changes.
      e. Map fault: unmount the backups disk (or stop MergerFS) → `omve plan` [WARN], `omve
         apply` E-MAP-PLACE, nightly map step warning, SpyTower red `map:backups`; mount back →
         apply OK, issue gone.
      g. T11.10 levels (omve-smart rewrites /var/lib/omve/smart.json every 30 min and the nightly
         job rewrites /var/lib/omve/nightly.json: test right after each edit, then restore the
         file from a copy): (1) `"wear": 91` on the system disk's entry → `omv-rpc -u admin Omve
         getAlerts` lists it, `systemctl start omve-alert.service` → journal `omve-alert: sent:`;
         the same value on a flash NVMe stays yellow (not in getAlerts). (2) nightly.json backup
         `"result": "warning", "warning": "test"` → yellow `backup:warning` in SpyTower, not in
         getAlerts. (3) parity `"result": "held", "removed": 60` → red `bulk:vault:sync-held` in
         getAlerts.
      f. L2 and L3 fixtures: `tests/vm/fullrun.sh l2`, `l3` all green.
      Results into testing.md; never snapshot the VM with the owner's copy on it.

- [x] T11.12 (M) Docs + private profile + version.
      Files: README.md (install on an SSD/HDD, never a USB stick; `--allow-usb-system-disk`;
      error table: -USB instead of -DOCKERUSB, E-MAP-PLACE; where things live = the map; restore
      one piece from Borg (`borg extract ... system/...`); "Replacing the system disk": server
      OFF, boot a live USB with old + new disk, `lsblk -o NAME,SIZE,MODEL,SERIAL`, `dd
      if=/dev/<old> of=/dev/<new> bs=16M status=progress conv=fsync` (new disk >= old), take the
      old disk out BEFORE the first boot (same UUIDs), boot, `omve apply` = 0 changes; a dead
      disk with no clone: install OMV 8 + restore the weekly image, or reinstall + `omve apply` +
      `borg extract` of the system state), specs/rebuild/spec.md (D8, D9, AC16, AC20b + new AC
      for USB refusal and the map), profile.md, blocks/1, 3, 4, 5, 6, 7 (each line found by
      `command grep -rn -i "usb\|data_root\|writecache\|omve/events\|omve/cache" specs/rebuild`),
      src/omve/__init__.py VERSION 0.20.0, RELEASE.md if it lists versions.
      Owner's private profile repo (its own commit): the profile and its VM copy without `docker:`; `health.system_image.method: fsarchiver`
      (owner Q1; drop the REVISAR comment).
      Check: `tests/run`; `./omve plan --profile <owner's profile>` on the laptop
      exits 0 (profile valid).

- [x] T11.13 (M) Close (2026-12-11: owner left squash-or-not to the agent → squash, local only): CONTEXT.md, testing.md results, tick F11; owner's OK → merge `rebuild`
      into main (owner decides squash or not; never push without the owner).
