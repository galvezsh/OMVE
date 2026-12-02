# shellcheck shell=bash
# @file dashboard.sh
# @brief Block 7: the OMVE dashboard plugin (page SpyTower /spytower/, OMV cards, e-mail alerts).
# @description
#   Builds openmediavault-omve from this repository (plugin/) with dpkg-deb and installs it,
#   unless the same version is already installed.

# @description Server language for SpyTower's e-mails and OMV cards (/etc/omve/language), the
#   same one as the SSH summary (banner_language: profile "language", or the server's own).
write_language() {
  local lang
  lang=$(banner_language)
  if [[ "$(cat /etc/omve/language 2>/dev/null)" != "$lang" ]]; then
    mkdir -p /etc/omve
    printf '%s\n' "$lang" > /etc/omve/language
  fi
  ok "Idioma de los correos y tarjetas de SpyTower: $lang"
}

# @description Build the plugin package from the repo and install it if its version is new.
setup_dashboard() {
  title "Bloque 7: panel SpyTower"
  write_language
  local src="$OMVE_DIR/plugin/openmediavault-omve" ver cur deb
  [[ -f "$src/DEBIAN/control" ]] || { warn "No está la carpeta plugin/ en $OMVE_DIR: se omite el panel"; return 0; }
  ver=$(sed -n 's/^Version: //p' "$src/DEBIAN/control")
  cur=$(dpkg-query -W -f='${Version}' openmediavault-omve 2>/dev/null || true)
  if [[ "$cur" == "$ver" ]]; then
    ok "Panel SpyTower $ver ya instalado"
    return 0
  fi
  deb="$(mktemp -d)/openmediavault-omve_${ver}_all.deb"
  run dpkg-deb --root-owner-group -Zxz --build "$src" "$deb"
  apt_install "$deb"
  rm -rf "$(dirname "$deb")"
  ok "Panel SpyTower $ver instalado: http://$(hostname -I | awk '{print $1}')/spytower/"
  info "Avisos por correo: actívalos en OMV, Sistema → Notificación."
}
