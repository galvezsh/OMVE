# shellcheck shell=bash
# @file packages.sh
# @brief omv-extras Docker repo, OMV plugins, tools and hardware-specific packages.

OMVE_OMVEXTRAS_INSTALLER="https://github.com/OpenMediaVault-Plugin-Developers/packages/raw/master/install"
OMVE_APT_LOCK_CONF="/etc/apt/apt.conf.d/90omve-lock-timeout"

# @description Make every apt run wait up to 10 min for the dpkg lock instead of failing. Right
#   after boot Debian's and OMV's own apt runs may hold it, and omv-installproxmox, omv-upgrade
#   or a plugin install would stop OMVE (seen on the VM: "Could not get lock ... held by apt-get").
#   Also covers the apt-get calls inside OMV's and omv-extras' scripts. Downloads are retried 5 times
#   (a mirror timed out once on the VM: download.proxmox.com, 2026-12-08).
apt_lock_timeout() {
  if write_if_changed "$OMVE_APT_LOCK_CONF" "$(printf '%s\n' \
    '// Written by omve: wait for the dpkg lock (another apt run) instead of failing,' \
    '// and retry downloads (a mirror that does not answer for a moment must not stop the run).' \
    'DPkg::Lock::Timeout "600";' \
    'Acquire::Retries "5";')"; then
    ok "apt waits up to 10 min if another process uses dpkg and retries each download 5 times"
  fi
  return 0
}

# @description Install omv-extras with its official installer (no reboot needed). The script is
#   downloaded to a private temp folder, its sha256 is logged, and it is run from there.
install_omvextras() {
  if pkg_installed openmediavault-omvextrasorg; then
    ok "omv-extras $(dpkg-query -W -f='${Version}' openmediavault-omvextrasorg) already installed"
    return 0
  fi
  local dir
  dir=$(mktemp -d)
  info "Installing omv-extras with its official installer..."
  run wget -q -O "$dir/install" "$OMVE_OMVEXTRAS_INSTALLER"
  log "omv-extras installer sha256: $(sha256sum "$dir/install" | cut -d' ' -f1)"
  ( cd "$dir" && run bash ./install )
  rm -rf "$dir"
  pkg_installed openmediavault-omvextrasorg || die "The omv-extras installer ended without installing it"
  run apt-get update
  ok "omv-extras $(dpkg-query -W -f='${Version}' openmediavault-omvextrasorg) installed"
}

# @description Enable the omv-extras Docker repo the way the web UI does (needed by the compose plugin).
enable_docker_repo() {
  if grep -q '"docker": *true' <<< "$(omv-confdbadm read conf.system.omvextras)"; then
    ok "omv-extras Docker repository already on"
  else
    run omv-rpc -u admin OmvExtras set '{"docker": true}'
    ok "omv-extras Docker repository turned on"
  fi
  run apt-get update
}

# @description Packages that depend on the CPU and GPU vendors.
hw_packages() {
  [[ "$OMVE_HW_PACKAGES" == "auto" ]] || return 0
  local list=()
  grep -q 'AuthenticAMD' /proc/cpuinfo && list+=(amd64-microcode)
  grep -q 'GenuineIntel' /proc/cpuinfo && list+=(intel-microcode)
  local gpus
  gpus=$(lspci -nn 2>/dev/null | grep -Ei 'vga|display|3d controller' || true)
  if grep -q '\[1002:' <<< "$gpus"; then   # PCI vendor 1002 = AMD/ATI
    list+=(mesa-va-drivers vainfo)
  fi
  if grep -q '\[8086:' <<< "$gpus"; then   # PCI vendor 8086 = Intel
    list+=(intel-media-va-driver vainfo)
  fi
  printf '%s\n' "${list[@]}" | sort -u
}

# @description Install the extra OMV plugins listed in the profile (each block installs its own).
install_plugins() {
  [[ -n "${OMVE_PLUGINS// /}" ]] || return 0
  title "Extra plugins from the profile"
  # shellcheck disable=SC2086
  ensure_packages $OMVE_PLUGINS
}

# @description Install tools and hardware packages; skip the ones not in the repos (AC17).
install_tools() {
  title "Tools"
  local p wanted=() available=()
  # shellcheck disable=SC2206
  wanted=($OMVE_TOOLS)
  mapfile -t -O "${#wanted[@]}" wanted < <(hw_packages)
  for p in "${wanted[@]}"; do
    [[ -z "$p" ]] && continue
    if pkg_installed "$p" || pkg_available "$p"; then available+=("$p")
    else warn "$p is not in the repositories: skipped"; fi
  done
  ensure_packages "${available[@]}"
}
