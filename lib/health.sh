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

# @description Kernel device (/dev/sdX) of a by-id path.
# @arg $1 string /dev/disk/by-id/... path.
# @stdout The /dev/sdX path.
dev_of() { readlink -f "$1"; }

# @description SMART on, not waking sleeping disks; every pool disk monitored; short weekly and
#   long monthly self-tests.
setup_smart() {
  local s disk dev jobs pool t
  s=$(omv_rpc Smart getSettings)
  if [[ "$(jq -r '.enable' <<< "$s")" != "true" || "$(jq -r '.powermode' <<< "$s")" != "standby" ]]; then
    omv_rpc Smart setSettings "$(jq -c '{enable: true, interval: 1800, powermode: "standby", tempdiff: (.tempdiff // 0), tempmax: (.tempmax // 0)}' <<< "$s")" >/dev/null
  fi
  jobs=$(omv-confdbadm read conf.service.smartmontools.job)
  for pool in $(cfg_json '.pools' | jq -r '.name'); do
    for disk in $(pool_disks "$pool"); do
      dev=$(dev_of "$disk")
      omv_rpc_try Smart setDeviceSettings "$(jq -nc --arg u "$OMVE_NEW_UUID" --arg d "$dev" '{uuid: $u, devicefile: $d, enable: true}')" >/dev/null 2>&1 \
        || warn "SMART no disponible en $disk (habitual en discos virtuales)"
      for t in S L; do
        jq -e --arg c "$OMVE_TAG $t $(basename "$disk")" '.[] | select(.comment == $c)' <<< "$jobs" >/dev/null && continue
        omv_rpc_try Smart setScheduledTest "$(jq -nc --arg u "$OMVE_NEW_UUID" --arg d "$dev" --arg t "$t" --arg c "$OMVE_TAG $t $(basename "$disk")" \
          '{uuid: $u, enable: true, devicefile: $d, type: $t, comment: $c, month: "*",
            hour: (if $t == "S" then "03" else "04" end),
            dayofmonth: (if $t == "S" then "*" else "01" end),
            dayofweek: (if $t == "S" then "7" else "*" end)}')" >/dev/null 2>&1 \
          || warn "No se pudo programar la prueba SMART $t de $disk"
      done
    done
  done
  ok "SMART: discos de los pools vigilados (sin despertar a los dormidos), prueba corta semanal y larga mensual"
}

# @description Monthly scrub per pool with an e-mail on errors (skipped if a job already covers it).
setup_scrubs() {
  local jobs pool
  jobs=$(omv-confdbadm read conf.service.zfs.scrubjob 2>/dev/null || echo '[]')
  for pool in $(cfg_json '.pools' | jq -r '.name'); do
    pool_exists "$pool" || continue
    if jq -e --arg p "$pool" '.[] | select(.pool == $p or .pool == "*")' <<< "$jobs" >/dev/null; then
      ok "Scrub de $pool ya programado"; continue
    fi
    omv_rpc Zfs setScrubJob "$(jq -nc --arg u "$OMVE_NEW_UUID" --arg p "$pool" --arg c "$OMVE_TAG scrub $pool" \
      '{uuid: $u, enable: true, pool: $p, execution: "monthly", minute: ["0"], hour: ["2"], dayofmonth: ["1"],
        month: ["*"], dayofweek: ["*"], everynminute: false, everynhour: false, everyndayofmonth: false,
        sendemail: true, emailonerror: true, comment: $c}')" >/dev/null
    ok "Scrub mensual de $pool programado (correo si hay errores)"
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
      ok "Snapshots $unit de $path (se guardan $keep$([[ $rec == true ]] && echo ', con sus hijos a la vez'))"
    done
  done < <(cfg_json '.datasets')
  ok "Tareas de snapshots del perfil: $n"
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

# @description Disk standby for the hard disks of every pool (SSDs are skipped): the disk's own
#   timer through OMV when it has APM, hd-idle for the disks without it (e.g. WD Red SMR).
#   Minutes per pool: `spindown_minutes` (0 = never), default `disks.spindown_minutes`.
setup_spindown() {
  local pool name mins disk dev changed=0 apm=() opts="-i 0" want
  while IFS= read -r pool; do
    name=$(jq -r '.name' <<< "$pool"); mins=$(pool_spindown "$pool")
    [[ "$mins" =~ ^[0-9]+$ ]] || die "spindown_minutes del pool $name no es un número: $mins"
    (( mins > 0 )) || continue
    for disk in $(pool_disks "$name"); do
      dev=$(dev_of "$disk")
      [[ "$(cat "/sys/block/$(basename "$dev")/queue/rotational" 2>/dev/null)" == 1 ]] || continue
      if has_apm "$dev"; then
        set_disk_power "$dev" "$(standby_code "$mins")" && changed=1
        apm+=("$(basename "$disk") ($mins min)")
      else
        opts+=" -a $disk -i $((mins * 60))"
      fi
    done
  done < <(cfg_json '.pools')

  if (( changed )); then
    omv_apply
    run systemctl start smartctl-hdparm.service
  fi
  (( ${#apm[@]} )) && ok "Discos con APM: se paran solos (ajuste de OMV): ${apm[*]}"

  if [[ "$opts" == "-i 0" ]]; then
    if grep -q "Managed by OMVE" /etc/default/hd-idle 2>/dev/null; then
      printf '%s\n' "# Managed by OMVE: no disk needs hd-idle." "START_HD_IDLE=false" > /etc/default/hd-idle
      run systemctl disable --now hd-idle
    fi
    (( ${#apm[@]} )) || ok "Parada de discos: ningún disco duro que parar"
    return 0
  fi
  want=$(printf '%s\n' "# Managed by OMVE: hard disks without APM (pools with spindown)." "START_HD_IDLE=true" "HD_IDLE_OPTS=\"$opts\"")
  if [[ "$(cat /etc/default/hd-idle 2>/dev/null)" != "$want" ]]; then
    printf '%s\n' "$want" > /etc/default/hd-idle
    run systemctl enable hd-idle
    run systemctl restart hd-idle
  fi
  ok "hd-idle: los discos sin APM se paran tras su tiempo sin uso"
}

# @description Weekly image of the system disk with the backup plugin on the `use: backup` dataset.
setup_system_backup() {
  local share uuid cfg want unit=/etc/systemd/system/omve-sysbackup
  share=$(dataset_share_for backup)
  [[ -n "$share" ]] || { warn "Sin dataset 'use: backup': no se programa la copia del disco de sistema"; return 0; }
  uuid=$(share_uuid "$share"); [[ -n "$uuid" ]] || die "No existe la carpeta compartida '$share' para las copias"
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
  ok "Imagen del disco de sistema: semanal en '$share', se guardan $(jq -r '.keep' <<< "$want")"
  info "Para preparar un USB de rescate: web de OMV → Sistema → Backup → Recovery USB."
}

# @description E-mail for alerts from the profile's `mail:` (Gmail by default: only `to` and the
#   app password are needed). Applied through OMV (Sistema → Notificación) only when something
#   differs; then a test e-mail is sent and the queue checked. Without `mail.to` it only warns
#   when OMV's mail is off. The password never reaches the log.
setup_mail() {
  local to user server pw want cur out
  to=$(cfg '.mail.to')
  if [[ -z "$to" ]]; then check_mail; return 0; fi
  load_secrets
  [[ -n "${OMVE_MAIL_PASSWORD:-}" ]] \
    || die "Falta la contraseña del correo: mail.password en el perfil o OMVE_MAIL_PASSWORD en $OMVE_SECRETS_FILE"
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
    ok "Correo de avisos ya configurado (a $to)"
    return 0
  fi
  run_secret omv-rpc -u admin EmailNotification set "$want"
  omv_apply
  ok "Correo de avisos configurado: $to (servidor $(jq -r '.server' <<< "$want"))"
  out=$(omv-rpc -u admin EmailNotification sendTestEmail '{}' 2>&1) || true
  if grep -q '"error":{' <<< "$out"; then
    warn "No se pudo enviar el correo de prueba: $(jq -r '.error.message' <<< "$out" 2>/dev/null)"
    return 0
  fi
  sleep 15
  if [[ "$(postqueue -p 2>/dev/null | tail -n1)" == "Mail queue is empty" ]]; then
    ok "Correo de prueba enviado a $to: compruébalo en tu bandeja (y en spam)"
  else
    warn "El correo de prueba no ha salido: revisa la dirección y la contraseña de aplicación (cola: sudo mailq)"
  fi
}

# @description Warn when OMV's e-mail notifications are off (alerts would be dropped silently).
check_mail() {
  if [[ "$(omv_rpc EmailNotification get | jq -r '.enable')" == "true" ]]; then
    ok "Correo de OMV configurado: llegarán los avisos graves y los de SMART, scrubs y copias"
  else
    warn "El correo de OMV está desactivado: los avisos se perderán. Pon mail: en el perfil o actívalo en Sistema → Notificación."
  fi
}

# @description Block 6 entry point.
setup_health() {
  title "Bloque 6: salud y copias"
  setup_smart
  setup_scrubs
  setup_snapshots
  setup_spindown
  setup_system_backup
  omv_apply
  setup_mail
}
