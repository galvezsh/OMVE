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
  if (( EUID == 0 )); then ok "Running as root"
  else fail "Must run as root (log in as root or use: sudo $0)"; fi
}

# @description AC2: Debian 13 on amd64.
check_os() {
  local id ver arch
  id=$(. /etc/os-release && echo "$ID"); ver=$(. /etc/os-release && echo "$VERSION_ID")
  arch=$(dpkg --print-architecture)
  if [[ "$id" == "debian" && "$ver" == "13" && "$arch" == "amd64" ]]; then
    ok "Debian 13 64-bit (amd64)"
  else
    fail "Unsupported system: $id $ver ($arch). OMVE needs Debian 13 amd64"
  fi
}

# @description AC3: OpenMediaVault 8.x installed.
check_omv() {
  local v
  v=$(dpkg-query -W -f='${Version}' openmediavault 2>/dev/null || true)
  if [[ "$v" == 8.* ]]; then ok "OpenMediaVault $v"
  elif [[ -z "$v" ]]; then fail "OpenMediaVault is not installed. Install it from the official OMV 8 ISO"
  else fail "OpenMediaVault $v not supported: OMVE needs version 8"; fi
}

# @description Report whether omv-extras is installed (OMVE installs it when missing).
check_omvextras() {
  if pkg_installed openmediavault-omvextrasorg; then
    ok "omv-extras $(dpkg-query -W -f='${Version}' openmediavault-omvextrasorg)"
  else
    ok "omv-extras is not installed: OMVE will install it"
  fi
}

# @description AC5: hardware virtualization present and enabled (only when the profile turns
#   virtual machines on, spec 0.13 AC3).
check_virtualization() {
  if [[ "$(cfg '.virtualization.enabled')" != "true" ]]; then
    ok "Virtual machines turned off in the profile: KVM is not installed"
  elif ! grep -Eqw 'vmx|svm' /proc/cpuinfo; then
    fail "The CPU shows no virtualization (Intel VT-x / AMD-V)."
    info "Turn it on in the BIOS/UEFI (Intel Virtualization Technology or SVM Mode) and try again."
  elif [[ ! -e /dev/kvm ]]; then
    fail "The CPU has virtualization but it is off (no /dev/kvm)."
    info "Turn it on in the BIOS/UEFI (Intel Virtualization Technology or SVM Mode)."
  else
    ok "Hardware virtualization on (/dev/kvm)"
  fi
}

# @description AC6: repositories reachable.
check_internet() {
  local url bad=0
  for url in "${OMVE_REPO_URLS[@]}"; do
    url_reachable "$url" || { fail "No access to ${url%%/dists*}"; bad=1; }
  done
  (( bad )) || ok "Repositories reachable (Debian, OMV, omv-extras, Proxmox, Docker)"
}

# @description AC8: report where the system lives and whether the disk care applies.
check_system_disk() {
  local disk tran
  disk=$(system_disk); tran=$(system_disk_tran)
  if care_enabled; then
    ok "System on /dev/$disk (${tran:-unknown}): low-write care will be applied"
  else
    ok "System on /dev/$disk (${tran:-unknown}): no care (system.care: false)"
  fi
}

# @description Run every preflight check; stop if any failed (AC7).
preflight() {
  title "Preflight checks"
  OMVE_FAILURES=0
  check_root
  (( EUID == 0 )) || die "Nothing was changed."
  check_os
  check_omv
  check_omvextras
  check_virtualization
  check_internet
  check_system_disk
  (( OMVE_FAILURES == 0 )) || die "$OMVE_FAILURES check(s) failed. Nothing was changed."
}
