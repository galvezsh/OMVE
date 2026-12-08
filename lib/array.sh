# shellcheck shell=bash
# @file array.sh
# @brief Block 3 (spec 0.14): hard disks as XFS + MergerFS + SnapRAID through OMV's plugins.
# @description
#   Optional `array:` tier, an alternative to a ZFS pool of hard disks. Every disk gets one GPT
#   partition with XFS labelled <name>-dN (data) or <name>-pN (parity), mounted by OMV; MergerFS
#   pools the data disks at /srv/mergerfs/<name>, bind-mounted at the profile's mountpoint;
#   SnapRAID keeps parity. Disks are found by their by-id name, never by position; a disk
#   already carrying this tier's XFS is reused; nothing is ever removed. Needs storage.sh.

# @description True when the profile turns the array tier on.
array_on() { [[ "$(cfg '.array.enabled')" == "true" ]]; }

# @description Label of the XFS on a disk's first partition, if it belongs to this tier.
# @arg $1 string Disk name under /dev/disk/by-id/.
# @arg $2 string Tier name.
# @stdout The label (e.g. bulk-d2), or nothing.
array_label() {
  local part="/dev/disk/by-id/$1-part1" label
  [[ -e "$part" && "$(blkid -o value -s TYPE "$part" 2>/dev/null)" == "xfs" ]] || return 0
  label=$(blkid -o value -s LABEL "$part" 2>/dev/null)
  [[ "$label" =~ ^$2-[dp][0-9]+$ ]] && printf '%s\n' "$label"
  return 0
}

# @description Next free label number for a kind of disk of the tier.
# @arg $1 string Tier name.
# @arg $2 string Kind: d (data) or p (parity).
# @arg $@ string Labels already given (from this run too).
# @stdout The next label, e.g. bulk-d3.
array_next_label() {
  local name=$1 kind=$2 n=1; shift 2
  while printf '%s\n' "$@" | grep -qx "$name-$kind$n"; do n=$((n + 1)); done
  printf '%s-%s%s\n' "$name" "$kind" "$n"
}

# @description Wipe a disk and give it one GPT partition with XFS and a label.
# @arg $1 string Disk name under /dev/disk/by-id/.
# @arg $2 string Label.
array_format() {
  local dev="/dev/disk/by-id/$1"
  act wipefs -qa "$dev"
  act sgdisk --zap-all "$dev"
  act sgdisk --new=1:0:0 --typecode=1:8300 --change-name=1:"$2" "$dev"
  act partprobe "$dev"
  (( OMVE_DRY_RUN )) && return 0
  udevadm settle
  for _ in $(seq 1 20); do [[ -e "$dev-part1" ]] && break; sleep 0.5; done
  [[ -e "$dev-part1" ]] || die "The partition of $1 did not appear after creating it"
  run mkfs.xfs -f -q -L "$2" "$dev-part1"
  udevadm settle
  ok "Disk $1 prepared: XFS $2"
}

# @description OMV mount entry of a disk's XFS; created (FileSystemMgmt.setMountPoint) if missing.
# @arg $1 string Disk name under /dev/disk/by-id/.
# @stdout The mount entry uuid (nothing in dry-run for a disk not formatted yet).
array_mntent() {
  local part="/dev/disk/by-id/$1-part1" fsuuid fsname mnt
  fsuuid=$(blkid -o value -s UUID "$part" 2>/dev/null || true)
  [[ -n "$fsuuid" ]] || return 0
  fsname="/dev/disk/by-uuid/$fsuuid"
  mnt=$(omv-confdbadm read conf.system.filesystem.mountpoint | jq -r --arg f "$fsname" '.[] | select(.fsname == $f) | .uuid' | head -n 1)
  if [[ -z "$mnt" ]]; then
    (( OMVE_DRY_RUN )) && { info "[dry-run] OMV would mount $1"; return 0; }
    mnt=$(omv_rpc FileSystemMgmt setMountPoint "$(jq -nc --arg i "$fsname" '{id: $i}')" | jq -r '.uuid')
    log "mntent $mnt for $1 ($fsname)"
  fi
  printf '%s\n' "$mnt"
}

# @description Check every disk of the tier before touching any: free, ours, or with data (then
#   wipe: true + the tier name typed); in use or missing stops the script; parity disks must be
#   at least as big as the biggest data disk. Then format the ones that need it.
# @arg $1 string Tier name.
array_disks() {
  local name=$1 kind disk state label size maxdata=0 labels=() todo=() dirty=() answer
  while IFS=$'\t' read -r kind disk; do
    [[ -e "/dev/disk/by-id/$disk" ]] || die "Array disk $disk is not in /dev/disk/by-id/"
    size=$(blockdev --getsize64 "/dev/disk/by-id/$disk")
    if [[ $kind == d ]]; then (( size > maxdata )) && maxdata=$size; fi
    label=$(array_label "$disk" "$name")
    if [[ -n "$label" ]]; then
      [[ "${label#"$name"-}" == "$kind"* ]] || die "$disk has the label $label but the profile lists it as $([[ $kind == d ]] && echo data || echo parity). Not touched."
      labels+=("$label"); continue
    fi
    state=$(disk_state "$disk")
    case "$state" in
      busy) die "Disk $disk is in use (mounted or in a pool). Not touched." ;;
      data) dirty+=("$disk") ;;
    esac
    todo+=("$kind $disk")
  done < <(jq -r '(.array.data[] | "d\t" + .), (.array.parity[] | "p\t" + .)' <<< "$OMVE_CFG")
  while IFS= read -r disk; do
    size=$(blockdev --getsize64 "/dev/disk/by-id/$disk")
    (( size >= maxdata )) || die "Parity disk $disk ($((size / 1000000000)) GB) is smaller than the biggest data disk ($((maxdata / 1000000000)) GB)"
  done < <(jq -r '.array.parity[]' <<< "$OMVE_CFG")
  (( ${#todo[@]} )) || { ok "array $name: every disk already prepared (${labels[*]})"; return 0; }
  if (( ${#dirty[@]} )); then
    [[ "$(cfg '.array.wipe')" == "true" ]] || die "Disks with data for array $name: ${dirty[*]}. To erase them set array.wipe: true in the profile."
    if (( OMVE_DRY_RUN )); then warn "[dry-run] Would erase: ${dirty[*]}"
    else
      have_tty || die "Erasing disks must be confirmed in a terminal"
      warn "EVERYTHING will be ERASED on: ${dirty[*]}"
      read -r -p "  Type the name ($name) to confirm: " answer < /dev/tty
      [[ "$answer" == "$name" ]] || die "Wrong confirmation: no disk was touched."
    fi
  fi
  local item
  for item in "${todo[@]}"; do
    label=$(array_next_label "$name" "${item%% *}" "${labels[@]}")
    labels+=("$label")
    array_format "${item#* }" "$label"
  done
}

# @description Make the mounted MergerFS pool use the branches OMV has (a disk added to a running
#   pool is live at once, without unmounting it under Samba or Docker).
# @arg $1 string Tier name.
# @arg $2 string Branches, colon-separated.
array_live_branches() {
  local ctl="/srv/mergerfs/$1/.mergerfs" cur
  [[ -e "$ctl" ]] || return 0
  cur=$(getfattr -n user.mergerfs.srcmounts --only-values "$ctl" 2>/dev/null | tr ':' '\n' | sort | paste -sd:)
  [[ "$cur" == "$(tr ':' '\n' <<< "$2" | sort | paste -sd:)" ]] && return 0
  act setfattr -n user.mergerfs.branches -v "$2" "$ctl"
  ok "MergerFS $1 mounted: now uses $(tr ':' '\n' <<< "$2" | wc -l) disks"
}

# @description MergerFS pool over the data disks (created, or the new disks added to its paths).
# @arg $1 string Tier name.
# @arg $2 string Data disk mount dirs, colon-separated.
array_mergerfs() {
  local name=$1 paths=$2 cur want policy minfree
  policy=$(cfg '.array.create_policy'); minfree=$(cfg '.array.min_free')
  cur=$(omv-confdbadm read conf.service.mergerfs.pool | jq -c --arg n "$name" '[.[] | select(.name == $n)][0] // empty')
  if [[ -n "$cur" ]]; then
    # Keep every path OMV already has (OMVE never removes a disk), add the new ones.
    want=$(jq -r --arg p "$paths" '(.paths | split(":")) + ($p | split(":")) | unique | join(":")' <<< "$cur")
    if [[ "$want" == "$(jq -r '.paths | split(":") | unique | join(":")' <<< "$cur")" \
       && "$(jq -r '.createpolicy' <<< "$cur")" == "$policy" \
       && "$(jq -r '"\(.minfreespace)\(.minfreespaceunit)"' <<< "$cur")" == "$minfree" ]]; then
      ok "MergerFS $name present ($(tr ':' ' ' <<< "$want"))"; array_live_branches "$name" "$want"; return 0
    fi
    (( OMVE_DRY_RUN )) && { info "[dry-run] MergerFS $name: $want, $policy, $minfree"; return 0; }
    omv_rpc Mergerfs set "$(jq -c --arg p "$want" --arg c "$policy" --argjson m "${minfree%?}" --arg u "${minfree: -1}" \
      '{uuid, name, mntentref, paths: $p, createpolicy: $c, minfreespace: $m, minfreespaceunit: $u, options}' <<< "$cur")" >/dev/null
    ok "MergerFS $name updated: $(tr ':' ' ' <<< "$want")"
    array_live_branches "$name" "$want"
    return 0
  fi
  (( OMVE_DRY_RUN )) && { info "[dry-run] MergerFS $name over $paths ($policy, minimum free $minfree)"; return 0; }
  omv_rpc Mergerfs set "$(jq -nc --arg u "$OMVE_NEW_UUID" --arg n "$name" --arg p "$paths" --arg c "$policy" \
    --argjson m "${minfree%?}" --arg mu "${minfree: -1}" \
    '{uuid: $u, name: $n, paths: $p, createpolicy: $c, minfreespace: $m, minfreespaceunit: $mu,
      options: "cache.files=off,dropcacheonclose=true,category.search=ff"}')" >/dev/null
  ok "MergerFS $name created ($policy, minimum free $minfree)"
}

# @description Bind-mount OMV's /srv/mergerfs/<name> at the profile's mountpoint (systemd unit).
# @arg $1 string Tier name.
# @arg $2 string Mountpoint.
array_bind() {
  local name=$1 mp=$2 src="/srv/mergerfs/$1" unit srcunit want
  unit=$(systemd-escape -p --suffix=mount "$mp"); srcunit=$(systemd-escape -p --suffix=mount "$src")
  want=$(printf '%s\n' "# Managed by OMVE: array $name (MergerFS) at $mp" "[Unit]" \
    "Description=OMVE array $name at $mp" "Requires=$srcunit" "After=$srcunit" "[Mount]" \
    "What=$src" "Where=$mp" "Type=none" "Options=bind" "[Install]" "WantedBy=local-fs.target")
  if [[ "$(cat "/etc/systemd/system/$unit" 2>/dev/null)" == "$want" ]] && mountpoint -q "$mp"; then
    ok "$mp = MergerFS $name"; return 0
  fi
  (( OMVE_DRY_RUN )) && { info "[dry-run] mount $mp = $src"; return 0; }
  mountpoint -q "$mp" || mountpoint_ready "$mp" "array $name"
  printf '%s\n' "$want" > "/etc/systemd/system/$unit"
  run systemctl daemon-reload
  run systemctl enable "$unit"
  run systemctl restart "$unit"
  ok "$mp = MergerFS $name (mount $unit)"
}

# @description SnapRAID array of the tier: data disks (with content files), parity disks and one
#   more content file on the first fast ZFS pool. Only missing drives are added.
# @arg $1 string Tier name.
# @arg $@ string "label mntent" per disk of the tier.
array_snapraid() {
  local name=$1 arr line label mnt kind n fast fastmnt added=0; shift
  if (( OMVE_DRY_RUN )); then info "[dry-run] SnapRAID $name: $*"; return 0; fi
  arr=$(omv-confdbadm read conf.service.snapraid.array | jq -r --arg n "$name" '.[] | select(.name == $n) | .uuid' | head -n 1)
  if [[ -z "$arr" ]]; then
    arr=$(omv_rpc SnapRaid setArray "$(jq -nc --arg u "$OMVE_NEW_UUID" --arg n "$name" '{uuid: $u, name: $n}')" | jq -r '.uuid')
    ok "SnapRAID: array $name created"
  fi
  fast=$(jq -r '[.pools[] | select(.role == "fast") | .name][0] // empty' <<< "$OMVE_CFG")
  fastmnt=""; [[ -n "$fast" ]] && fastmnt=$(mntent_uuid "$fast")
  [[ -n "$fastmnt" ]] && set -- "$@" "$name-content $fastmnt"
  for line in "$@"; do
    read -r label mnt <<< "$line"
    [[ -n "$(omv-confdbadm read conf.service.snapraid.drive | jq -r --arg m "$mnt" '.[] | select(.mntentref == $m) | .uuid')" ]] && continue
    kind=${label#"$name"-}; n=${kind#?}; [[ "$n" =~ ^[0-9]+$ ]] || n=1
    omv_rpc SnapRaid setDrive "$(jq -nc --arg u "$OMVE_NEW_UUID" --arg a "$arr" --arg m "$mnt" --arg l "$label" \
      --arg k "${kind:0:1}" --argjson n "$n" \
      '{uuid: $u, arrayref: $a, mntentref: $m, name: $l, paritysplit: false,
        data: ($k == "d"), parity: ($k == "p"), content: ($k != "p"), paritynum: (if $k == "p" then $n else 1 end)}')" >/dev/null
    ok "SnapRAID $name: $label ($( case ${kind:0:1} in d) echo data;; p) echo "parity $n";; *) echo "content on $fast";; esac))"
    added=1
  done
  (( added )) || ok "SnapRAID $name: data, parity and content already set up"
}

# @description Folders of the tier on every data disk (so epmfs keeps a folder on one disk),
#   with owner, mode and default ACL; then their OMV shared folders and Samba shares.
# @arg $1 string Tier name.
# @arg $@ string Mount dirs of the data disks.
array_folders() {
  local name=$1 f path user group mode acl dir sub pool first; shift
  while IFS= read -r f; do
    path=$(jq -r '.path' <<< "$f")
    user=$(jq -r '.owner.user // "root"' <<< "$f"); group=$(jq -r '.owner.group // "root"' <<< "$f")
    mode=$(jq -r '.owner.mode // "0755"' <<< "$f"); acl=$(jq -r '.owner.acl // false' <<< "$f")
    for dir in "$@"; do
      folder_perms "$dir/$path" "$user" "$group" "$mode" "$acl"
      while IFS= read -r sub; do
        [[ -n "$sub" ]] && folder_perms "$dir/$path/$sub" "$user" "$group" "$mode" "$acl"
      done < <(jq -r '.folders // [] | .[]' <<< "$f")
    done
    ok "array $name/$path on $# disks: $user:$group $mode$([[ $acl == true ]] && echo ', inherited ACL')"
  done < <(cfg_json '.array.folders')
  (( OMVE_DRY_RUN )) && return 0
  pool=$(omv-confdbadm read conf.service.mergerfs.pool | jq -r --arg n "$name" '.[] | select(.name == $n) | .mntentref' | head -n 1)
  # The backups folder is shared from the FIRST data disk itself (not MergerFS): the system
  # image and the backup repository stay together on one disk (spec 0.15 AC2).
  first=$(array_mntent "$(jq -r '.array.data[0]' <<< "$OMVE_CFG")")
  while IFS= read -r f; do
    [[ -n "$(jq -r '.share.name // empty' <<< "$f")" ]] || continue
    if [[ "$(jq -r '.use // empty' <<< "$f")" == "backup" ]]; then
      share_setup "$(jq -r '.share.name' <<< "$f")" "$first" "$(jq -r '.path' <<< "$f")/" \
        "$(jq -r '.share.samba // [] | .[]' <<< "$f")" "array $name/$(jq -r '.path' <<< "$f") (first data disk)"
      continue
    fi
    share_setup "$(jq -r '.share.name' <<< "$f")" "$pool" "$(jq -r '.path' <<< "$f")/" \
      "$(jq -r '.share.samba // [] | .[]' <<< "$f")" "array $name/$(jq -r '.path' <<< "$f")"
  done < <(cfg_json '.array.folders')
}

# @description /etc/omve/array.json for SpyTower: the tier and its disks (label, role, by-id,
#   mount dir), so the page reads them without asking OMV or touching the disks.
# @arg $1 string Tier name.
# @arg $2 string Mountpoint.
# @arg $@ string "label mntent" per disk of the tier.
array_write_info() {
  local name=$1 mp=$2 line label mnt disk disks="[]" mounts d; shift 2
  (( OMVE_DRY_RUN )) && return 0
  mounts=$(omv-confdbadm read conf.system.filesystem.mountpoint)
  for line in "$@"; do
    read -r label mnt <<< "$line"
    disk=""
    while IFS= read -r d; do [[ "$(array_label "$d" "$name")" == "$label" ]] && disk=$d; done \
      < <(jq -r '.array.data[], .array.parity[]' <<< "$OMVE_CFG")
    disks=$(jq -c --arg l "$label" --arg i "$disk" --arg d "$(jq -r --arg u "$mnt" '.[] | select(.uuid == $u) | .dir' <<< "$mounts")" \
      '. + [{label: $l, role: (if ($l | test("-p[0-9]+$")) then "parity" else "data" end), id: $i, dir: $d}]' <<< "$disks")
  done
  write_if_changed /etc/omve/array.json "$(jq -n --arg n "$name" --arg m "$mp" --argjson d "$disks" \
    '{name: $n, mountpoint: $m, pool: ("/srv/mergerfs/" + $n), conf: ("/etc/snapraid/" + $n + ".conf"), disks: $d}')" || true
}

# @description array tier entry point (called by setup_storage after the ZFS pools).
setup_array() {
  array_on || return 0
  local name mp disk label mnt dirs=() drives=() d
  name=$(cfg '.array.name'); mp=$(cfg '.array.mountpoint')
  if (( OMVE_DRY_RUN )); then info "[dry-run] plugins openmediavault-mergerfs and openmediavault-snapraid"
  else ensure_packages openmediavault-mergerfs openmediavault-snapraid xfsprogs; fi
  array_disks "$name"
  while IFS= read -r disk; do
    mnt=$(array_mntent "$disk"); [[ -n "$mnt" ]] || continue
    drives+=("$(array_label "$disk" "$name") $mnt")
  done < <(jq -r '.array.data[], .array.parity[]' <<< "$OMVE_CFG")
  (( OMVE_DRY_RUN )) || omv_apply   # mounts the disks under /srv
  for d in "${drives[@]}"; do
    [[ "${d%% *}" == "$name"-d* ]] || continue
    dirs+=("$(omv-confdbadm read conf.system.filesystem.mountpoint | jq -r --arg u "${d#* }" '.[] | select(.uuid == $u) | .dir')")
  done
  (( OMVE_DRY_RUN )) && (( ! ${#dirs[@]} )) && { info "[dry-run] MergerFS, mount on $mp, SnapRAID and folders after preparing the disks"; return 0; }
  for d in "${dirs[@]}"; do mountpoint -q "$d" || die "OMV has not mounted $d"; done
  array_mergerfs "$name" "$(IFS=:; echo "${dirs[*]}")"
  array_snapraid "$name" "${drives[@]}"
  (( OMVE_DRY_RUN )) || omv_apply   # mounts MergerFS, writes snapraid.conf
  array_bind "$name" "$mp"
  array_write_info "$name" "$mp" "${drives[@]}"
  array_folders "$name" "${dirs[@]}"
  (( OMVE_DRY_RUN )) || omv_apply   # shared folders and Samba
}
