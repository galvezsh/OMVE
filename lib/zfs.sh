# shellcheck shell=bash
# @file zfs.sh
# @brief ZFS plugin with the Proxmox kernel's built-in module, and the ARC limit.

OMVE_ZFS_MODPROBE="/etc/modprobe.d/zfs-omve.conf"

# @description ARC limit in bytes: config value or half of the RAM rounded to the nearest GiB (min 1).
arc_max_bytes() {
  local gib mem_kib
  if [[ -n "$OMVE_ARC_MAX_GIB" ]]; then
    gib=$OMVE_ARC_MAX_GIB
  else
    mem_kib=$(awk '/^MemTotal:/ {print $2}' /proc/meminfo)
    gib=$(( (mem_kib / 2 + 524288) / 1048576 ))
  fi
  (( gib >= 1 )) || gib=1
  echo $(( gib * 1073741824 ))
}

# @description Install the ZFS plugin and make sure no DKMS build is used (AC15).
setup_zfs() {
  title "ZFS"
  ensure_packages openmediavault-zfs
  if pkg_installed zfs-dkms; then
    die "zfs-dkms was installed: the plugin did not use the Proxmox kernel's ZFS"
  fi
  pkg_installed omv-zfs-provider-pve && ok "ZFS built into the Proxmox kernel (no DKMS)"
  run modprobe zfs
  ok "ZFS module loaded ($(cat /sys/module/zfs/version))"
}

# @description Limit the ARC now and on every boot (AC18).
setup_arc() {
  local bytes want current
  bytes=$(arc_max_bytes)
  want="options zfs zfs_arc_max=$bytes"
  if [[ "$(cat "$OMVE_ZFS_MODPROBE" 2>/dev/null)" != "$want" ]]; then
    printf '%s\n' "$want" > "$OMVE_ZFS_MODPROBE"
    run update-initramfs -u -k all
  fi
  current=$(cat /sys/module/zfs/parameters/zfs_arc_max)
  if [[ "$current" != "$bytes" ]]; then
    echo "$bytes" > /sys/module/zfs/parameters/zfs_arc_max
  fi
  ok "ZFS ARC cache limited to $(( bytes / 1073741824 )) GiB"
}
