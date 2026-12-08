# shellcheck shell=bash
# @file kernel.sh
# @brief Proxmox kernel: install (stage 1) and removal of Debian kernels (stage 2).

# @description True if the running kernel is a Proxmox one.
running_pve_kernel() { [[ "$(uname -r)" == *-pve ]]; }

# @description Default kernel version hardcoded in the plugin's omv-installproxmox.
pve_default_version() {
  sed -n 's/^ *kernelversion="\([0-9.]*\)".*/\1/p' /usr/sbin/omv-installproxmox | head -n 1
}

# @description True if any Proxmox kernel package is installed.
pve_kernel_installed() {
  grep -q '^install ok installed proxmox-kernel-[0-9]' <<< "$(dpkg-query -W -f='${Status} ${Package}\n' 'proxmox-kernel-*' 2>/dev/null || true)"
}

# @description Installed Debian kernel/header packages.
debian_kernel_packages() {
  dpkg-query -W -f='${Status} ${Package}\n' 'linux-image-*' 'linux-headers-*' 2>/dev/null \
    | awk '/^install ok installed/ {print $4}'
}

# @description Stage 1: update the system and install the Proxmox kernel (AC9, AC10).
stage1_kernel() {
  title "Stage 1: Proxmox kernel"
  info "Updating the system (omv-upgrade)..."
  run omv-upgrade
  ok "System updated"
  install_omvextras
  omv_apply
  ensure_packages openmediavault-kernel

  if running_pve_kernel; then
    ok "A Proxmox kernel is already in use ($(uname -r))"
    return 0
  fi
  if pve_kernel_installed; then
    ok "Proxmox kernel already installed (boot into it next)"
    return 0
  fi
  local ver="${OMVE_PVE_KERNEL:-$(pve_default_version)}"
  [[ "$ver" =~ ^[6-9]\.[0-9]{1,2}$ ]] || die "Invalid Proxmox kernel version: '$ver'"
  info "Installing the Proxmox kernel $ver with omv-installproxmox..."
  run omv-installproxmox "$ver"
  pve_kernel_installed || die "omv-installproxmox ended but no Proxmox kernel is installed"
  ok "Proxmox kernel $ver installed and set as the boot default"
}

# @description Stage 2: refuse to go on unless booted on Proxmox, then remove Debian kernels (AC13, AC14).
stage2_kernel() {
  title "Stage 2: kernels"
  running_pve_kernel || die "The running kernel ($(uname -r)) is not a Proxmox one. No kernel is removed.
       Reboot and pick the Proxmox kernel at boot."
  ok "Booted with the Proxmox kernel $(uname -r)"
  # omv-installproxmox adds the Proxmox repo after stage 1's upgrade: its packages (grub, shim,
  # lvm, smartmontools...) are pending now. Upgrade once, so the server starts up to date.
  if [[ "$(state_get STAGE2_DONE)" != "1" ]]; then
    info "Updating with the Proxmox repository now active (omv-upgrade)..."
    run omv-upgrade
    ok "System up to date"
  fi
  local pkgs
  pkgs=$(debian_kernel_packages)
  if [[ -z "$pkgs" ]]; then
    ok "No Debian kernels left"
  else
    info "Removing Debian kernels: $(echo "$pkgs" | tr '\n' ' ')"
    run omv-removekernels
    [[ -z "$(debian_kernel_packages)" ]] || die "Debian kernels are still installed"
    ok "Debian kernels removed"
  fi
}
