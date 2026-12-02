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
  title "Fase 1: kernel de Proxmox"
  info "Actualizando el sistema (omv-upgrade)..."
  run omv-upgrade
  ok "Sistema actualizado"
  install_omvextras
  omv_apply
  ensure_packages openmediavault-kernel

  if running_pve_kernel; then
    ok "Ya se está usando un kernel de Proxmox ($(uname -r))"
    return 0
  fi
  if pve_kernel_installed; then
    ok "Kernel de Proxmox ya instalado (falta arrancar con él)"
    return 0
  fi
  local ver="${OMVE_PVE_KERNEL:-$(pve_default_version)}"
  [[ "$ver" =~ ^[6-9]\.[0-9]{1,2}$ ]] || die "Versión de kernel de Proxmox no válida: '$ver'"
  info "Instalando el kernel de Proxmox $ver con omv-installproxmox..."
  run omv-installproxmox "$ver"
  pve_kernel_installed || die "omv-installproxmox terminó pero no hay kernel de Proxmox instalado"
  ok "Kernel de Proxmox $ver instalado y puesto por defecto en el arranque"
}

# @description Stage 2: refuse to go on unless booted on Proxmox, then remove Debian kernels (AC13, AC14).
stage2_kernel() {
  title "Fase 2: kernels"
  running_pve_kernel || die "El kernel en uso ($(uname -r)) no es de Proxmox. No se quita ningún kernel.
       Reinicia y elige el kernel de Proxmox en el arranque."
  ok "Arrancado con el kernel de Proxmox $(uname -r)"
  # omv-installproxmox adds the Proxmox repo after stage 1's upgrade: its packages (grub, shim,
  # lvm, smartmontools...) are pending now. Upgrade once, so the server starts up to date.
  if [[ "$(state_get STAGE2_DONE)" != "1" ]]; then
    info "Actualizando con el repositorio de Proxmox ya activo (omv-upgrade)..."
    run omv-upgrade
    ok "Sistema al día"
  fi
  local pkgs
  pkgs=$(debian_kernel_packages)
  if [[ -z "$pkgs" ]]; then
    ok "No quedan kernels de Debian"
  else
    info "Quitando kernels de Debian: $(echo "$pkgs" | tr '\n' ' ')"
    run omv-removekernels
    [[ -z "$(debian_kernel_packages)" ]] || die "Siguen instalados kernels de Debian"
    ok "Kernels de Debian quitados"
  fi
}
