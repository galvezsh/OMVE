# shellcheck shell=bash
# @file sysdisk.sh
# @brief Care for the system disk (USB stick, SSD, NVMe or HDD): fewer writes and a portable
#   boot path. Fewer writes also let a hard disk stay stopped longer.

OMVE_JOURNALD_CONF="/etc/systemd/journald.conf.d/60-omve.conf"

# @description writecache: enabled, with daily flush if configured (AC19).
setup_writecache() {
  pkg_installed openmediavault-writecache || ensure_packages openmediavault-writecache
  local cfg new hash
  cfg=$(omv-confdbadm read conf.service.writecache)
  new=$(jq -c --argjson daily "${OMVE_WRITECACHE_FLUSH_DAILY:-0}" \
    '.enable = true | .flush_daily = ($daily == 1)' <<< "$cfg")
  if [[ "$(jq -S . <<< "$cfg")" != "$(jq -S . <<< "$new")" ]]; then
    run omv-confdbadm update conf.service.writecache "$new"
  fi
  # Deploy only when the stored config differs from the last one applied.
  hash=$(jq -S . <<< "$new" | md5sum | cut -d' ' -f1)
  if [[ "$(state_get WRITECACHE_APPLIED)" != "$hash" ]]; then
    omv_deploy writecache
    state_set WRITECACHE_APPLIED "$hash"
    # shellcheck disable=SC2034  # read by omve after Block 1
    OMVE_REBOOT_ADVISED=1
  fi
  ok "writecache on (logs and caches in RAM; flushed at power-off$( (( OMVE_WRITECACHE_FLUSH_DAILY )) && echo " and daily"))"
}

# @description Mount the root filesystem with noatime (AC21).
setup_noatime() {
  if grep -qw noatime <<< "$(awk '$2 == "/" && $1 !~ /^#/ {print $4}' /etc/fstab)"; then
    ok "System mounted with noatime"
    return 0
  fi
  sed -i -E '/^[^#]/ s|^([^[:space:]]+[[:space:]]+/[[:space:]]+[^[:space:]]+[[:space:]]+)([^[:space:]]+)|\1noatime,\2|' /etc/fstab
  run systemctl daemon-reload
  run mount -o remount,noatime /
  ok "System mounted with noatime (fstab updated)"
}

# @description Cap the journal size so it never fills the RAM overlay (AC22).
setup_journald() {
  local want
  want=$(printf '%s\n' "[Journal]" "SystemMaxUse=${OMVE_JOURNAL_MAX}" "RuntimeMaxUse=${OMVE_JOURNAL_MAX}")
  if [[ "$(cat "$OMVE_JOURNALD_CONF" 2>/dev/null)" != "$want" ]]; then
    mkdir -p "$(dirname "$OMVE_JOURNALD_CONF")"
    printf '%s\n' "$want" > "$OMVE_JOURNALD_CONF"
    run systemctl restart systemd-journald
  fi
  ok "System journal limited to $OMVE_JOURNAL_MAX"
}

# @description Keep the removable EFI boot path so a copy of the disk boots anywhere (AC23).
setup_efi_removable() {
  if [[ ! -d /sys/firmware/efi ]]; then
    warn "BIOS/legacy boot: the removable EFI path does not apply"
    return 0
  fi
  if ! grep -q 'force_efi_extra_removable: true' <<< "$(debconf-show grub-efi-amd64 2>/dev/null || true)"; then
    echo "grub-efi-amd64 grub2/force_efi_extra_removable boolean true" | debconf-set-selections
    run dpkg-reconfigure -f noninteractive grub-efi-amd64
  fi
  if [[ -f /boot/efi/EFI/BOOT/BOOTX64.EFI ]]; then
    ok "Removable EFI boot path present (EFI/BOOT/BOOTX64.EFI)"
  else
    die "/boot/efi/EFI/BOOT/BOOTX64.EFI is missing after reconfiguring GRUB"
  fi
}

# @description Apply every care step for the system disk, or explain why not.
system_disk_care() {
  title "System disk care"
  if ! care_enabled; then
    ok "system.care: false: the system disk is left as OMV installed it"
    return 0
  fi
  setup_writecache
  disable_disk_swap
  setup_noatime
  setup_journald
  setup_efi_removable
}
