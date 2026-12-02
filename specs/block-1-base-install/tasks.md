# Block 1 — Tasks

- [x] T1: `omve`, `omve.conf`, `lib/common.sh`: config, log, state, `status`/`install` skeleton
  (AC26). Check: `bash -n`, shellcheck, `omve --help` on VM.
- [x] T2: `lib/preflight.sh` (AC1–AC8). Check: `omve status` on VM all OK; as non-root fails.
- [x] T3: `lib/kernel.sh` stage 1 + reboot handling (AC9–AC12). Check: on VM, pve kernel shown
  in GRUB default, re-run says reboot pending.
- [x] T4: stage 2 kernel removal guard (AC13–AC14). Check: after reboot `uname -r` ends -pve,
  no linux-image-* left.
- [x] T5: `lib/zfs.sh` (AC15, AC18). Check: omv-zfs-provider-pve installed, no zfs-dkms,
  `modprobe zfs`, arc max = 4 GiB on 8 GiB VM.
- [x] T6: `lib/packages.sh` (AC16–AC17). Check: plugins listed by dpkg, tools present.
- [x] T7: `lib/memory.sh` + `lib/usb.sh` (AC19–AC23). Check: `swapon` shows only zram, fstab
  noatime, journald drop-in, BOOTX64.EFI present, writecache overlays after reboot.
- [x] T8: summary + idempotence (AC24, AC25, AC27). Check: second full run reports all OK and
  changes nothing.
- [x] T9: full run from snapshot `limpio-ssh` end to end; update README.

All checked on VM `omve-test` (2026-11-28): full run from `limpio-ssh`, reboot, second run
changes no file. Not checked: shellcheck (not installed on the laptop).
