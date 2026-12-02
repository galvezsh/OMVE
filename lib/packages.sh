# shellcheck shell=bash
# @file packages.sh
# @brief omv-extras Docker repo, OMV plugins, tools and hardware-specific packages.

OMVE_OMVEXTRAS_INSTALLER="https://github.com/OpenMediaVault-Plugin-Developers/packages/raw/master/install"

# @description Install omv-extras with its official installer (no reboot needed). The script is
#   downloaded to a private temp folder, its sha256 is logged, and it is run from there.
install_omvextras() {
  if pkg_installed openmediavault-omvextrasorg; then
    ok "omv-extras $(dpkg-query -W -f='${Version}' openmediavault-omvextrasorg) ya instalado"
    return 0
  fi
  local dir
  dir=$(mktemp -d)
  info "Instalando omv-extras con su instalador oficial..."
  run wget -q -O "$dir/install" "$OMVE_OMVEXTRAS_INSTALLER"
  log "omv-extras installer sha256: $(sha256sum "$dir/install" | cut -d' ' -f1)"
  ( cd "$dir" && run bash ./install )
  rm -rf "$dir"
  pkg_installed openmediavault-omvextrasorg || die "El instalador de omv-extras terminó sin instalarlo"
  run apt-get update
  ok "omv-extras $(dpkg-query -W -f='${Version}' openmediavault-omvextrasorg) instalado"
}

# @description Enable the omv-extras Docker repo the way the web UI does (needed by the compose plugin).
enable_docker_repo() {
  if grep -q '"docker": *true' <<< "$(omv-confdbadm read conf.system.omvextras)"; then
    ok "Repositorio de Docker de omv-extras ya activo"
  else
    run omv-rpc -u admin OmvExtras set '{"docker": true}'
    ok "Repositorio de Docker de omv-extras activado"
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
  title "Plugins extra del perfil"
  # shellcheck disable=SC2086
  ensure_packages $OMVE_PLUGINS
}

# @description Install tools and hardware packages; skip the ones not in the repos (AC17).
install_tools() {
  title "Herramientas"
  local p wanted=() available=()
  # shellcheck disable=SC2206
  wanted=($OMVE_TOOLS)
  mapfile -t -O "${#wanted[@]}" wanted < <(hw_packages)
  for p in "${wanted[@]}"; do
    [[ -z "$p" ]] && continue
    if pkg_installed "$p" || pkg_available "$p"; then available+=("$p")
    else warn "$p no está en los repositorios: se omite"; fi
  done
  ensure_packages "${available[@]}"
}
