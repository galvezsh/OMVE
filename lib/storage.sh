# shellcheck shell=bash
# @file storage.sh
# @brief Block 3: ZFS pools, datasets, folders, permissions, OMV shared folders and Samba, from the profile.
# @description
#   Pools are imported or checked; they are created only when the profile describes their
#   disks, every disk is free and (for disks with data) the user confirms by typing the pool
#   name. Nothing is ever deleted or moved. With --dry-run every change is only printed.

OMVE_DRY_RUN=0
OMVE_NEW_UUID="fa4b1c66-ef79-11e5-87a0-0002b3a176b4"   # OMV's "new object" uuid

# @description Run a changing command, or only print it with --dry-run.
# @arg $@ string Command and its arguments.
act() {
  if (( OMVE_DRY_RUN )); then info "[dry-run] $*"; return 0; fi
  run "$@"
}

# @description Call an OMV RPC method and fail on an RPC error.
# @arg $1 string Service.
# @arg $2 string Method.
# @arg $3 string Params as JSON (default {}).
# @stdout The JSON response.
omv_rpc() {
  local out params='{}'
  [[ -n "${3:-}" ]] && params=$3
  out=$(omv-rpc -u admin "$1" "$2" "$params" 2>&1) || true
  if grep -q '"error":{' <<< "$out"; then
    log "RPC $1.$2 failed: $out"
    die "OMV rejected $1.$2: $(jq -r '.error.message' <<< "$out" 2>/dev/null || echo "$out")"
  fi
  printf '%s\n' "$out"
}

# @description Like omv_rpc, but returns 1 on an RPC error instead of stopping the script.
# @arg $1 string Service.
# @arg $2 string Method.
# @arg $3 string Params as JSON.
# @exitcode 1 The call failed (logged).
omv_rpc_try() {
  local out
  out=$(omv-rpc -u admin "$1" "$2" "${3:-}" 2>&1) || true
  if grep -q '"error":{' <<< "$out"; then log "RPC $1.$2 failed: $out"; return 1; fi
  printf '%s\n' "$out"
}

# @description True if a pool with that name is imported.
# @arg $1 string Pool name.
pool_exists() { zpool list -H -o name "$1" >/dev/null 2>&1; }

# @description True if a pool with that name can be imported (exported or from another install).
# @arg $1 string Pool name.
pool_importable() { grep -qE "^ *pool: $1\$" <<< "$(zpool import 2>/dev/null || true)"; }

# @description Check that a disk given by its by-id name exists and is not in use.
# @arg $1 string Name under /dev/disk/by-id/.
# @stdout "free", "data" (has partitions or signatures) or "busy" (belongs to a pool / mounted).
# @exitcode 1 The disk does not exist.
disk_state() {
  local dev="/dev/disk/by-id/$1" real
  [[ -e "$dev" ]] || return 1
  real=$(readlink -f "$dev")
  if grep -q "$1" <<< "$(zpool status -P 2>/dev/null || true)" || \
     [[ -n "$(lsblk -nro MOUNTPOINT "$real" | tr -d '[:space:]')" ]]; then
    echo busy; return 0
  fi
  if [[ $(lsblk -nro NAME "$real" | wc -l) -gt 1 || -n "$(wipefs -n "$real" 2>/dev/null | tail -n +2)" ]]; then
    echo data; return 0
  fi
  echo free
}

# @description Make sure a new pool can mount on its mountpoint: empty folders left there (OMV and
#   Docker recreate share folders at boot even when the pool is missing) are removed; any file
#   stops the script before a disk is touched.
# @arg $1 string Mountpoint.
# @arg $2 string Pool name (for messages).
mountpoint_ready() {
  local mp=$1 name=$2 files
  [[ -d "$mp" ]] || return 0
  [[ -z "$(findmnt -rn -o TARGET --target "$mp" | grep -Fx "$mp" || true)" ]] \
    || die "$mp already has something mounted: pool $name is not created on top."
  files=$(find "$mp" -mindepth 1 ! -type d -print -quit)
  [[ -z "$files" ]] || die "$mp has files (e.g. $files): move them before creating pool $name. No disk was touched."
  if [[ -n "$(find "$mp" -mindepth 1 -print -quit)" ]]; then
    act find "$mp" -mindepth 1 -depth -type d -empty -delete
    (( OMVE_DRY_RUN )) || info "Removed the empty folders that were in $mp"
  fi
}

# @description Create a pool from the profile's "create" list (vdevs), with every safety check.
# @arg $1 string Pool JSON from the profile.
pool_create() {
  local pool=$1 name mp vdevs wipe vdev type disk state args=() dirty=()
  name=$(jq -r '.name' <<< "$pool"); mp=$(jq -r '.mountpoint // empty' <<< "$pool")
  wipe=$(jq -r '.wipe // false' <<< "$pool")
  vdevs=$(jq -c '.create // [] | .[]' <<< "$pool")
  [[ -n "$vdevs" ]] || die "Pool $name does not exist and the profile does not say which disks to create it with (create:). Create it in the OMV web UI or describe it."
  while IFS= read -r vdev; do
    type=$(jq -r 'keys[0]' <<< "$vdev")
    [[ "$type" =~ ^(mirror|raidz|raidz1|raidz2|raidz3|stripe)$ ]] || die "Invalid vdev type in $name: $type"
    [[ "$type" != "stripe" ]] && args+=("$type")
    while IFS= read -r disk; do
      state=$(disk_state "$disk") || die "Disk $disk of pool $name is not in /dev/disk/by-id/"
      case "$state" in
        busy) die "Disk $disk is in use (another pool or mounted). Not touched." ;;
        data) dirty+=("$disk") ;;
      esac
      args+=("/dev/disk/by-id/$disk")
    done < <(jq -r '.[keys[0]][]' <<< "$vdev")
  done <<< "$vdevs"
  [[ -z "$mp" ]] || mountpoint_ready "$mp" "$name"
  if (( ${#dirty[@]} )); then
    [[ "$wipe" == "true" ]] || die "Disks with data for $name: ${dirty[*]}. To erase them set wipe: true on the profile's pool."
    (( OMVE_DRY_RUN )) && { warn "[dry-run] Would erase: ${dirty[*]}"; }
    if (( ! OMVE_DRY_RUN )); then
      have_tty || die "Erasing disks must be confirmed in a terminal"
      warn "EVERYTHING will be ERASED on: ${dirty[*]}"
      local answer; read -r -p "  Type the pool name ($name) to confirm: " answer < /dev/tty
      [[ "$answer" == "$name" ]] || die "Wrong confirmation: no disk was touched."
      for disk in "${dirty[@]}"; do act wipefs -a "/dev/disk/by-id/$disk"; done
    fi
  fi
  act zpool create -o ashift=12 -O compression=lz4 -O atime=off -O xattr=sa -O acltype=posixacl \
    ${mp:+-O mountpoint="$mp"} "$name" "${args[@]}"
  (( OMVE_DRY_RUN )) || ok "Pool $name created: ${args[*]}"
}

# @description Make sure every pool of the profile is there: checked, imported (unless
#   `import: false`, to rebuild it from scratch) or created.
storage_pools() {
  local pool name
  while IFS= read -r pool; do
    name=$(jq -r '.name' <<< "$pool")
    if pool_exists "$name"; then ok "Pool $name present ($(zpool list -H -o health "$name"))"
    elif pool_importable "$name" && [[ "$(jq -r '.import' <<< "$pool")" != "false" ]]; then
      act zpool import "$name"; ok "Pool $name imported"
    else
      pool_create "$pool"
    fi
  done < <(cfg_json '.pools')
}

# @description Base properties for every pool and block cloning (asks: it cannot be undone).
# @arg $1 string Pool name.
pool_tune() {
  local name=$1 k v cur kv
  pool_exists "$name" || { (( OMVE_DRY_RUN )) && info "[dry-run] settings and block cloning on $name"; return 0; }
  for kv in compression=lz4 atime=off xattr=sa acltype=posixacl; do
    k=${kv%%=*}; v=${kv#*=}
    cur=$(zfs get -H -o value "$k" "$name")
    [[ "$cur" == "$v" || ( "$k" == acltype && "$cur" == posix ) ]] || act zfs set "$kv" "$name"
  done
  # SSD/NVMe pools: TRIM as blocks are freed (spec 0.16 AC5).
  if [[ "$(jq -r --arg n "$name" '.pools[] | select(.name == $n) | .role' <<< "$OMVE_CFG")" == "fast" \
     && "$(zpool get -H -o value autotrim "$name")" != "on" ]]; then
    act zpool set autotrim=on "$name"
  fi
  cur=$(zpool get -H -o value feature@block_cloning "$name" 2>/dev/null || echo unsupported)
  if [[ "$cur" == "disabled" ]]; then
    if ask "Turn on block cloning on $name (instant moves between datasets; cannot be undone)?"; then
      act zpool set feature@block_cloning=enabled "$name"
    else warn "Block cloning not turned on for $name: moves between datasets will copy the data"; fi
  fi
  ok "Pool $name: lz4, atime=off, xattr=sa, POSIX ACL, block cloning $(zpool get -H -o value feature@block_cloning "$name" 2>/dev/null)"
}

# @description Create a dataset or update its properties; never over a folder that has data.
# @arg $1 string Dataset JSON from the profile.
dataset_ensure() {
  local ds=$1 path props k v cur mp opts=()
  path=$(jq -r '.path' <<< "$ds")
  pool_exists "${path%%/*}" || { (( OMVE_DRY_RUN )) && { info "[dry-run] dataset $path (pool not created yet)"; return 0; }; die "The pool of $path does not exist"; }
  props=$(jq -c '.properties // {}' <<< "$ds")
  if zfs list -H -o name "$path" >/dev/null 2>&1; then
    while IFS=$'\t' read -r k v; do
      cur=$(zfs get -H -o value "$k" "$path")
      [[ "$cur" == "$v" ]] || act zfs set "$k=$v" "$path"
    done < <(jq -r 'to_entries[] | [.key, (.value|tostring)] | @tsv' <<< "$props")
    ok "Dataset $path present"
    return 0
  fi
  mp="$(zfs get -H -o value mountpoint "$(dirname "$path")")/$(basename "$path")"
  if [[ -d "$mp" && -n "$(ls -A "$mp" 2>/dev/null)" ]] && ! mountpoint -q "$mp"; then
    die "$mp is already a folder with data: dataset $path is not created on top. Move that data by hand."
  fi
  while IFS=$'\t' read -r k v; do opts+=(-o "$k=$v"); done < <(jq -r 'to_entries[] | [.key, (.value|tostring)] | @tsv' <<< "$props")
  act zfs create "${opts[@]}" "$path"
  ok "Dataset $path created$([[ "$props" == "{}" ]] || printf ' %s' "$props")"
}

# @description Create a folder (if missing) and set its owner, mode and, optionally, a default ACL
#   that gives the group rwx on everything created inside.
# @arg $1 string Folder.
# @arg $2 string Owner user.
# @arg $3 string Owner group.
# @arg $4 string Mode, e.g. 2770.
# @arg $5 string "true" for the default ACL.
folder_perms() {
  local dir=$1 user=$2 group=$3 mode=$4 acl=$5
  [[ -d "$dir" ]] || act mkdir -p "$dir"
  act chown "$user:$group" "$dir"
  act chmod "$mode" "$dir"
  if [[ "$acl" == "true" ]]; then
    act setfacl -m "g:$group:rwx" -d -m "u::rwx,g::rwx,g:$group:rwx,o::---" "$dir"
  fi
}

# @description Folders, owner (user:group), mode and default ACL of a dataset, as the profile says.
#   A stack folder (direct child of the `use: compose` dataset) is left to OMV's Compose plugin,
#   which sets its own owner and mode on every apply (they would flip back and forth): there the
#   owner only applies to the dataset's `folders` (e.g. data/ of a container that runs as a user).
# @arg $1 string Dataset JSON from the profile.
dataset_layout() {
  local ds=$1 path mp user group mode acl f dir compose start=0
  path=$(jq -r '.path' <<< "$ds")
  zfs list -H -o name "$path" >/dev/null 2>&1 || return 0
  mp=$(zfs get -H -o value mountpoint "$path")
  user=$(jq -r '.owner.user // "root"' <<< "$ds")
  group=$(jq -r '.owner.group // "root"' <<< "$ds"); mode=$(jq -r '.owner.mode // "0755"' <<< "$ds")
  acl=$(jq -r '.owner.acl // false' <<< "$ds")
  compose=$(jq -r '[.datasets[]? | select(.use == "compose") | .path][0] // ""' <<< "$OMVE_CFG")
  [[ -n "$compose" && "${path%/*}" == "$compose" ]] && start=1
  local dirs=("$mp")
  mapfile -t -O 1 dirs < <(jq -r --arg m "$mp" '.folders // [] | .[] | $m + "/" + .' <<< "$ds")
  for dir in "${dirs[@]:start}"; do folder_perms "$dir" "$user" "$group" "$mode" "$acl"; done
  f=$(jq -r '.folders // [] | join(", ")' <<< "$ds")
  if (( start )); then
    ok "$mp: stack folder (managed by the Compose plugin)${f:+; folders $f: $user:$group $mode}"
  else
    ok "$mp: $user:$group $mode${f:+, folders: $f}$([[ $acl == true ]] && echo ', inherited ACL')"
  fi
}

# @description OMV mount entry uuid of a ZFS dataset (registered by Zfs.doDiscover).
# @arg $1 string Dataset path.
# @stdout The uuid, or nothing.
mntent_uuid() {
  omv-confdbadm read conf.system.filesystem.mountpoint | jq -r --arg n "$1" '.[] | select(.fsname == $n) | .uuid' | head -n 1
}

# @description Shared folder uuid by name.
# @arg $1 string Shared folder name.
# @stdout The uuid, or nothing.
share_uuid() {
  omv-confdbadm read conf.system.sharedfolder | jq -r --arg n "$1" '.[] | select(.name == $n) | .uuid' | head -n 1
}

# @description OMV shared folder on a dataset root, its privileges and its Samba share.
# @arg $1 string Dataset JSON from the profile.
dataset_share() {
  local ds=$1 path name mnt
  name=$(jq -r '.share.name // empty' <<< "$ds"); [[ -n "$name" ]] || return 0
  path=$(jq -r '.path' <<< "$ds")
  if (( OMVE_DRY_RUN )); then info "[dry-run] shared folder '$name' on $path"; return 0; fi
  mnt=$(mntent_uuid "$path")
  [[ -n "$mnt" || -n "$(share_uuid "$name")" ]] || die "OMV does not know the file system $path (Zfs.doDiscover did not register it)"
  share_setup "$name" "$mnt" "/" "$(jq -r '.share.samba // [] | .[]' <<< "$ds")" "$path"
}

# @description OMV shared folder (created if missing), Samba privileges and Samba share.
# @arg $1 string Shared folder name.
# @arg $2 string Mount entry uuid it lives on.
# @arg $3 string Folder inside that file system ("/" or "media/").
# @arg $4 string Samba users, one per line (may be empty).
# @arg $5 string Where it is, for messages.
share_setup() {
  local name=$1 mnt=$2 rel=$3 users=$4 where=$5 uuid u priv smb cur
  uuid=$(share_uuid "$name")
  if [[ -z "$uuid" ]]; then
    omv_rpc ShareMgmt set "$(jq -nc --arg u "$OMVE_NEW_UUID" --arg n "$name" --arg m "$mnt" --arg r "$rel" \
      '{uuid: $u, name: $n, reldirpath: $r, comment: "OMVE", mntentref: $m, mode: "775"}')" >/dev/null
    uuid=$(share_uuid "$name")
    ok "Shared folder '$name' created on $where"
  else
    cur=$(omv-confdbadm read --uuid "$uuid" conf.system.sharedfolder)
    if [[ -n "$mnt" ]] && jq -e --arg m "$mnt" --arg r "$rel" '.mntentref != $m or .reldirpath != $r' <<< "$cur" >/dev/null; then
      omv_rpc ShareMgmt set "$(jq -c --arg m "$mnt" --arg r "$rel" '{uuid, name, reldirpath: $r, comment, mntentref: $m, mode: "775"}' <<< "$cur")" >/dev/null
      ok "Shared folder '$name' now on $where"
    else
      ok "Shared folder '$name' present"
    fi
  fi
  [[ -n "$users" ]] || return 0
  priv=$(for u in $users; do jq -nc --arg n "$u" '{type: "user", name: $n, perms: 7}'; done | jq -sc .)
  omv_rpc ShareMgmt setPrivileges "$(jq -nc --arg u "$uuid" --argjson p "$priv" '{uuid: $u, privileges: $p}')" >/dev/null
  smb=$(omv-confdbadm read conf.service.smb.share | jq -r --arg s "$uuid" '.[] | select(.sharedfolderref == $s) | .uuid' | head -n 1)
  if [[ -z "$smb" ]]; then
    omv_rpc SMB setShare "$(jq -nc --arg u "$OMVE_NEW_UUID" --arg s "$uuid" '{uuid: $u, enable: true,
      sharedfolderref: $s, comment: "OMVE", guest: "no", readonly: false, browseable: true,
      recyclebin: false, recyclemaxsize: 0, recyclemaxage: 0, hidedotfiles: true, inheritacls: true,
      inheritpermissions: false, easupport: false, storedosattributes: false, hostsallow: "",
      hostsdeny: "", audit: false, timemachine: false, extraoptions: ""}')" >/dev/null
    ok "Samba: share '$name' for $(paste -sd, <<< "$users") (read and write)"
  else
    ok "Samba: share '$name' present ($(paste -sd, <<< "$users"))"
  fi
}

# @description Turn Samba on (only when some dataset is shared over Samba).
smb_enable() {
  local s
  [[ -n "$(jq -r '[(.datasets // [] | .[]), (if .array.enabled == true then .array.folders[] else empty end)
    | .share.samba // [] | .[]] | .[0] // empty' <<< "$OMVE_CFG")" ]] || return 0
  (( OMVE_DRY_RUN )) && { info "[dry-run] turn on Samba"; return 0; }
  s=$(omv_rpc SMB getSettings)
  if [[ "$(jq -r '.enable' <<< "$s")" != "true" ]]; then
    omv_rpc SMB setSettings "$(jq -c '.enable = true' <<< "$s")" >/dev/null
    ok "Samba turned on"
  else ok "Samba on"; fi
  smb_auth_audit
}

# @description Make Samba log failed logins (user + IP) for SpyTower "Eventos": OMV's log
#   levels never include them, so `log level = <OMV level> auth_audit:2` is added to the Samba
#   extra options (the user's own lines are kept). Only when no auth_audit is there yet.
smb_auth_audit() {
  local s x
  s=$(omv_rpc SMB getSettings)
  x=$(jq -r '.extraoptions // ""' <<< "$s")
  if [[ "$x" == *auth_audit* ]]; then
    ok "Samba: failed logins are logged"
    return 0
  fi
  omv_rpc SMB setSettings "$(jq -c '.extraoptions = ((if (.extraoptions // "") == "" then "" else .extraoptions + "\n" end)
      + "log level = \(.loglevel // 0) auth_audit:2")' <<< "$s")" >/dev/null
  ok "Samba: now logs failed logins (for Events)"
}

# @description Block 3 entry point: pools, datasets, OMV shares and Samba from the profile.
setup_storage() {
  title "Block 3: storage$( (( OMVE_DRY_RUN )) && echo ' (dry run: nothing is changed)')"
  if [[ "$(cfg '.pools | length' 0)" == "0" ]] && ! array_on; then
    ok "The profile describes no pools: nothing to do"
    return 0
  fi
  storage_pools
  local pool ds
  while IFS= read -r pool; do pool_tune "$(jq -r '.name' <<< "$pool")"; done < <(cfg_json '.pools')
  # Parents before children, whatever the order in the profile.
  while IFS= read -r ds; do dataset_ensure "$ds"; done < <(cfg_json '.datasets | sort_by(.path | split("/") | length)')
  while IFS= read -r ds; do dataset_layout "$ds"; done < <(cfg_json '.datasets | sort_by(.path | split("/") | length)')
  if (( ! OMVE_DRY_RUN )); then
    omv_rpc Zfs doDiscover '{"addMissing": true, "deleteStale": false}' >/dev/null
    ok "OMV knows every dataset (Zfs.doDiscover)"
  fi
  smb_enable
  while IFS= read -r ds; do dataset_share "$ds"; done < <(cfg_json '.datasets')
  (( OMVE_DRY_RUN )) || omv_apply
  setup_array
}
