# shellcheck shell=bash
# @file docker.sh
# @brief Block 4: Docker through the OMV compose plugin, hardened, with its data on the fast pool.
# @description
#   Installs the compose plugin (omv-extras Docker repo), points the plugin's "Compose files"
#   folder to the dataset marked `use: compose`, writes an OMVE-owned daemon.json (data-root on
#   the dataset marked `use: docker-data`) and starts Docker after ZFS has mounted the pools.
#   Without a docker-data dataset Docker is left stopped, so nothing is written to the USB.
#   Containers are created by the user (web UI); OMVE never deploys stacks.

OMVE_DOCKER_DAEMON_JSON="/etc/docker/daemon.json"
OMVE_DOCKER_DROPIN="/etc/systemd/system/docker.service.d/10-omve.conf"

# @description Mountpoint of the first dataset of the profile with the given use.
# @arg $1 string Use: compose | docker-data | vms.
# @stdout The mountpoint, or nothing.
dataset_mount_for() {
  local path
  path=$(jq -r --arg u "$1" '[.datasets // [] | .[] | select(.use == $u) | .path][0] // empty' <<< "$OMVE_CFG")
  [[ -n "$path" ]] || return 0
  zfs get -H -o value mountpoint "$path" 2>/dev/null || true
}

# @description Shared folder name of the first dataset of the profile with the given use.
# @arg $1 string Use.
# @stdout The share name, or nothing.
dataset_share_for() {
  jq -r --arg u "$1" '[(.datasets // [] | .[]), (if .array.enabled == true then .array.folders[] else empty end)
    | select(.use == $u) | .share.name // empty][0] // empty' <<< "$OMVE_CFG"
}

# @description Hardened daemon settings, with data-root when given.
# @arg $1 string Docker data-root (optional).
# @stdout daemon.json content.
docker_daemon_config() {
  # overlay2 on purpose: Docker 29 may default to the containerd image store, which keeps
  # images in /var/lib/containerd (the USB) whatever data-root says.
  # No live-restore: with it Docker leaves the containers running when it stops, so at every
  # power-off systemd waited 90 s and then killed them (databases included). Without it Docker
  # stops them cleanly (shutdown-timeout s each) and starts them again at boot.
  jq -n --arg root "${1:-}" '{
    "no-new-privileges": true,
    "live-restore": false,
    "shutdown-timeout": 30,
    "log-driver": "local",
    "log-opts": {"max-size": "10m", "max-file": "3"},
    "icc": false,
    "userland-proxy": false,
    "default-address-pools": [{"base": "172.20.0.0/14", "size": 24}],
    "storage-driver": "overlay2"
  } + (if $root != "" then {"data-root": $root} else {} end)'
}

# @description Install the compose plugin from the omv-extras Docker repo. Docker itself
#   (docker-ce) is installed by the plugin when its configuration is applied.
install_compose_plugin() {
  enable_docker_repo
  ensure_packages openmediavault-compose
}

# @description Compose plugin settings: no "Docker storage" (OMVE owns daemon.json) and the
#   "Compose files" folder on the `use: compose` dataset's shared folder.
configure_compose_plugin() {
  local cfg keys want share uuid=""
  share=$(dataset_share_for compose)
  if [[ -n "$share" ]]; then
    uuid=$(share_uuid "$share")
    [[ -n "$uuid" ]] || die "Shared folder '$share' for Compose does not exist (block 3 done?)"
  fi
  cfg=$(omv_rpc Compose get)
  keys=$(python3 -c 'import json;print(json.dumps([k for x in json.load(open("/usr/share/openmediavault/datamodels/rpc.compose.json")) if x["id"]=="rpc.compose.set" for k in x["params"]["properties"]]))')
  want=$(jq -c --argjson k "$keys" --arg s "$uuid" \
    'with_entries(select(.key as $x | $k | index($x))) | .dockerStorage = "" | (if $s != "" then .sharedfolderref = $s else . end)' <<< "$cfg")
  if [[ "$(jq -c '{d: .dockerStorage, s: .sharedfolderref}' <<< "$cfg")" != "$(jq -c '{d: .dockerStorage, s: .sharedfolderref}' <<< "$want")" ]]; then
    omv_rpc Compose set "$want" >/dev/null
  fi
  # shellcheck disable=SC2016  # the quotes around $share are text, inside double quotes
  ok "Compose plugin: daemon.json left to OMVE${share:+, Compose folder '$share'}"
}

# @description Write and validate daemon.json; restore the old one if invalid.
# @arg $1 string Docker data-root (optional).
write_daemon_json() {
  local want backup
  want=$(docker_daemon_config "${1:-}")
  if [[ -f "$OMVE_DOCKER_DAEMON_JSON" ]] && [[ "$(jq -S . "$OMVE_DOCKER_DAEMON_JSON" 2>/dev/null)" == "$(jq -S . <<< "$want")" ]]; then
    ok "Hardened daemon.json already in place"
    return 0
  fi
  mkdir -p "$(dirname "$OMVE_DOCKER_DAEMON_JSON")"
  backup=$(mktemp)
  [[ -f "$OMVE_DOCKER_DAEMON_JSON" ]] && cp -a "$OMVE_DOCKER_DAEMON_JSON" "$backup"
  printf '%s\n' "$want" > "$OMVE_DOCKER_DAEMON_JSON"
  chmod 0644 "$OMVE_DOCKER_DAEMON_JSON"
  if ! dockerd --validate --config-file "$OMVE_DOCKER_DAEMON_JSON" >> "$OMVE_LOG_FILE" 2>&1; then
    [[ -s "$backup" ]] && cp -a "$backup" "$OMVE_DOCKER_DAEMON_JSON"
    rm -f "$backup"
    die "dockerd says daemon.json is not valid; the previous one was restored"
  fi
  rm -f "$backup"
  OMVE_DOCKER_RESTART=1
  ok "Hardened daemon.json: no-new-privileges, clean container stop at power-off, rotated logs, icc and userland-proxy off${1:+, data in $1}"
}

# @description Start Docker only after the ZFS pools are imported and mounted (and its data-root).
# @arg $1 string Docker data-root (optional).
write_docker_dropin() {
  local want
  want=$(printf '%s\n' "[Unit]" "After=zfs-import.target zfs-mount.service" "Wants=zfs-mount.service" \
    ${1:+"RequiresMountsFor=$1"})
  if [[ "$(cat "$OMVE_DOCKER_DROPIN" 2>/dev/null)" != "$want" ]]; then
    mkdir -p "$(dirname "$OMVE_DOCKER_DROPIN")"
    printf '%s\n' "$want" > "$OMVE_DOCKER_DROPIN"
    run systemctl daemon-reload
    OMVE_DOCKER_RESTART=1
  fi
  ok "Docker always starts after the ZFS pools are mounted"
}

# @description True if /var/lib/docker holds no containers, images or volumes (only Docker's own metadata).
docker_root_empty() {
  local d=/var/lib/docker vols
  [[ -d "$d" ]] || return 0
  vols=$(find "$d/volumes" -mindepth 1 -maxdepth 1 ! -name metadata.db ! -name backingFsBlockDev -print -quit 2>/dev/null || true)
  [[ -z "$(ls -A "$d/containers" 2>/dev/null)" && -z "$vols" \
     && -z "$(ls -A "$d/image/overlay2/imagedb/content/sha256" 2>/dev/null)" ]]
}

# @description Remove the empty /var/lib/docker left on the USB by the plugin install.
clean_usb_docker_root() {
  [[ -d /var/lib/docker ]] || return 0
  if docker_root_empty; then
    run rm -rf /var/lib/docker
    ok "Removed the empty /var/lib/docker from the system disk"
  else
    warn "/var/lib/docker has images or containers: not deleted (move it by hand if needed)"
  fi
}

# @description Stop and disable Docker (no data-root on a pool yet).
park_docker() {
  local unit
  for unit in docker.socket docker.service containerd.service; do
    if systemctl is-active --quiet "$unit"; then run systemctl stop "$unit"; fi
    if systemctl is-enabled --quiet "$unit" 2>/dev/null; then run systemctl disable "$unit"; fi
  done
  clean_usb_docker_root
  warn "The profile has no 'use: docker-data' dataset: Docker stays stopped so it does not write to the system disk"
}

# @description Enable and (re)start Docker with its data on the pool, then check where it writes.
# @arg $1 string Expected data-root.
start_docker() {
  local root
  run systemctl stop docker.socket docker.service
  clean_usb_docker_root
  run systemctl enable containerd.service docker.socket docker.service
  run systemctl start docker.service
  root=$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || true)
  [[ "$root" == "$1" ]] || die "Docker does not use $1 (it uses '${root:-nothing}')"
  ok "Docker running, with its images and containers in $1"
}

# @description Nobody may be in the docker group (it equals root without a password).
check_docker_group() {
  local members
  members=$(getent group docker | cut -d: -f4)
  [[ -z "$members" ]] || die "The docker group has members ($members): that is root without a password. Remove them."
  ok "Empty docker group: Docker only with sudo"
}

# @description Block 4 entry point.
setup_docker() {
  title "Block 4: Docker"
  local root
  OMVE_DOCKER_RESTART=0
  install_compose_plugin
  configure_compose_plugin          # before applying: else the plugin starts Docker on the USB
  omv_apply                         # the plugin installs docker-ce here
  pkg_installed docker-ce || die "The Compose plugin did not install docker-ce"
  check_docker_group
  root=$(dataset_mount_for docker-data)
  write_daemon_json "$root"
  write_docker_dropin "$root"
  if [[ -n "$root" ]]; then
    if (( OMVE_DOCKER_RESTART )) || ! systemctl is-active --quiet docker; then
      start_docker "$root"
    else
      ok "Docker running, with its data in $root"
    fi
  else
    park_docker
  fi
  omv_apply
}
