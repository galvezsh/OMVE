# shellcheck shell=bash
# @file memory.sh
# @brief ZRAM swap and disk swap handling.

OMVE_ZRAM_CONF="/etc/systemd/zram-generator.conf"

# @description Set up ZRAM as compressed swap with top priority (AC20).
setup_zram() {
  title "ZRAM"
  ensure_packages systemd-zram-generator
  local want
  want=$(printf '%s\n' "[zram0]" "zram-size = ram * ${OMVE_ZRAM_PERCENT} / 100" \
    "compression-algorithm = zstd" "swap-priority = 100")
  if [[ "$(cat "$OMVE_ZRAM_CONF" 2>/dev/null)" != "$want" ]] || ! grep -q '^/dev/zram0 ' /proc/swaps; then
    printf '%s\n' "$want" > "$OMVE_ZRAM_CONF"
    run systemctl daemon-reload
    # The package's own start may still be running (or was cut half-way): stop it and reset the
    # device, or the new start fails with "Can't change algorithm for initialized device".
    systemctl stop dev-zram0.swap systemd-zram-setup@zram0.service 2>/dev/null || true
    systemctl reset-failed systemd-zram-setup@zram0.service 2>/dev/null || true
    if [[ -w /sys/block/zram0/reset ]] && ! grep -q '^/dev/zram0 ' /proc/swaps; then echo 1 > /sys/block/zram0/reset; fi
    run systemctl start systemd-zram-setup@zram0.service
  fi
  run systemctl start dev-zram0.swap
  if grep -q zram0 <<< "$(swapon --show=NAME --noheadings)"; then
    ok "ZRAM on: $(swapon --show=NAME,SIZE --noheadings | awk '$1 == "/dev/zram0" {print $2}') zstd, priority 100"
  else
    die "ZRAM did not turn on (check: systemctl status systemd-zram-setup@zram0)"
  fi
}

# @description Swap partitions on the system disk, active or not (by filesystem type).
system_disk_swap_parts() {
  lsblk -lnpo NAME,FSTYPE "/dev/$(system_disk)" | awk '$2 == "swap" {print $1}'
}

# @description Turn off disk swap on the system disk for good (AC20): ZRAM is the swap. Three things activate it:
#   fstab, systemd-gpt-auto-generator (GPT swap type) and the initramfs RESUME setting.
disable_disk_swap() {
  local dev uuid disk partn attrs found=0
  disk="/dev/$(system_disk)"
  for dev in $(system_disk_swap_parts); do
    found=1
    uuid=$(blkid -s UUID -o value "$dev")
    partn=$(lsblk -no PARTN "$dev" | tr -d ' ')
    if grep -q "^$dev " <<< "$(cat /proc/swaps)"; then run swapoff "$dev"; fi
    # fstab: comment the line out.
    if [[ -n "$uuid" ]] && grep -q "^UUID=${uuid}[[:space:]]" /etc/fstab; then
      sed -i "s|^\(UUID=${uuid}[[:space:]].*\)$|# omve: system disk swap turned off\n# \1|" /etc/fstab
    fi
    if grep -q "^${dev}[[:space:]]" /etc/fstab; then
      sed -i "s|^\(${dev}[[:space:]].*\)$|# omve: system disk swap turned off\n# \1|" /etc/fstab
    fi
    # GPT attribute 63 (no-auto): systemd-gpt-auto-generator then ignores the partition.
    attrs=$(sfdisk --part-attrs "$disk" "$partn" 2>/dev/null || true)
    if ! grep -qw '63' <<< "$attrs"; then
      run sfdisk --no-reread --no-tell-kernel --part-attrs "$disk" "$partn" "${attrs:+$attrs,}63"
    fi
    # initramfs: stop trying to resume from that swap.
    if [[ -n "$uuid" ]] && grep -q "$uuid" /etc/initramfs-tools/conf.d/resume 2>/dev/null; then
      printf 'RESUME=none\n' > /etc/initramfs-tools/conf.d/resume
      run update-initramfs -u -k all
    fi
    ok "System disk swap ($dev) turned off for good (fstab, GPT no-auto, RESUME); the partition is kept"
  done
  (( found )) || ok "No swap on the system disk"
}
