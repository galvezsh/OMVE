# shellcheck shell=bash
# @file identity.sh
# @brief Accounts: ID ranges, groups, service accounts, admin, Samba user, web admin lock.

# Optional root-only file (0600) with OMVE_ADMIN_PASSWORD / OMVE_SMB_PASSWORD / OMVE_MAIL_PASSWORD (fallback when the
# profile has no passwords).
OMVE_SECRETS_FILE="/root/omve.secrets"

# @description True if the id falls inside one of the configured domain ranges.
# @arg $1 int UID or GID.
# @exitcode 0 Inside a configured range.
id_in_ranges() {
  local r first last
  for r in $OMVE_ID_RANGES; do
    IFS=: read -r _ first last <<< "$r"
    (( $1 >= first && $1 <= last )) && return 0
  done
  return 1
}

# @description Stop unless the account does not exist or already has the expected UID (AC5, AC14).
# @arg $1 string Account name.
# @arg $2 int Expected UID.
check_user_slot() {
  local name=$1 uid=$2 cur owner
  cur=$(id -u "$name" 2>/dev/null || true)
  [[ -z "$cur" || "$cur" == "$uid" ]] || die "La cuenta $name ya existe con UID $cur (se esperaba $uid)"
  owner=$(getent passwd "$uid" | cut -d: -f1 || true)
  [[ -z "$owner" || "$owner" == "$name" ]] || die "El UID $uid ya lo usa la cuenta $owner (se esperaba $name)"
}

# @description Stop unless the group does not exist or already has the expected GID.
# @arg $1 string Group name.
# @arg $2 int Expected GID.
check_group_slot() {
  local name=$1 gid=$2 cur owner
  cur=$(getent group "$name" | cut -d: -f3 || true)
  [[ -z "$cur" || "$cur" == "$gid" ]] || die "El grupo $name ya existe con GID $cur (se esperaba $gid)"
  owner=$(getent group "$gid" | cut -d: -f1 || true)
  [[ -z "$owner" || "$owner" == "$name" ]] || die "El GID $gid ya lo usa el grupo $owner (se esperaba $name)"
}

# @description Validate every configured id before changing anything (AC0).
validate_identity_config() {
  local s name uid
  id_in_ranges "$OMVE_MEDIA_GID" || die "El GID de $OMVE_MEDIA_GROUP ($OMVE_MEDIA_GID) está fuera de los rangos"
  for s in $OMVE_SERVICES; do
    IFS=: read -r name uid _ <<< "$s"
    [[ "$uid" =~ ^[0-9]+$ ]] || die "UID no válido para $name: '$uid'"
    id_in_ranges "$uid" || die "El UID $uid de $name está fuera de los rangos ($OMVE_ID_RANGES)"
    check_user_slot "$name" "$uid"
    check_group_slot "$name" "$uid"
  done
  check_user_slot "$OMVE_ADMIN_USER" "$OMVE_ADMIN_UID"
  check_user_slot "$OMVE_SMB_USER" "$OMVE_SMB_UID"
  check_group_slot "$OMVE_MEDIA_GROUP" "$OMVE_MEDIA_GID"
}

# @description Shared media group, created through OMV so shares can use it later.
ensure_media_group() {
  if getent group "$OMVE_MEDIA_GROUP" >/dev/null; then
    ok "Grupo $OMVE_MEDIA_GROUP ($OMVE_MEDIA_GID) ya existe"
    return 0
  fi
  run omv-rpc -u admin UserMgmt setGroup "$(jq -nc --arg n "$OMVE_MEDIA_GROUP" --argjson g "$OMVE_MEDIA_GID" \
    '{name: $n, gid: $g, comment: "OMVE: biblioteca multimedia y descargas", members: []}')"
  ok "Grupo $OMVE_MEDIA_GROUP ($OMVE_MEDIA_GID) creado"
}

# @description Locked service accounts outside OMV: no shell, no home, no password, no Samba (AC12, AC13).
ensure_service_accounts() {
  local s name uid extra g
  for s in $OMVE_SERVICES; do
    IFS=: read -r name uid extra <<< "$s"
    getent group "$name" >/dev/null || run groupadd -g "$uid" "$name"
    if ! id "$name" >/dev/null 2>&1; then
      run useradd -M -N -d /nonexistent -s /usr/sbin/nologin -u "$uid" -g "$uid" \
        -c "OMVE service account" "$name"
    fi
    run usermod -L -s /usr/sbin/nologin "$name"
    for g in ${extra//,/ }; do
      grep -qx "$g" <<< "$(id -nG "$name" | tr ' ' '\n')" || run usermod -aG "$g" "$name"
    done
    ok "Servicio $name ($uid)${extra:+ + $extra}: sin shell, sin contraseña"
  done
}

# @description Load passwords from the secrets file if it is safe (root-only).
load_secrets() {
  [[ -f "$OMVE_SECRETS_FILE" ]] || return 0
  [[ "$(stat -c '%U %a' "$OMVE_SECRETS_FILE")" == "root 600" ]] \
    || die "$OMVE_SECRETS_FILE debe ser de root con permisos 600"
  # Values from the profile win: only fill what is still empty.
  local a="${OMVE_ADMIN_PASSWORD:-}" s="${OMVE_SMB_PASSWORD:-}" m="${OMVE_MAIL_PASSWORD:-}"
  # shellcheck disable=SC1090
  . "$OMVE_SECRETS_FILE"
  [[ -n "$a" ]] && OMVE_ADMIN_PASSWORD="$a"
  [[ -n "$s" ]] && OMVE_SMB_PASSWORD="$s"
  [[ -n "$m" ]] && OMVE_MAIL_PASSWORD="$m"
  return 0
}

# @description Print a password from a variable or ask it twice (hidden); min 10 characters
#   (enough with the login lockout below: about 860 guesses a day).
# @arg $1 string Name of the variable that may hold it.
# @arg $2 string Account (for the prompt).
# @stdout The password.
get_password() {
  local var=$1 label=$2 p1 p2
  if [[ -n "${!var:-}" ]]; then p1=${!var}
  else
    have_tty || die "Falta la contraseña de $label: escríbela en $OMVE_SECRETS_FILE ($var=...) o ejecuta OMVE en una terminal"
    read -r -s -p "  Contraseña para $label: " p1 < /dev/tty; echo >&2
    read -r -s -p "  Repítela: " p2 < /dev/tty; echo >&2
    [[ "$p1" == "$p2" ]] || die "Las contraseñas no coinciden"
  fi
  (( ${#p1} >= 10 )) || die "La contraseña de $label debe tener al menos 10 caracteres"
  printf '%s' "$p1"
}

# @description Create (or keep) a human account through OMV with fixed UID, groups and shell.
# @arg $1 string Name.
# @arg $2 int UID.
# @arg $3 string Shell.
# @arg $4 string Groups, space separated.
# @arg $5 string Comment.
# @arg $6 string Variable holding the password (used only on creation).
ensure_omv_user() {
  local name=$1 uid=$2 shell=$3 groups=$4 comment=$5 pwvar=$6 pass="" keys="[]" params
  if id "$name" >/dev/null 2>&1; then
    # Existing: keep password and keys, only reconcile groups and shell.
    keys=$(omv-rpc -u admin UserMgmt getUser "$(jq -nc --arg n "$name" '{name: $n}')" | jq -c '.sshpubkeys')
  else
    pass=$(get_password "$pwvar" "$name")
  fi
  params=$(jq -nc --arg n "$name" --argjson u "$uid" --arg s "$shell" --arg c "$comment" \
    --arg p "$pass" --argjson k "$keys" --arg g "$groups" \
    '{name: $n, uid: $u, groups: ($g | split(" ")), shell: $s, password: $p, email: "",
      comment: $c, disallowusermod: false, sshpubkeys: $k}')
  run_secret omv-rpc -u admin UserMgmt setUser "$params"
}

# @description Human admin (AC1–AC3).
ensure_admin() {
  local u=$OMVE_ADMIN_USER
  ensure_omv_user "$u" "$OMVE_ADMIN_UID" /bin/bash \
    "users sudo _ssh openmediavault-admin $OMVE_MEDIA_GROUP" "OMVE administrador" OMVE_ADMIN_PASSWORD
  if [[ ! -d "/home/$u" ]]; then
    run install -d -m 0700 -o "$u" -g users "/home/$u"
    run cp -rT /etc/skel "/home/$u"
    run chown -R "$u:users" "/home/$u"
  fi
  # OMV gives every user a Samba account: the admin must not use Samba.
  local smb
  smb=$(pdbedit -L -w 2>/dev/null | grep "^$u:" || true)
  if [[ -n "$smb" ]] && ! grep -q '\[[^]]*D' <<< "$smb"; then run smbpasswd -d "$u"; fi
  if grep -rqsE '^[^#]*NOPASSWD' /etc/sudoers /etc/sudoers.d/; then
    die "Hay reglas NOPASSWD en sudoers: OMVE exige que sudo pida contraseña"
  fi
  ok "Administrador $u ($OMVE_ADMIN_UID): sudo con contraseña, web de OMV, $OMVE_MEDIA_GROUP; sin docker ni libvirt"
  local bad
  bad=$(id -nG "$u" | tr ' ' '\n' | grep -xE 'docker|libvirt|kvm' || true)
  [[ -z "$bad" ]] || die "$u está en grupos no permitidos: $bad"
}

# @description Samba-only account (AC11).
ensure_smb_user() {
  ensure_omv_user "$OMVE_SMB_USER" "$OMVE_SMB_UID" /usr/sbin/nologin \
    "users $OMVE_MEDIA_GROUP" "OMVE solo Samba" OMVE_SMB_PASSWORD
  ok "Cuenta de Samba $OMVE_SMB_USER ($OMVE_SMB_UID): sin shell, sin SSH, solo $OMVE_MEDIA_GROUP"
}

# @description Lock the default web user's password without deleting the account (AC4).
lock_web_admin() {
  if [[ "$(passwd -S admin | awk '{print $2}')" == "L" ]]; then
    ok "Usuario web 'admin' ya bloqueado"
  else
    run usermod -L admin
    ok "Usuario web 'admin' bloqueado (la web se administra con $OMVE_ADMIN_USER)"
  fi
}

# Login lockout (brute force): this many failed passwords lock the account for this long.
OMVE_LOCKOUT_TRIES=3
OMVE_LOCKOUT_MINUTES=5
OMVE_OMV_PAM_AUTH="/etc/pam.d/openmediavault-common-auth"

# @description Web of OMV: OMV ships pam_faillock with deny=3 and unlock_time=0, which locks an
#   account for good after 3 failures (anyone on the LAN could lock the admin out). Make it
#   unlock by itself after OMVE_LOCKOUT_MINUTES. Only the web uses this PAM file: SSH (keys)
#   and sudo are not affected. The file is an OMV conffile: upgrades keep the change and every
#   OMVE run checks it again.
setup_web_lockout() {
  local secs=$((OMVE_LOCKOUT_MINUTES * 60)) want
  [[ -f "$OMVE_OMV_PAM_AUTH" ]] || { warn "No existe $OMVE_OMV_PAM_AUTH: bloqueo de la web sin cambiar"; return 0; }
  grep -q 'pam_faillock.so' "$OMVE_OMV_PAM_AUTH" \
    || { warn "OMV ya no usa pam_faillock en $OMVE_OMV_PAM_AUTH: bloqueo de la web sin cambiar"; return 0; }
  want=$(sed -E "/pam_faillock\.so/ { s/deny=[0-9]+/deny=$OMVE_LOCKOUT_TRIES/; s/unlock_time=[0-9]+/unlock_time=$secs/; s/fail_interval=[0-9]+/fail_interval=$secs/ }" "$OMVE_OMV_PAM_AUTH")
  if [[ "$want" == "$(cat "$OMVE_OMV_PAM_AUTH")" ]]; then
    ok "Web de OMV: $OMVE_LOCKOUT_TRIES fallos bloquean $OMVE_LOCKOUT_MINUTES min (ya estaba)"
  else
    printf '%s\n' "$want" > "$OMVE_OMV_PAM_AUTH"
    ok "Web de OMV: $OMVE_LOCKOUT_TRIES fallos bloquean $OMVE_LOCKOUT_MINUTES min (antes: para siempre)"
  fi
}

# @description Samba: same lockout through Samba's own account policy (it does not use PAM).
setup_smb_lockout() {
  local policy value changed=0
  command -v pdbedit >/dev/null || { warn "Samba no está instalado: sin bloqueo de Samba"; return 0; }
  for policy in "bad lockout attempt=$OMVE_LOCKOUT_TRIES" "lockout duration=$OMVE_LOCKOUT_MINUTES" \
                "reset count minutes=$OMVE_LOCKOUT_MINUTES"; do
    value=$(pdbedit -P "${policy%=*}" 2>/dev/null | sed -n 's/.*value is: *\([0-9-]*\).*/\1/p')
    if [[ "$value" != "${policy#*=}" ]]; then
      run pdbedit -P "${policy%=*}" -C "${policy#*=}"
      changed=1
    fi
  done
  ok "Samba: $OMVE_LOCKOUT_TRIES fallos bloquean $OMVE_LOCKOUT_MINUTES min$( ((changed)) || echo ' (ya estaba)')"
}

# @description All identity steps.
setup_identity() {
  title "Bloque 2: cuentas"
  validate_identity_config
  load_secrets
  ensure_media_group
  ensure_service_accounts
  ensure_admin
  ensure_smb_user
  omv_apply
  lock_web_admin
  setup_web_lockout
  setup_smb_lockout
}
