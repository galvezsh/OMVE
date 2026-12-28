# Blocks: preflight and base (F2)
Reference implementation (0.18): `git show 8d6dc27:lib/preflight.sh`, `8d6dc27:lib/packages.sh`,
`8d6dc27:lib/kernel.sh`, `8d6dc27:lib/zfs.sh`, `8d6dc27:lib/memory.sh`, `8d6dc27:lib/sysdisk.sh`, `8d6dc27:omve`
(cmd_install, stage2). Port the behaviour, not the code. Every step: check() changes nothing.

## preflight (no steps that change anything; all checks run, then one PreflightError lists failures)
| Check | Pass when | Code |
|---|---|---|
| root | euid 0 (laptop: skipped) | E-PREFLIGHT-ROOT |
| os | /etc/os-release ID=debian, VERSION_ID=13, dpkg arch amd64 | E-PREFLIGHT-OS |
| omv | dpkg version of `openmediavault` starts with 8. | E-PREFLIGHT-OMV |
| compose plugin | `openmediavault-compose` NOT installed (it rewrites daemon.json) — hint: remove it in OMV first | E-PREFLIGHT-COMPOSE |
| docker.io | none of docker.io docker-compose docker-doc docker-buildx podman-docker installed (they conflict with Docker's packages): stop and name them; OMVE never removes them by itself | E-PREFLIGHT-DOCKERIO |
| system disk | the system disk transport (lsblk -dno TRAN) is usb → fail (no SMART, wears out); `--allow-usb-system-disk` (check/plan/apply, this run only, never implied by --yes) → [WARN] and pass | E-PREFLIGHT-USB |
| kvm | features.vms → `vmx|svm` in /proc/cpuinfo and /dev/kvm exists | E-PREFLIGHT-KVM |
| internet | HTTP answer (urllib, 10 s) from: deb.debian.org/debian/dists/trixie/Release, packages.openmediavault.org/public/dists/synchrony/InRelease, openmediavault-plugin-developers.github.io/packages/debian/dists/synchrony/InRelease, download.proxmox.com/debian/pve/dists/trixie/Release, download.docker.com/linux/debian/dists/trixie/Release | E-PREFLIGHT-NET |
| disks | every by-id name of storage.yaml exists under /dev/disk/by-id; none is the system disk | E-DISK-MISSING / E-DISK-SYSTEM |
| system disk | info only: device + transport (lsblk -dno TRAN) | — |
| profile | already validated before preflight (ProfileError stops earlier) | — |

## base
Order matters. Kernel stage first; everything after it needs the Proxmox kernel running.
| # | Step id | check (None when…) | apply | Notes / traps |
|---|---|---|---|---|
| 1 | base.apt-conf | /etc/apt/apt.conf.d/90omve has the 2 lines | write it | `DPkg::Lock::Timeout "600";` covers only the dpkg frontend lock; idle.wait covers the rest |
| 2 | base.self-install | /usr/local/lib/omve matches the running tree (sha256 of every file) | copy + symlink + /etc/omve/version | see core.md |
| 3 | base.omv-pending | `Config.isDirty` false | omv.apply_changes() | |
| 4 | base.upgrade | state.done has `base.upgrade` (once per install; later updates are the owner's job in OMV) | `omv-upgrade` | idle + retry |
| 5 | base.omv-extras | `openmediavault-omvextrasorg` installed | download https://github.com/OpenMediaVault-Plugin-Developers/packages/raw/master/install to a 0700 temp dir (urllib), log its sha256, run `bash ./install` in that dir, then `apt-get update` | fresh OMV has no curl; verify package installed after |
| 6 | base.omv-extras-docker-off | `omv-confdbadm read conf.system.omvextras` has `"docker": false` | `OmvExtras.set {"docker": false}` + apply_changes + `apt-get update` | OMVE owns the Docker repo; two sources with different Signed-By break apt |
| 7 | base.kernel-plugin | `openmediavault-kernel` installed | apt install | |
| 8 | base.pve-kernel | running kernel ends with `-pve` | `omv-installproxmox <ver>` (ver = kernel.pve_version or the `kernelversion="X.Y"` default parsed from /usr/sbin/omv-installproxmox; must match `^[6-9]\.[0-9]{1,2}$`); then raise NeedsReboot("Proxmox kernel") | if a proxmox-kernel-N package is already installed but not running → NeedsReboot without installing. Lock race happened here: idle + retry |
| 9 | base.upgrade-pve | state.done has `base.upgrade-pve` | `omv-upgrade` (the Proxmox repo brings grub/shim/lvm/smartmontools) | once, after booting the pve kernel |
| 10 | base.debian-kernels | no `linux-image-*`/`linux-headers-*` installed (dpkg-query Status) | `omv-removekernels` | only when running `-pve` (else E-VERIFY with hint) |
| 11 | base.zfs | `openmediavault-zfs` installed, `zfs-dkms` NOT installed, module loaded (/sys/module/zfs) | apt install openmediavault-zfs; modprobe zfs | zfs-dkms present → Fatal (plugin did not use the pve kernel ZFS) |
| 12 | base.arc | /etc/modprobe.d/zfs-omve.conf = `options zfs zfs_arc_max=<bytes>` and /sys/module/zfs/parameters/zfs_arc_max = bytes | write + `update-initramfs -u -k all` (only if the file changed) + echo bytes to the parameter | bytes = arc_max_gib or round(MemTotal/2 GiB), min 1 GiB |
| 13 | base.packages | every wanted package installed (or not available → warning, skipped) | apt install the missing ones | TOOLS fixed list: htop btop tmux iotop powertop lm-sensors hdparm hd-idle curl wget fastfetch sudo usbutils pciutils lshw ethtool python3-yaml xfsprogs gdisk acl attr jq; + extra_packages; + HW: amd64-microcode (AuthenticAMD) / intel-microcode (GenuineIntel); GPU vendor [1002:] → mesa-va-drivers vainfo; [8086:] → intel-media-va-driver vainfo (from `lspci -nn` vga/display/3d) |
| 14 | base.zram | /etc/systemd/zram-generator.conf = `[zram0]` / `zram-size = ram * 50 / 100` / `compression-algorithm = zstd` / `swap-priority = 100`, and /dev/zram0 in /proc/swaps | install systemd-zram-generator; write; daemon-reload; stop dev-zram0.swap + systemd-zram-setup@zram0 (ignore errors), reset-failed, `echo 1 > /sys/block/zram0/reset` if not swapping, start systemd-zram-setup@zram0 then dev-zram0.swap | ZRAM start race fixed in 0.18 this way (keep it) |
| 15 | base.writecache | wanted = system.writecache (true | false, default false; `auto` removed in 0.20). Wanted on: plugin installed, conf.service.writecache enable=true + flush_daily=true, applied (state `writecache_applied` = sha256 of that json). Wanted off: plugin not installed, or installed with enable=false and applied | on: install; `omv-confdbadm update conf.service.writecache <json>`; `omv-salt deploy run writecache`; state. Off with the plugin installed: same with enable=false (never uninstalled by OMVE) | any change → reboot ADVISED at the end of the run (not required). Off = logs survive a power cut (no UPS) |
| 16 | base.care.swap | no active swap partition on the system disk; fstab lines commented; GPT attr 63 set; RESUME=none | swapoff; comment fstab line (`# omve: system disk swap turned off`); `sfdisk --part-attrs <disk> <n> <attrs>,63`; /etc/initramfs-tools/conf.d/resume = `RESUME=none` + update-initramfs | partition kept |
| 17 | base.care.noatime | fstab `/` options contain noatime | edit fstab (keep a backup /etc/fstab.omve-bak once), daemon-reload, `mount -o remount,noatime /` | |
| 18 | base.care.journald | /etc/systemd/journald.conf.d/60-omve.conf = `[Journal]` SystemMaxUse=64M RuntimeMaxUse=64M | write + restart systemd-journald | |
| 19 | base.care.efi | BIOS boot → skip (warn); debconf `grub-efi-amd64 grub2/force_efi_extra_removable` true and /boot/efi/EFI/BOOT/BOOTX64.EFI exists | debconf-set-selections + `dpkg-reconfigure -f noninteractive grub-efi-amd64` | |

Verify of the block (VM): `uname -r` ends -pve; `zfs version`; ARC param; zram swap; re-run = 0 changes.
Race test (testing.md): an `apt-get update && sleep 60 && apt-get install -y cowsay` started just
before `omve apply` must not break steps 4-9.
