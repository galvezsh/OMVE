# shellcheck shell=bash
# @file health.sh
# @brief Block 6: SMART, scrubs, snapshots, disk spin-down (APM or hd-idle), system disk image and the mail check.
# @description
#   Everything is configured the OMV way (Smart, Zfs and Backup RPCs) so it shows in the web UI,
#   and each job is tagged "OMVE" in its comment so re-runs find it instead of duplicating it.

OMVE_TAG="OMVE"

# @description Whole-disk by-id names of every disk in a pool.
# @arg $1 string Pool name.
# @stdout One /dev/disk/by-id/... path per line.
pool_disks() {
  zpool status -P "$1" 2>/dev/null | awk '$1 ~ "^/dev/disk/by-id/" {print $1}' | sed -E 's/-part[0-9]+$//' | sort -u
}

# @description Whole-disk by-id paths of the array tier (data and parity), if it is on.
# @stdout One /dev/disk/by-id/... path per line.
array_disk_paths() {
  array_on || return 0
  # shellcheck disable=SC2153  # OMVE_CFG is set by config.sh
  jq -r '.array.data[], .array.parity[] | "/dev/disk/by-id/" + .' <<< "$OMVE_CFG"
}

# @description Every disk OMVE watches: pool members and array disks.
# @stdout One /dev/disk/by-id/... path per line.
watched_disks() {
  local pool
  for pool in $(cfg_json '.pools' | jq -r '.name'); do pool_disks "$pool"; done
  array_disk_paths
}

# @description Kernel device (/dev/sdX) of a by-id path.
# @arg $1 string /dev/disk/by-id/... path.
# @stdout The /dev/sdX path.
dev_of() { readlink -f "$1"; }

# @description SMART on, not waking sleeping disks; every pool and array disk monitored; short
#   weekly and long monthly self-tests.
setup_smart() {
  local s disk dev jobs t
  s=$(omv_rpc Smart getSettings)
  if [[ "$(jq -r '.enable' <<< "$s")" != "true" || "$(jq -r '.powermode' <<< "$s")" != "standby" ]]; then
    omv_rpc Smart setSettings "$(jq -c '{enable: true, interval: 1800, powermode: "standby", tempdiff: (.tempdiff // 0), tempmax: (.tempmax // 0)}' <<< "$s")" >/dev/null
  fi
  jobs=$(omv-confdbadm read conf.service.smartmontools.job)
  for disk in $(watched_disks); do
    [[ -e "$disk" ]] || continue
    dev=$(dev_of "$disk")
    omv_rpc_try Smart setDeviceSettings "$(jq -nc --arg u "$OMVE_NEW_UUID" --arg d "$dev" '{uuid: $u, devicefile: $d, enable: true}')" >/dev/null 2>&1 \
      || warn "SMART not available on $disk (usual on virtual disks)"
    for t in S L; do
      jq -e --arg c "$OMVE_TAG $t $(basename "$disk")" '.[] | select(.comment == $c)' <<< "$jobs" >/dev/null && continue
      omv_rpc_try Smart setScheduledTest "$(jq -nc --arg u "$OMVE_NEW_UUID" --arg d "$dev" --arg t "$t" --arg c "$OMVE_TAG $t $(basename "$disk")" \
        '{uuid: $u, enable: true, devicefile: $d, type: $t, comment: $c, month: "*",
          hour: (if $t == "S" then "03" else "04" end),
          dayofmonth: (if $t == "S" then "*" else "01" end),
          dayofweek: (if $t == "S" then "7" else "*" end)}')" >/dev/null 2>&1 \
        || warn "Could not schedule the SMART $t test of $disk"
    done
  done
  ok "SMART: pool and array disks monitored (sleeping disks are not woken), short test weekly and long test monthly"
}

# @description Monthly scrub per pool with an e-mail on errors (skipped if a job already covers it).
setup_scrubs() {
  local jobs pool
  jobs=$(omv-confdbadm read conf.service.zfs.scrubjob 2>/dev/null || echo '[]')
  for pool in $(cfg_json '.pools' | jq -r '.name'); do
    pool_exists "$pool" || continue
    if jq -e --arg p "$pool" '.[] | select(.pool == $p or .pool == "*")' <<< "$jobs" >/dev/null; then
      ok "Scrub of $pool already scheduled"; continue
    fi
    omv_rpc Zfs setScrubJob "$(jq -nc --arg u "$OMVE_NEW_UUID" --arg p "$pool" --arg c "$OMVE_TAG scrub $pool" \
      '{uuid: $u, enable: true, pool: $p, execution: "monthly", minute: ["0"], hour: ["2"], dayofmonth: ["1"],
        month: ["*"], dayofweek: ["*"], everynminute: false, everynhour: false, everyndayofmonth: false,
        sendemail: true, emailonerror: true, comment: $c}')" >/dev/null
    ok "Monthly scrub of $pool scheduled (e-mail on errors)"
  done
}

# @description Snapshot jobs from each dataset's `snapshots:` policy (hourly/daily/weekly/monthly: count).
setup_snapshots() {
  local ds path rec jobs unit keep comment old uuid n=0
  jobs=$(omv-confdbadm read conf.service.zfs.snapshotjob 2>/dev/null || echo '[]')
  while IFS= read -r ds; do
    path=$(jq -r '.path' <<< "$ds")
    zfs list -H -o name "$path" >/dev/null 2>&1 || continue
    rec=$(jq -r '.snapshots.recursive // false' <<< "$ds")
    for unit in hourly daily weekly monthly; do
      keep=$(jq -r --arg u "$unit" '.snapshots[$u] // empty' <<< "$ds")
      [[ -n "$keep" ]] || continue
      comment="$OMVE_TAG $unit $path"
      # Existing job (found by its comment): kept as is unless the profile changed it.
      old=$(jq -c --arg c "$comment" '[.[] | select(.comment == $c)][0] // empty' <<< "$jobs")
      if [[ -n "$old" ]] && jq -e --argjson k "$keep" --argjson r "$rec" \
           '.retention == $k and .recursive == $r' <<< "$old" >/dev/null; then n=$((n + 1)); continue; fi
      uuid=$(jq -r '.uuid // empty' <<< "$old"); uuid=${uuid:-$OMVE_NEW_UUID}
      omv_rpc Zfs setSnapshotJob "$(jq -nc --arg u "$uuid" --arg d "$path" --arg e "$unit" --argjson k "$keep" \
        --arg c "$comment" --argjson r "$rec" \
        '{uuid: $u, enable: true, dataset: $d, prefix: ("omve-" + $e), retention: $k, retentionunit: "count",
          recursive: $r, execution: $e, minute: ["0"], hour: ["3"], dayofmonth: ["*"], month: ["*"], dayofweek: ["*"],
          everynminute: false, everynhour: false, everyndayofmonth: false, sendemail: false, emailonerror: true,
          comment: $c}')" >/dev/null
      n=$((n + 1))
      ok "Snapshots $unit of $path (keep $keep$([[ $rec == true ]] && echo ', with its children at once'))"
    done
  done < <(cfg_json '.datasets')
  ok "Snapshot tasks in the profile: $n"
}

# @description Spin-down minutes for a pool: its `spindown_minutes`, else `disks.spindown_minutes`.
# @arg $1 string Pool entry (JSON) from the profile.
# @stdout Minutes (0 = never).
pool_spindown() {
  jq -r --argjson d "$(cfg '.disks.spindown_minutes' 20)" '.spindown_minutes // $d' <<< "$1"
}

# @description hdparm/smartctl standby code for a number of minutes (1-20 min in 5 s steps,
#   then 30 min steps up to 5.5 h).
# @arg $1 int Minutes (> 0).
# @stdout Standby code (1-251).
standby_code() {
  local m=$1
  if (( m <= 20 )); then echo $(( m * 12 )); else
    local c=$(( 240 + (m + 29) / 30 )); echo $(( c > 251 ? 251 : c )); fi
}

# @description True when the disk has APM (Advanced Power Management).
# @arg $1 string Kernel device (/dev/sdX).
# @exitcode 0 APM available; 1 not available or unknown.
has_apm() {
  local out
  out=$(smartctl -g apm "$1" 2>/dev/null || true)
  grep -q "APM level is\|APM feature is: *Disabled" <<< "$out"
}

# @description Store the disk's power settings in OMV (Storage → Disks → Edit): APM 127 (lowest
#   level that still allows standby), standby timer, write cache on. Updates OMV's entry if any.
# @arg $1 string Kernel device (/dev/sdX).
# @arg $2 int Standby code (see standby_code).
# @exitcode 0 Changed; 1 already as wanted.
set_disk_power() {
  local dev=$1 code=$2 byid cur uuid
  byid=$(find -L /dev/disk/by-id -samefile "$dev" -name 'ata-*' 2>/dev/null | head -n1)
  cur=$(omv-confdbadm read conf.system.hdparm | jq -c --arg a "$dev" --arg b "${byid:-$dev}" \
        '[.[] | select(.devicefile == $a or .devicefile == $b)][0] // empty')
  if [[ -n "$cur" ]] && jq -e --argjson c "$code" '.apm == 127 and .spindowntime == $c and .writecache == true' <<< "$cur" >/dev/null; then
    return 1
  fi
  uuid=$(jq -r '.uuid // empty' <<< "$cur"); uuid=${uuid:-$OMVE_NEW_UUID}
  omv_rpc DiskMgmt setHdParm "$(jq -nc --arg u "$uuid" --arg d "$dev" --argjson c "$code" \
    '{uuid: $u, devicefile: $d, apm: 127, aam: 0, spindowntime: $c, writecache: true}')" >/dev/null
}

# @description Standby for one hard disk (SSDs are skipped): APM through OMV, else an hd-idle
#   option. Updates setup_spindown's changed, apm and opts.
# @arg $1 int Minutes.
# @arg $2 string /dev/disk/by-id/... path.
spindown_disk() {
  local mins=$1 disk=$2 dev
  dev=$(dev_of "$disk")
  [[ "$(cat "/sys/block/$(basename "$dev")/queue/rotational" 2>/dev/null)" == 1 ]] || return 0
  if has_apm "$dev"; then
    set_disk_power "$dev" "$(standby_code "$mins")" && changed=1
    apm+=("$(basename "$disk") ($mins min)")
  else
    opts+=" -a $disk -i $((mins * 60))"
  fi
}

# @description Disk standby for the hard disks of every pool and of array (SSDs are skipped): the disk's own
#   timer through OMV when it has APM, hd-idle for the disks without it (e.g. WD Red SMR).
#   Minutes per pool: `spindown_minutes` (0 = never), default `disks.spindown_minutes`.
setup_spindown() {
  local pool name mins disk changed=0 apm=() opts="-i 0" want
  while IFS= read -r pool; do
    name=$(jq -r '.name' <<< "$pool"); mins=$(pool_spindown "$pool")
    [[ "$mins" =~ ^[0-9]+$ ]] || die "spindown_minutes of pool $name is not a number: $mins"
    (( mins > 0 )) || continue
    for disk in $(pool_disks "$name"); do spindown_disk "$mins" "$disk"; done
  done < <(cfg_json '.pools')
  mins=$(cfg '.disks.spindown_minutes' 20)
  if (( mins > 0 )); then
    for disk in $(array_disk_paths); do [[ -e "$disk" ]] && spindown_disk "$mins" "$disk"; done
  fi

  if (( changed )); then
    omv_apply
    run systemctl start smartctl-hdparm.service
  fi
  (( ${#apm[@]} )) && ok "Disks with APM: they spin down by themselves (OMV setting): ${apm[*]}"

  if [[ "$opts" == "-i 0" ]]; then
    if grep -q "Managed by OMVE" /etc/default/hd-idle 2>/dev/null; then
      printf '%s\n' "# Managed by OMVE: no disk needs hd-idle." "START_HD_IDLE=false" > /etc/default/hd-idle
      run systemctl disable --now hd-idle
    fi
    (( ${#apm[@]} )) || ok "Disk standby: no hard disk to spin down"
    return 0
  fi
  want=$(printf '%s\n' "# Managed by OMVE: hard disks without APM (pools with spindown)." "START_HD_IDLE=true" "HD_IDLE_OPTS=\"$opts\"")
  if [[ "$(cat /etc/default/hd-idle 2>/dev/null)" != "$want" ]]; then
    printf '%s\n' "$want" > /etc/default/hd-idle
    run systemctl enable hd-idle
    run systemctl restart hd-idle
  fi
  ok "hd-idle: disks without APM spin down after their idle time"
}

# @description Weekly image of the system disk with the backup plugin on the `use: backup` dataset.
setup_system_backup() {
  local share uuid cfg want unit=/etc/systemd/system/omve-sysbackup
  share=$(dataset_share_for backup)
  [[ -n "$share" ]] || { warn "No 'use: backup' dataset: the system disk image is not scheduled"; return 0; }
  uuid=$(share_uuid "$share"); [[ -n "$uuid" ]] || die "Shared folder '$share' for the backups does not exist"
  ensure_packages openmediavault-backup
  cfg=$(omv_rpc Backup get)
  want=$(jq -c --arg s "$uuid" --arg m "$(cfg '.health.system_backup.method' dd)" --argjson k "$(cfg '.health.system_backup.keep' 4)" \
    '{sharedfolderref: $s, method: $m, root: (.root // ""), extraoptions: (.extraoptions // ""), keep: $k,
      keepmode: "count", passwd: "", verbose: false}' <<< "$cfg")
  if [[ "$(jq -c '{s: .sharedfolderref, m: .method, k: .keep}' <<< "$cfg")" != "$(jq -c '{s: .sharedfolderref, m: .method, k: .keep}' <<< "$want")" ]]; then
    omv_rpc Backup set "$want" >/dev/null
  fi
  printf '%s\n' "[Unit]" "Description=OMVE: image of the system disk (openmediavault-backup)" \
    "[Service]" "Type=oneshot" "ExecStart=/usr/sbin/omv-backup" > "$unit.service"
  printf '%s\n' "[Unit]" "Description=OMVE: weekly image of the system disk" "[Timer]" \
    "OnCalendar=Sun *-*-* 05:00" "Persistent=true" "RandomizedDelaySec=15min" "[Install]" "WantedBy=timers.target" > "$unit.timer"
  run systemctl daemon-reload
  run systemctl enable --now omve-sysbackup.timer
  ok "System disk image: weekly in '$share', keep $(jq -r '.keep' <<< "$want")"
  info "To make a rescue USB: OMV web UI → System → Backup → Recovery USB."
}

# @description E-mail for alerts from the profile's `mail:` (Gmail by default: only `to` and the
#   app password are needed). Applied through OMV (System → Notification) only when something
#   differs; then a test e-mail is sent and the queue checked. Without `mail.to` it only warns
#   when OMV's mail is off. The password never reaches the log.
setup_mail() {
  local to user server pw want cur out
  to=$(cfg '.mail.to')
  if [[ -z "$to" ]]; then check_mail; return 0; fi
  load_secrets
  [[ -n "${OMVE_MAIL_PASSWORD:-}" ]] \
    || die "The mail password is missing: mail.password in the profile or OMVE_MAIL_PASSWORD in $OMVE_SECRETS_FILE"
  user=$(cfg '.mail.user'); [[ -n "$user" ]] || user=$to
  server=$(cfg '.mail.server' smtp.gmail.com)
  pw=$OMVE_MAIL_PASSWORD
  [[ "$server" == "smtp.gmail.com" ]] && pw=${pw// /}   # Google shows app passwords in groups of 4
  want=$(jq -cS -n --arg to "$to" --arg user "$user" --arg cc "$(cfg '.mail.cc')" \
    --arg server "$server" --argjson port "$(cfg '.mail.port' 587)" \
    --arg tls "$(cfg '.mail.tls' starttls)" --arg pw "$pw" \
    '{enable: true, server: $server, port: $port, tls: $tls, sender: $user, authenable: true,
      username: $user, password: $pw, primaryemail: $to, secondaryemail: $cc}')
  cur=$(omv_rpc EmailNotification get | jq -cS '{enable, server, port, tls, sender, authenable,
      username, password, primaryemail, secondaryemail}')
  if [[ "$cur" == "$want" ]]; then
    ok "Alert e-mail already set up (to $to)"
    return 0
  fi
  run_secret omv-rpc -u admin EmailNotification set "$want"
  omv_apply
  ok "Alert e-mail set up: $to (server $(jq -r '.server' <<< "$want"))"
  out=$(omv-rpc -u admin EmailNotification sendTestEmail '{}' 2>&1) || true
  if grep -q '"error":{' <<< "$out"; then
    warn "Could not send the test e-mail: $(jq -r '.error.message' <<< "$out" 2>/dev/null)"
    return 0
  fi
  sleep 15
  if [[ "$(postqueue -p 2>/dev/null | tail -n1)" == "Mail queue is empty" ]]; then
    ok "Test e-mail sent to $to: check your inbox (and spam)"
  else
    warn "The test e-mail did not leave: check the address and the app password (queue: sudo mailq)"
  fi
}

# @description Warn when OMV's e-mail notifications are off (alerts would be dropped silently).
check_mail() {
  if [[ "$(omv_rpc EmailNotification get | jq -r '.enable')" == "true" ]]; then
    ok "OMV mail set up: serious alerts and those of SMART, scrubs and backups will arrive"
  else
    warn "OMV mail is off: alerts will be lost. Set mail: in the profile or turn it on in System → Notification."
  fi
}

# @description Block 6 entry point.
setup_health() {
  title "Block 6: health and system image"
  setup_smart
  setup_scrubs
  setup_snapshots
  setup_spindown
  setup_system_backup
  omv_apply
  setup_mail
}
