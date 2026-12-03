# Plan — Block 8
- Profile: profiles/defaults.yaml `system:` (replaces `usb:`), example.yaml, profile_check.py,
  config.sh (OMVE_SYS_CARE, OMVE_JOURNAL_MAX, OMVE_WRITECACHE_FLUSH_DAILY, OMVE_MIRROR_*).
- lib/usb.sh → lib/sysdisk.sh (care for any system disk; disable_usb_swap → disable_disk_swap
  in memory.sh); preflight: usb_care_enabled → care_enabled (profile only).
- lib/mirror.sh (Block 8): checks, prepare (sgdisk: 1 = ESP 512 MiB EF00 vfat "OMVE-ESP",
  2 = rest 8300 ext4 label "omve-mirror"), writes /etc/omve/mirror.conf (DISK, EVERY, WARN),
  installs sbin/omve-mirror → /usr/local/sbin/omve-mirror and /etc/systemd/system/
  omve-mirror.{service,timer} (OnBootSec 15min, OnUnitInactiveSec EVERY; Nice 10, IO idle),
  starts the first sync in the background. Command `omve system-mirror`.
- sbin/omve-mirror (standalone Bash, installed on the server): `sync` = flock /run/omve-mirror.lock;
  checks (present, not the root disk, labels ours, not mounted); mount mirror root on
  /run/omve/mirror/dst; read-only bind of / on /run/omve/mirror/src (shows the real disk under
  writecache's tmpfs); rsync -aHAXx --numeric-ids --delete --stats -i, excluding /etc/fstab,
  /boot/grub/grub.cfg, /boot/efi/*, /lost+found; fstab = main's with both UUIDs replaced; when
  boot files changed (or grub.cfg/loader missing): mount mirror ESP, bind /dev /proc /sys, chroot
  grub-install --removable --no-nvram + update-grub; check; status JSON /var/lib/omve/mirror.json
  (0644: no secrets); logger -t omve-mirror. `status` prints the JSON.
- Plugin 0.18.0: omve.inc sysDisk() in getOverview (`system`), mirror issues in issues();
  omve.js card at the end of Resumen; lang keys (6 languages); th_autostart text; Discos header.
- Versions: OMVE 0.11.0. Tools already on OMV: rsync, sgdisk, mkfs.vfat (dosfstools), grub.
## Risks
- First sync of ~5 GB on a slow stick can take long (small files): runs in the background.
- GRUB core image embeds the root UUID → the mirror needs its own grub-install (chroot), not a copy.
