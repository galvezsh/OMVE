# Block 1 — Plan

Architecture: see AGENTS.md (Bash core library + thin `omve` command).

## Files
| File | Role |
|---|---|
| `omve` | entry: flags, config loading, logging, dispatch `install` / `status` |
| `omve.conf` | defaults (committed) |
| `lib/common.sh` | output (ok/warn/fail), log, `run`, `ask`, state file, apt helpers |
| `lib/preflight.sh` | AC1–AC8 checks, system-disk/USB detection |
| `lib/kernel.sh` | stage 1 PVE kernel, stage 2 Debian kernel removal |
| `lib/packages.sh` | omv-extras Docker repo, plugins, tools, HW-specific packages |
| `lib/zfs.sh` | ZFS plugin (pve provider), ARC limit |
| `lib/memory.sh` | ZRAM (systemd-zram-generator), disk swap handling |
| `lib/usb.sh` | writecache settings, noatime, journald cap, EFI removable path |

## Interfaces
- `omve install [--reboot] [--yes]` — runs the next pending stage; re-entrant.
- `omve status` — read-only report of every check (used for tests).
- Config: `omve.conf`, then `omve.local.conf` (same dir) or `/etc/omve/omve.conf` override.
- State: `/var/lib/omve/state` (KEY=VALUE): `STAGE1_DONE`, `STAGE1_BOOT_ID`, `STAGE2_DONE`.
  Reboot pending = `STAGE1_DONE=1` and current `/proc/sys/kernel/random/boot_id` equals
  `STAGE1_BOOT_ID`.
- Log: `/var/log/omve/omve.log` (all output, timestamped).

## Versions and docs (checked live on test VM and real server, 2026-11-28)
- OMV 8.7.1 (VM) / 8.5.5 (server), codename synchrony; omv-extras 8.0.4; Debian 13.
- System update: `omv-upgrade` (OMV wrapper) instead of raw apt dist-upgrade.
- `omv-installproxmox <X.Y>`: default version hardcoded in the script (`kernelversion="6.17"`);
  invalid/empty arg falls back to it with a warning → OMVE passes the parsed default.
- `omv-removekernels`: purges every linux-image/linux-headers/linux-base package, GRUB_DEFAULT=0.
- openmediavault-zfs Depends: `omv-zfs-provider-pve | omv-zfs-provider-dkms | zfs-dkms`.
- Docker repo: `conf.system.omvextras` `{"docker": false}` by default; enable with
  `omv-rpc -u admin OmvExtras set '{"docker":true}'` (runs `omv-aptclean repos`), then apt update.
  Without it docker-ce has no candidate and the compose plugin cannot install.
- writecache 8.3.1: confdb `conf.service.writecache`, created with enable=1, tmpfs 25 %,
  flush only on shutdown. OMVE sets `flush_daily=1` with `omv-confdbadm update`, then
  `omv-salt deploy run writecache`; overlays take effect after reboot.
- ZRAM: `systemd-zram-generator` 1.2.1 (`/etc/systemd/zram-generator.conf`, unit
  `systemd-zram-setup@zram0`). `zram-tools` not used.
- Packages available in trixie: mesa-va-drivers, vainfo, intel-media-va-driver, hd-idle,
  fastfetch, btop. `amdgpu-top` is NOT in the repos (was a manual .deb) → skipped with a note.
- OMV installer: swap partition on the system disk; `grub2/force_efi_extra_removable=true`.

## Risks
- `omv-installproxmox` purges `firmware-amd-graphics` (pve-firmware replaces it).
- Removing kernels while not on pve would leave no bootable kernel → hard stop (AC13).
- The compose plugin starts Docker on the USB (`/var/lib/docker`, empty): Block 3 stops it.
- writecache keeps logs in RAM: a power cut loses logs since the last flush (daily flush).
