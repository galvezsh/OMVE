# shellcheck shell=bash
# @file preflight.sh
# @brief Preflight checks (never change anything) and system disk detection.

OMVE_REPO_URLS=(
  "http://deb.debian.org/debian/dists/trixie/Release"
  "https://packages.openmediavault.org/public/dists/synchrony/InRelease"
  "https://openmediavault-plugin-developers.github.io/packages/debian/dists/synchrony/InRelease"
  "http://download.proxmox.com/debian/pve/dists/trixie/Release"
  "https://download.docker.com/linux/debian/dists/trixie/Release"
)

# @description Disk (e.g. sdg) that holds the root filesystem.
system_disk() {
  local src
  src=$(findmnt -no SOURCE /)
  lsblk -no PKNAME "$src" 2>/dev/null | head -n 1
}

# @description Transport of the system disk (usb, sata, nvme...).
system_disk_tran() { lsblk -dno TRAN "/dev/$(system_disk)" 2>/dev/null | tr -d ' '; }

# @description True when the low-write care of the system disk must be applied (profile
#   system.care, any kind of disk: USB, SSD, NVMe or HDD).
care_enabled() { [[ "$OMVE_SYS_CARE" == "true" ]]; }

# @description True if the URL answers at all (any HTTP status). wget: curl is not on a fresh OMV.
# @arg $1 string URL.
# @exitcode 0 Any HTTP answer.
url_reachable() {
  local out
  out=$(wget --spider -S --timeout=10 --tries=1 "$1" 2>&1 || true)
  grep -q 'HTTP/' <<< "$out"
}

# @description AC1: must run as root.
check_root() {
  if (( EUID == 0 )); then ok "Ejecutado como root"
  else fail "Hay que ejecutarlo como root (entra como root o usa: sudo $0)"; fi
}

# @description AC2: Debian 13 on amd64.
check_os() {
  local id ver arch
  id=$(. /etc/os-release && echo "$ID"); ver=$(. /etc/os-release && echo "$VERSION_ID")
  arch=$(dpkg --print-architecture)
  if [[ "$id" == "debian" && "$ver" == "13" && "$arch" == "amd64" ]]; then
    ok "Debian 13 de 64 bits (amd64)"
  else
    fail "Sistema no soportado: $id $ver ($arch). OMVE necesita Debian 13 amd64"
  fi
}

# @description AC3: OpenMediaVault 8.x installed.
check_omv() {
  local v
  v=$(dpkg-query -W -f='${Version}' openmediavault 2>/dev/null || true)
  if [[ "$v" == 8.* ]]; then ok "OpenMediaVault $v"
  elif [[ -z "$v" ]]; then fail "OpenMediaVault no está instalado. Instálalo desde la ISO oficial de OMV 8"
  else fail "OpenMediaVault $v no soportado: OMVE necesita la versión 8"; fi
}

# @description Report whether omv-extras is installed (OMVE installs it when missing).
check_omvextras() {
  if pkg_installed openmediavault-omvextrasorg; then
    ok "omv-extras $(dpkg-query -W -f='${Version}' openmediavault-omvextrasorg)"
  else
    ok "omv-extras no está instalado: lo instalará OMVE"
  fi
}

# @description AC5: hardware virtualization present and enabled.
check_virtualization() {
  if ! grep -Eqw 'vmx|svm' /proc/cpuinfo; then
    fail "La CPU no muestra virtualización (Intel VT-x / AMD-V)."
    info "Actívala en la BIOS/UEFI (Intel Virtualization Technology o SVM Mode) y vuelve a intentarlo."
  elif [[ ! -e /dev/kvm ]]; then
    fail "La CPU tiene virtualización pero está desactivada (no existe /dev/kvm)."
    info "Actívala en la BIOS/UEFI (Intel Virtualization Technology o SVM Mode)."
  else
    ok "Virtualización por hardware activa (/dev/kvm)"
  fi
}

# @description AC6: repositories reachable.
check_internet() {
  local url bad=0
  for url in "${OMVE_REPO_URLS[@]}"; do
    url_reachable "$url" || { fail "Sin acceso a ${url%%/dists*}"; bad=1; }
  done
  (( bad )) || ok "Acceso a los repositorios (Debian, OMV, omv-extras, Proxmox, Docker)"
}

# @description AC8: report where the system lives and whether the disk care applies.
check_system_disk() {
  local disk tran
  disk=$(system_disk); tran=$(system_disk_tran)
  if care_enabled; then
    ok "Sistema en /dev/$disk (${tran:-desconocido}): se aplicarán los cuidados para escribir poco"
  else
    ok "Sistema en /dev/$disk (${tran:-desconocido}): sin cuidados (system.care: false)"
  fi
}

# @description Run every preflight check; stop if any failed (AC7).
preflight() {
  title "Comprobaciones previas"
  OMVE_FAILURES=0
  check_root
  (( EUID == 0 )) || die "No se ha cambiado nada."
  check_os
  check_omv
  check_omvextras
  check_virtualization
  check_internet
  check_system_disk
  (( OMVE_FAILURES == 0 )) || die "$OMVE_FAILURES comprobación(es) fallida(s). No se ha cambiado nada."
}
