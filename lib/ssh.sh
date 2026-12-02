# shellcheck shell=bash
# @file ssh.sh
# @brief SSH the OMV way: settings via RPC, extra template values via /etc/default/openmediavault,
# admin keys stored in OMV, and an anti-lockout step before turning passwords off.

OMVE_CONFIRM_SSH_KEYS=0
OMVE_DEFAULTS_FILE="/etc/default/openmediavault"

# @description Ask a yes/no question that --yes never answers (used for lockout-risky steps).
# @arg $@ string Question.
# @exitcode 0 Yes.
# @exitcode 1 No or not a terminal.
ask_strict() {
  local answer
  have_tty || return 1
  read -r -p "  $* [s/N] " answer < /dev/tty
  [[ "$answer" =~ ^[sS] ]]
}

# @description Write OMVE's block of OMV template variables for sshd (kept across OMV upgrades).
ensure_sshd_defaults() {
  local want tmp
  want=$(printf '%s\n' "# >>> omve" 'OMV_SSHD_X11FORWARDING="no"' 'OMV_SSHD_ALLOWGROUPS="_ssh"' \
    'OMV_SSHD_LOGINGRACETIME="30"' "# <<< omve")
  if [[ "$(sed -n '/^# >>> omve$/,/^# <<< omve$/p' "$OMVE_DEFAULTS_FILE")" != "$want" ]]; then
    tmp=$(mktemp)
    sed '/^# >>> omve$/,/^# <<< omve$/d' "$OMVE_DEFAULTS_FILE" > "$tmp"
    printf '%s\n' "$want" >> "$tmp"
    cat "$tmp" > "$OMVE_DEFAULTS_FILE"; rm -f "$tmp"
  fi
  # OMV renders that file into its salt pillar only in the "prepare" stage.
  if ! grep -Eq "^ *SSHD_X11FORWARDING: '?no'?$" /srv/pillar/omv/default.sls; then
    wait_for_salt
    run omv-salt stage run prepare
  fi
}

# @description Valid OpenSSH public keys wanted for the admin: admin.ssh_keys in the profile plus
#   every *.pub file in <profile>/keys/. Invalid lines are reported and skipped.
# @stdout One key per line.
wanted_keys() {
  local line
  {
    printf '%s\n' "$OMVE_ADMIN_SSH_KEYS"
    if [[ -n "$OMVE_PROFILE_DIR" && -d "$OMVE_PROFILE_DIR/keys" ]]; then
      cat "$OMVE_PROFILE_DIR"/keys/*.pub 2>/dev/null || true
    fi
  } | while IFS= read -r line; do
    [[ -z "$line" || "$line" == \#* ]] && continue
    if ssh-keygen -l -f <(printf '%s\n' "$line") >/dev/null 2>&1; then printf '%s\n' "$line"
    else warn "Clave SSH no válida en el perfil: ${line:0:30}..." >&2; fi
  done
}

# @description Convert one stored key (RFC4716 or OpenSSH) to a single OpenSSH line.
# @arg $1 string Key text.
# @stdout The key as one OpenSSH line.
to_openssh() {
  if [[ "$1" == "---- BEGIN SSH2 PUBLIC KEY ----"* ]]; then
    ssh-keygen -i -f <(printf '%s\n' "$1") 2>/dev/null
  else
    printf '%s\n' "$1"
  fi
}

# @description Add the wanted keys to the admin in OMV; keys added from the web UI are kept (AC6).
ensure_admin_keys() {
  local user_json enc k merged=() bodies=" " body added=0
  user_json=$(omv-rpc -u admin UserMgmt getUser "$(jq -nc --arg n "$OMVE_ADMIN_USER" '{name: $n}')")
  while IFS= read -r enc; do
    k=$(to_openssh "$(jq -r . <<< "$enc")")
    [[ -z "$k" ]] && continue
    merged+=("$k"); bodies+="$(awk '{print $2}' <<< "$k") "
  done < <(jq -c '.sshpubkeys[]' <<< "$user_json")
  while IFS= read -r k; do
    body=$(awk '{print $2}' <<< "$k")
    [[ "$bodies" == *" $body "* ]] && continue
    merged+=("$k"); bodies+="$body "; added=$((added + 1))
  done < <(wanted_keys)
  if (( added )); then
    run omv-rpc -u admin UserMgmt setUser "$(jq -c \
      --argjson k "$(printf '%s\n' "${merged[@]}" | jq -R . | jq -sc .)" \
      '{name, uid, groups, shell, password: "", email: (.email // ""), comment: (.comment // ""),
        disallowusermod: (.disallowusermod // false), sshpubkeys: $k}' <<< "$user_json")"
    ok "$added clave(s) SSH añadidas a $OMVE_ADMIN_USER"
  fi
  OMVE_ADMIN_KEY_COUNT=${#merged[@]}
  ok "$OMVE_ADMIN_USER tiene $OMVE_ADMIN_KEY_COUNT clave(s) SSH"
}

# @description Push OMV's SSH settings (AC7, AC9). $1 = 1 when key login is confirmed.
# @arg $1 int 1 when key login is confirmed (passwords off).
apply_ssh_settings() {
  local confirmed=$1 extra="MaxAuthTries 3" pw=true
  if (( confirmed )); then pw=false; extra+=$'\n'"AuthenticationMethods publickey"; fi
  run omv-rpc -u admin SSH set "$(jq -nc --argjson port "$OMVE_SSH_PORT" --argjson pw "$pw" --arg x "$extra" \
    '{enable: true, port: $port, passwordauthentication: $pw, pubkeyauthentication: true,
      permitrootlogin: false, tcpforwarding: false, compression: false, extraoptions: $x}')"
  omv_apply
  run sshd -t
}

# @description Effective sshd value for the admin (sshd -T).
# @arg $1 string sshd keyword in lowercase.
# @stdout Its effective value.
sshd_value() {
  sshd -T -C "user=$OMVE_ADMIN_USER,host=localhost,addr=127.0.0.1" 2>/dev/null | awk -v k="$1" '$1 == k {print $2}'
}

# @description All SSH steps with the anti-lockout check (AC6–AC10).
setup_ssh() {
  title "Bloque 2: SSH"
  if pkg_installed libpam-google-authenticator; then
    warn "libpam-google-authenticator está instalado: OMVE no lo usa (revisa /etc/pam.d/sshd)"
  else
    ok "Sin TOTP en SSH (pam_google_authenticator no instalado)"
  fi
  ensure_sshd_defaults
  ensure_admin_keys

  local confirmed=0
  [[ "$(state_get SSH_KEYS_CONFIRMED)" == "1" ]] && confirmed=1
  if (( ! confirmed )); then
    apply_ssh_settings 0
    if (( OMVE_ADMIN_KEY_COUNT == 0 )); then
      warn "No hay claves SSH para $OMVE_ADMIN_USER: la contraseña sigue activa."
      info "Añádelas en tu perfil (admin.ssh_keys o keys/*.pub) o en la web de OMV, y vuelve a ejecutar."
    else
      info "Prueba ahora, desde otra terminal y sin cerrar esta:"
      info "  ssh $OMVE_ADMIN_USER@$(hostname -I | awk '{print $1}')"
      info "Debe entrar SIN pedir contraseña de SSH."
      if (( OMVE_CONFIRM_SSH_KEYS )) || ask_strict "¿Has entrado con la clave?"; then
        state_set SSH_KEYS_CONFIRMED 1
        confirmed=1
      else
        warn "Sin confirmar: la contraseña de SSH sigue activa. Vuelve a ejecutar tras probarlo."
      fi
    fi
  fi
  (( confirmed )) && apply_ssh_settings 1

  ok "Root por SSH: $(sshd_value permitrootlogin) · grupos permitidos: $(sshd_value allowgroups)"
  ok "Contraseña: $(sshd_value passwordauthentication) · métodos: $(sshd_value authenticationmethods)"
  ok "X11: $(sshd_value x11forwarding) · reenvío TCP: $(sshd_value allowtcpforwarding) · intentos: $(sshd_value maxauthtries)"
}
