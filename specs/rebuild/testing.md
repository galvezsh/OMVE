# Testing (rebuild)
Status: approved design (2026-12-09).

## 1. Unit tests (laptop, seconds; every task)
- `tests/run` = `uvx ruff check src tests` + `uv run --python 3.13 --with pyyaml python -m unittest
  discover -s tests/unit -t .` + `python3 -m compileall -q src`. Must pass before every commit.
- ruff rules: E, F (F821 undefined name = the 0.18 silent-helper bug), W, B, I, UP, SIM; line 110.
- `tests/fake.py`: FakeSys = every system adapter replaced by an in-memory fake that records calls
  (argv, RPCs) and answers from scripted data. Blocks are tested by: profile fixture + FakeSys
  state → expected list of [PLAN] texts and, after apply, expected calls + re-check = no change.
- Fixtures: `tests/fixtures/profiles/{l1,l2,l3}/` (valid, generic names) and `bad-*/` (one problem
  each); tests assert error CODES and keys, never message text.
- Runner tests use a fake clock (no real sleeps): retries, backoff, Transient → Fatal, VerifyError,
  NeedsReboot, destructive confirmation refused with --yes.

## 2. Test VM `omve-test` (libvirt qemu:///system, already exists)
Disks (since T11.1, 2026-12-11; like the owner's server): system `sys-ssd.qcow2` = SATA SSD
120 GiB (model CT120BX500SSD1, rotation_rate 1 = ROTA 0; boot order 1; root ext4 59.7 GiB on
partition 2, swap after it, so the root was not grown: ~60 GiB unallocated), 6 SATA HDD 16 GiB
(hdd1..hdd6, WD models/serials), 4 NVMe 16 GiB (nvme1..4), no USB disk. Models/serials come from
the private `tests/vm/private.env` and are set by `vm.sh names` (also run by every revert).
8 GiB RAM, 4 vCPU host-passthrough (nested KVM), UEFI (snapshots only with the VM OFF;
it ignores ACPI: power off from inside).
Layouts (profiles = tests/fixtures/profiles/<l1|l2|l3>; `push` replaces ata-DISK_A1, A2, B1, B2,
C1, C2 with the by-id of the 1st..6th non-ssd VM_DISKS line (hdd1..hdd6, found by serial, never by
sdX) and nvme-DISK_N1..N4 with the NVMe disks in serial order; a1, a2, b1, b2 in the table = A1..B2):
| Layout | fast | hdd | grow test |
|---|---|---|---|
| L1 (owner's shape) | mirror nvme1+nvme2 | array: data a1, a2; parity b1 | add b2 as data 3 |
| L2 | mirror nvme1+nvme2 | zfs: mirror a1+a2 | add vdev mirror b1+b2 |
| L3 | stripe nvme1 | none | — |

Snapshots (internal, VM off): `omv8-clean` = OMV 8 system (copied from the old USB system disk,
then `omv-upgrade`, 2026-12-11) + root SSH key → `b1-base` → `b2-access` → `b3-L1`, `b3-L2`, `b3-L3` → `b4-L1` (docker+apps) →
`b5-L1` (vms) → `b6-L1` (health+dashboard) → `b9-L1` (backup). Older snapshots are deleted when
they are replaced (keep the list short; deraid-limpio and limpio-sin-extras deleted after omv8-clean exists).

## 3. Helpers (`tests/vm/`, one source, tracked; private serials in `tests/vm/private.env`, git-ignored)
`tests/vm/vm.sh <cmd>`: `revert <snap>` (destroy if running, snapshot-revert, re-apply disk
models/serials) · `names` (VM off: apply the private.env models/serials) · `start` + wait for SSH · `off` (poweroff inside, wait shut off) · `snap <name>`
(off first; replaces an existing one) · `push <layout>` (rsync repo to /root/omve, fixture profile to
/root/profile with the VM's by-ids, 0700/0600; needs private.env, else it stops) · `omve <args>` (runs /root/omve/omve over ssh -tt) · `ssh`.
Waiting for a reboot: wait until SSH drops, then until it answers again.
After the access block root cannot log in: vm.sh then logs in as `sysadmin` with the laptop key
(push adds ~/.ssh/id_ed25519.pub as keys/laptop.pub, VM only) and runs commands with `sudo -S`
(ADMIN_PASSWORD of the l1 fixture). Login probes read stdin from /dev/null (vpipe streams tars).
Laptop away from home (traffic through the home WireGuard, MTU 1420): the VM needs `ip link set
ens3 mtu 1400`; better ask the owner to disconnect the VPN. Keep the laptop awake for long tests:
`systemd-inhibit --what=sleep:idle --why=omve-test <cmd>`.

## 4. Per-block VM test (each phase F2-F9)
1. `revert` the previous block's snapshot, `push <layout>`.
2. `omve plan --only <block>`: the [PLAN] list matches the block file.
3. `omve apply --only <block> --yes [--confirm-ssh-keys]`: rc 0.
4. Block checks (each block file's "Verify" + the ACs of the phase), by commands over ssh.
5. Re-run `omve apply --only <block>`: 0 changes ([OK] only).
6. Reboot, run the checks again, then `snap b<N>-<layout>`.
7. Fault injection (below) for the blocks that call apt/OMV.

## 5. Fault injection (AC6, AC22)
- apt race: `systemd-run --unit=omve-race sh -c 'sleep 15; apt-get update; apt-get install -y
  --reinstall cowsay; sleep 20'` right before apply → apply waits and succeeds.
- monit reload: `systemd-run --on-active=30 systemctl restart monit` during access/storage.
- engined restart: `systemd-run --on-active=40 systemctl restart openmediavault-engined`.
- Interrupt: `pkill -TERM -f '/root/omve/omve apply'` (from another ssh session, never in the same
  command line as the pattern) mid-run → the next apply finishes; re-run 0 changes.
- Missing disk at boot: `zpool set cachefile=none <hdd>` (zfs) or detach an array disk (VM off,
  `virsh detach-disk --config`) + boot → nothing written under the mountpoint; apps that need the
  hdd fail, the others run; SpyTower red.
- Reuse (AC12): write a file on the hdd tier, record sha256, revert to `b2-access` keeping the data
  disks (detach/reattach the qcow2 copies) or reinstall-like: wipe only the system state → apply →
  sha256 equal, no format happened (log has no mkfs/zpool create for them).

## 6. Full runs (F10)
From `omv8-clean`, each layout: `omve apply --yes --reboot --confirm-ssh-keys` until done (stage
reboot included), re-run = 0 changes, reboot, all checks, races injected once per layout. Then the
security review list (README "Security"): no secret in `ps`, logs, journal, world-readable files;
.env 0600; no docker.sock; services as omve-* uids; SSH key-only; root off; outside port scan of
the VM shows only SSH, HTTP (OMV), SMB and the published app ports.

## Results 2026-12-10 (F10)
- Full runs from omv8-clean with the apt race: L1, L2, L3 each stage 1 (rc 3, reboot) + stage 2
  (rc 0), re-run 0 changes, reboot, re-run 0 changes, no failed units. Found and fixed: the sshd
  block in /etc/default/openmediavault moved after plugins appended lines (re-run 1 change);
  L2/L3 fixtures lacked ADMIN/SMB passwords (no terminal → E-ABORT, correct).
- Security review (L1 and b9-L1 with the 6 apps): no secret in `ps` or /var/log; journal hits were
  only the test's own sudo command lines; .env 600 root; no docker.sock; sshd root off, keys only,
  AllowGroups _ssh; docker group empty. `docker inspect` (root only) shows the passwords of apps
  whose images only read env vars (filebrowser, duckdns, plex claim, pihole, transmission);
  nextcloud's use secret files. Listening beyond SSH/HTTP/SMB/app ports: rpcbind 111 (OMV's NFS
  dependency), LLMNR 5355 (systemd-resolved), wsdd 5357 (OMV, SMB discovery): OMV defaults, LAN
  only, left as they are (owner may decide).

## Owner-hardware run 2026-12-11 (private copy of the owner's profile)
Same disks as the owner (2 NVMe mirror `flash`, array `vault` 1 data + 1 parity, real WD serials),
5 of the owner's apps (DuckDNS left out), backups on. VM-only changes in the copy: Docker on the
fast pool (the VM boots from USB: E-PREFLIGHT-DOCKERUSB, correct), Pi-hole LAN_IP = the VM's IP,
no /dev/dri, test passwords. Result: stage 1 rc 3, stage 2 stopped at Pi-hole (LAN_IP of another
machine), fixed copy → continued with `omve apply` (AC7) → re-run 0, reboot 0, no failed units,
8 containers healthy; `omve backup now`: postgres dump ok, archive ok, parity synced.
Found: (1) owner's compose files predated F6: Pi-hole ran as uid 1000 (= the admin) because
`${PIHOLE_UID}` was never set → OMVE now refuses unset compose variables (17ada00); Nextcloud
passed DB/Redis passwords as env and lacked `omve.backup.db` (no nightly dump) → owner's
nextcloud = template (private profile repo). (2) vm.sh mapped NVMe placeholders by kernel
number, which changes between boots → by serial now (7a7355c); OMVE refused the mismatched
profile with E-DISK-BUSY (safe).

## F11 runs 2026-12-11 (new VM: SATA SSD system disk, 6 HDD, 4 NVMe; no USB)
- T11.2 (old code, l1): content drive on OMV's `/` entry works (GO, blocks/4-array.md).
- Owner's copy (fullrun): stage 1 rc 3, stage 2 rc 0, re-run 0, reboot 0, no failed units, 8
  containers healthy. Docker root /var/lib/docker; events in /var/lib/omve/events (store ok);
  `omve backup now`: dump, archive, parity ok; /snapraid.content written; the archive holds
  system/etc/omve, system/var/lib/omve(/events), system/etc/openmediavault/config.xml and no
  backup.pass; `omve status` map all OK. fsarchiver image (method changed in the copy, then
  apply): 1.3 GB for 6 GB used, 0 file errors, excludes (Docker, /var/cache/omve,
  /snapraid.content*) taken.
- Levels (T11.10): system SSD wear 91 → red, in getAlerts, omve-alert logged the red alert (no
  mail in the profile); NVMe 91 → yellow only; backup warning → yellow; parity held → red.
- Grow flash (2nd NVMe mirror) + array 1 → 3 data disks in one apply, typed confirmations: 2
  mirrors, 3 MergerFS branches live, SnapRAID drives added, sync OK, sha256 equal. Then data 4 +
  parity 2 (vault-p2): 4 branches, `2-parity` line, content copy on every data disk + the SSD;
  SnapRAID asked once for `--force-full sync` (SnapRAID rule, README known issues); then OK, sha256
  equal.
- Reboot → 1 change: the map result file was counted as a change → fixed (ecc8c38: a run record,
  never a change); after that 0.
- Map fault (backups disk unmounted, empty `backups` folder on the SSD under it): plan [WARN],
  apply E-MAP-PLACE, nightly map warning (backup and parity failed too, as they should), SpyTower
  red `map:backups` (place words now translated, 55a2d6b); mounted back → apply 0, issue gone.
- Trap: the copy's `min_free: 50G` on 16 GiB VM disks made the first write into the array hang
  (mkdir in D state, mergerfs 2.42.0) instead of "disk full" → `min_free: 1G` in the copy for the
  test; README known issue.
- L3 fullrun: stage 1 rc 3, stage 2 rc 0, re-run 0, reboot 0, no failed units. L2 fullrun: first
  try stopped in stage 2 at Config.applyChanges of the just-installed Borg plugin (salt "none of
  the specified sources were found" for its own templates; not reproducible by hand) → that text
  is now Transient (retried); second try all green (stage 1 rc 3, stage 2 rc 0, re-run 0, reboot 0).
- Not checked here: SpyTower map card at 390 px (owner, by eye); USB refusal on real USB hardware
  (unit tests only: the VM has no USB disk).
- Container faults (owner copy, 2026-12-11): docker stop → info "stopped"; SIGKILL of the main
  process → yellow "Docker restarted it" (exit 137); a container exiting 1 → red "stopped with an
  error"; OOM (memory limit) → red "out of memory"; essential container frozen (SIGSTOP) → yellow
  "unhealthy" + red issue, omve-alert restarted it 7 s later ("SpyTower restarted it"), then
  "responds again". Found: a hand stop also logged "unhealthy" (Docker marks stopped containers
  unhealthy) → omve-events ignores health while a container is not running (test-events).
- SpyTower GPU tiles (2026-12-11): made-up AMD integrated + dedicated GPU shown as expected (owner
  checked by eye). Intel i915 support added (busy = time out of RC6 per GT, busiest GT): tested
  with a fake /sys/class/drm bound over the VM's (integrated with 2 GTs at 30/60 % → 60 %,
  dedicated on the legacy power/ path at 90 % → 90 %); not on real Intel hardware yet.
