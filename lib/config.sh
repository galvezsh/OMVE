# shellcheck shell=bash
# shellcheck disable=SC2034  # this file only sets the OMVE_* variables the other files read
# @file config.sh
# @brief Configuration: profiles/defaults.yaml merged with the user's profile (a YAML file).
# @description
#   The merged configuration is kept as JSON in OMVE_CFG and read with cfg/cfg_json.
#   For the older blocks it is also exported as OMVE_* shell variables (config_export).

OMVE_CFG="{}"
OMVE_PROFILE_DIR=""
OMVE_PROFILE_FILE=""

# @description Merge defaults.yaml with a profile file and print the result as JSON.
#   Maps are merged recursively; any other value in the profile (lists too) replaces the default.
# @arg $1 string Path of defaults.yaml.
# @arg $2 string Path of the profile YAML (may be empty).
# @stdout The merged configuration as JSON.
# @exitcode 0 On success; non-zero if a file is not valid YAML.
config_merge() {
  python3 - "$1" "${2:-}" <<'PY'
import json, sys, yaml

def merge(base, over):
    if isinstance(base, dict) and isinstance(over, dict):
        out = dict(base)
        for k, v in over.items():
            out[k] = merge(base.get(k), v) if k in base else v
        return out
    return over

def load(path):
    if not path:
        return {}
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise SystemExit(f"{path}: the top level must be a map")
    return data

print(json.dumps(merge(load(sys.argv[1]), load(sys.argv[2]))))
PY
}

# @description Read one value from the merged configuration.
# @arg $1 string jq path, e.g. '.admin.user'.
# @arg $2 string Value printed when the path is null or missing (default: empty).
# @stdout The value as raw text (lists/maps as compact JSON).
cfg() {
  jq -r --arg d "${2:-}" "($1) as \$v | if \$v == null then \$d elif (\$v|type) == \"array\" or (\$v|type) == \"object\" then (\$v|tojson) else \$v end" <<< "$OMVE_CFG"
}

# @description Read a list or map from the merged configuration as compact JSON lines.
# @arg $1 string jq path to a list, e.g. '.pools'.
# @stdout One compact JSON value per list item.
cfg_json() {
  jq -c "($1 // [])[]" <<< "$OMVE_CFG"
}

# @description Stop unless a file holding passwords is readable only by its owner.
# @arg $1 string Path of the file.
# @exitcode 0 When the mode is 600 or 400.
config_check_private() {
  local mode
  mode=$(stat -c '%a' "$1")
  [[ "$mode" == "600" || "$mode" == "400" ]] \
    || die "$1 contiene contraseñas y lo pueden leer otros (permisos $mode). Ejecuta: chmod 600 $1"
}

# @description Stop if another user could change the profile: root runs what it says.
#   The profile file, its folder, and keys/ with its *.pub must not be writable by group or others.
# @arg $1 string Profile file.
config_check_owner() {
  local f mode dir
  dir=$(dirname "$1")
  for f in "$dir" "$1" "$dir"/keys "$dir"/keys/*.pub; do
    [[ -e "$f" ]] || continue
    mode=$(stat -c '%a' "$f")
    (( (8#$mode & 8#022) == 0 )) \
      || die "$f lo pueden modificar otros usuarios (permisos $mode). Ejecuta: chmod go-w '$f'"
  done
}

# @description Load profiles/defaults.yaml and, if given, the profile; check it; export variables.
#   The profile is a YAML file (any name); a folder means <folder>/perfil.yaml. SSH keys can sit
#   next to it in keys/*.pub.
# @arg $1 string Profile file or folder (optional).
# @exitcode 0 On success; stops the script on an invalid profile.
config_load() {
  local arg="${1:-}" file=""
  if ! python3 -c 'import yaml' 2>/dev/null; then
    (( EUID == 0 )) || die "Falta python3-yaml para leer la configuración"
    apt_install python3-yaml
  fi
  if [[ -n "$arg" ]]; then
    if [[ -d "$arg" ]]; then
      file="$arg/perfil.yaml"
      [[ -f "$file" ]] || die "No hay perfil.yaml en $arg (o indica el archivo del perfil)"
    else
      file=$arg
      [[ -f "$file" ]] || die "No existe el perfil: $file"
    fi
    OMVE_PROFILE_DIR=$(cd "$(dirname "$file")" && pwd)
    OMVE_PROFILE_FILE="$OMVE_PROFILE_DIR/$(basename "$file")"
    file=$OMVE_PROFILE_FILE
    config_check_owner "$file"
  fi
  OMVE_CFG=$(config_merge "$OMVE_DIR/profiles/defaults.yaml" "$file") || die "El perfil no es YAML válido: $file"
  local problems
  if ! problems=$(python3 -I "$OMVE_DIR/lib/profile_check.py" <<< "$OMVE_CFG"); then
    printf '%s\n' "$problems" >&2
    die "El perfil tiene errores (arriba). No se ha cambiado nada."
  fi
  if [[ -n "$file" ]] && [[ -n "$(cfg '.admin.password')$(cfg '.smb.password')$(cfg '.mail.password')" ]]; then
    config_check_private "$file"
  fi
  config_export
}

# @description Export the merged configuration as the OMVE_* variables used by blocks 1–3.
config_export() {
  OMVE_PVE_KERNEL=$(cfg '.kernel.pve_version')
  OMVE_PLUGINS=$(jq -r '.plugins // [] | join(" ")' <<< "$OMVE_CFG")
  OMVE_TOOLS=$(jq -r '.tools // [] | join(" ")' <<< "$OMVE_CFG")
  OMVE_HW_PACKAGES=$(cfg '.hw_packages' auto)
  OMVE_ARC_MAX_GIB=$(cfg '.memory.arc_max_gib')
  OMVE_ZRAM_PERCENT=$(cfg '.memory.zram_percent' 50)
  OMVE_SYS_CARE=$(cfg '.system.care' true)
  OMVE_JOURNAL_MAX=$(cfg '.system.journal_max' 64M)
  OMVE_WRITECACHE_FLUSH_DAILY=$([[ "$(cfg '.system.writecache_flush_daily' true)" == "true" ]] && echo 1 || echo 0)
  OMVE_MIRROR_DISK=$(cfg '.system.mirror.disk')
  OMVE_MIRROR_EVERY=$(cfg '.system.mirror.every' 1h)
  OMVE_MIRROR_WARN=$(cfg '.system.mirror.warn' true)
  OMVE_ADMIN_USER=$(cfg '.admin.user' sysadmin)
  OMVE_ADMIN_UID=$(cfg '.admin.uid' 1000)
  OMVE_SMB_USER=$(cfg '.smb.user' smbuser)
  OMVE_SMB_UID=$(cfg '.smb.uid' 1001)
  OMVE_SSH_PORT=$(cfg '.ssh.port' 22)
  OMVE_MEDIA_GROUP=$(cfg '.media_group.name' omve-media)
  OMVE_MEDIA_GID=$(cfg '.media_group.gid' 2100)
  OMVE_ID_RANGES=$(jq -r '.id_ranges // [] | map("\(.name):\(.first):\(.last)") | join(" ")' <<< "$OMVE_CFG")
  OMVE_SERVICES=$(jq -r '.services // [] | map("\(.name):\(.uid):\((.groups // []) | join(","))") | join(" ")' <<< "$OMVE_CFG")
  OMVE_ADMIN_SSH_KEYS=$(jq -r '.admin.ssh_keys // [] | .[]' <<< "$OMVE_CFG")
  # Passwords from the profile win over /root/omve.secrets; never logged.
  local p
  p=$(cfg '.admin.password'); [[ -n "$p" ]] && OMVE_ADMIN_PASSWORD="$p"
  p=$(cfg '.smb.password');   [[ -n "$p" ]] && OMVE_SMB_PASSWORD="$p"
  p=$(cfg '.mail.password');  [[ -n "$p" ]] && OMVE_MAIL_PASSWORD="$p"
  return 0
}
