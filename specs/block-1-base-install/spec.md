# Block 1 — Base install (programs + USB-friendly system)
Status: done

## Blocks overview
- Block 1 (`omve install`, stage 1 + reboot + stage 2): programs, kernel, ZFS, memory, USB care.
- Block 2 (`omve install`): admin user, service users, `media` group, SSH keys only.
- Block 3 (`omve install`): Docker engine hardened, left stopped until Block 4.
- Manual: user creates/imports pools, datasets and shared folders in the OMV web UI.
- Block 4 (`omve apps`): pick shared folders, move Docker data there, permissions, deploy stacks.

## Goal
After a fresh manual install of OpenMediaVault 8 + omv-extras on a USB stick, one command
prepares the base system the OMV way (visible in the web UI) and protects the USB from wear.

## Manual steps before OMVE (README)
1. Install OMV 8 from the official ISO on the system USB stick, data disks unplugged.
2. Update the system and install omv-extras with its official script, then reboot.

## User stories
- As the server owner, I want one command to prepare a fresh OMV, so that rebuilding is fast and
  always identical.
- As the server owner, I want the script to refuse unsupported machines, so that it never leaves
  a half-configured system.
- As the server owner, I want the system USB to be written as little as possible, so that it
  lasts for years.

## Acceptance criteria
### Preflight (nothing is changed if any check fails)
- AC1: If not run as root, it stops with a clear message.
- AC2: If the OS is not Debian 13 on amd64, it stops.
- AC3: If OpenMediaVault is not installed or its version is not 8.x, it stops.
- AC4: If omv-extras is not installed, it stops and says how to install it.
- AC5: If the CPU has no hardware virtualization (VT-x / AMD-V) or it is disabled in the BIOS
  (/dev/kvm missing), it stops and explains how to enable it.
- AC6: If the Debian, OMV, omv-extras or Proxmox repositories are unreachable, it stops.
- AC7: Every check prints OK/FAIL in plain words before anything is changed.
- AC8: It detects whether the system disk is on USB and says so; USB care (AC19–AC23) applies
  only then, unless forced in config.

### Stage 1 — Proxmox kernel
- AC9: It updates the system and installs the openmediavault-kernel plugin.
- AC10: It installs the Proxmox kernel with the plugin's own tool (version from config; the
  plugin default if unset) and sets it as default; the kernel shows in the web UI.
- AC11: It records that a reboot is pending and asks before rebooting (`--reboot` skips the
  question).
- AC12: If run again before rebooting, it only says a reboot is pending and changes nothing.

### Stage 2 — after reboot
- AC13: If the running kernel is not a Proxmox one, it stops without removing any kernel.
- AC14: It removes the Debian kernels with the plugin's own tool.
- AC15: It installs the ZFS plugin using the Proxmox kernel's built-in ZFS (no DKMS build).
- AC16: It installs the plugins listed in config. Default: kvm, compose (brings cterm),
  writecache, backup. sharerootfs is not requested, but kvm and compose hard-depend on it, so it
  gets installed; OMVE never creates shared folders on the system disk (Block 4).
- AC17: It installs the extra tools listed in config (default: htop, btop, tmux, iotop,
  powertop, lm-sensors, hdparm, hd-idle, curl, wget, fastfetch, sudo, usbutils, pciutils,
  lshw, ethtool) plus CPU/GPU ones detected automatically (AMD: amd64-microcode, amdgpu-top,
  mesa-va-drivers, vainfo; Intel: intel-microcode, intel-media-va-driver, vainfo).
- AC18: ARC max = half of RAM rounded to the nearest GiB (7.5 GiB → 4 GiB), overridable;
  applied now and after every reboot.

### USB care (only when the system is on USB)
- AC19: writecache plugin enabled: logs, rrd, apt caches and other busy folders live in RAM and
  are synced to the USB periodically and at shutdown.
- AC20: ZRAM is the only swap (zstd, default 50 % of RAM, configurable); the disk swap
  partition the OMV installer created on the USB is turned off and removed from fstab
  (the partition itself is left untouched).
- AC21: The system partition is mounted with `noatime`.
- AC22: The journal size is capped (default 64 MiB) so it cannot fill the RAM overlay.
- AC23: The removable-media EFI boot path (EFI/BOOT/BOOTX64.EFI) is present and kept updated,
  so a cloned USB boots on any machine without NVRAM entries.

When the system is NOT on USB, ZRAM is still set up but with higher priority than the disk
swap, which is kept.

### General
- AC24: At the end it prints a summary of what was done and what comes next (Block 2).
- AC25: Running it again when everything is done changes nothing and reports all OK.
- AC26: Every action is logged with date and result in a log file on the server.
- AC27: It never touches data disks, pools, shares, users, SSH or Docker settings.

## Out of scope
Blocks 2–4. hd-idle is installed but configured in Block 4 (it depends on the disks).

## Decisions on optional plugins
- None added now. 2fa-totp maybe later, only if 2FA covers both web UI and SSH together.
- usbbackup does not image the system USB (it syncs shared folders to a plugged disk); the
  system USB image (dd/fsarchiver) is the job of the `backup` plugin, already in AC16.
- filebrowser and wireguard: decided in Block 4; containers preferred for easy migration.
- cputemp not needed (lm-sensors already feeds the OMV dashboard). resetperms, nut: no.

## Change 2026-11-29 (review): second upgrade in stage 2
omv-installproxmox adds the Proxmox repo after stage 1's omv-upgrade, so a fresh install
ended with ~23 pending updates (grub, shim, lvm2, smartmontools, rrdtool... in +pmx/+pve
builds, plus backports). Stage 2 now runs `omv-upgrade` once (only while STAGE2_DONE != 1),
right after checking the Proxmox kernel and before removing the Debian kernels; re-runs never
upgrade by surprise. Checked on the VM: upgrade + reboot boots fine (pve kernel, pools, docker,
libvirt, nginx, smbd), removable EFI path still there.
