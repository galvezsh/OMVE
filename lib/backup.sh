# shellcheck shell=bash
# @file backup.sh
# @brief Block 9 (specs/backup, specs/nightly-health): backups of the fast pools and the nightly job.
# @description
#   The backup repository (BorgBackup, encrypted) is <use: backup folder>/borg: a dataset of a
#   hard-disk pool, or on array the folder on the FIRST data disk (its own path, not MergerFS).
#   It is created once and registered in OMV's BorgBackup plugin (shared folder omve-backups) so
#   the owner can list, mount and extract archives in OMV. Every night sbin/omve-nightly
#   (installed in /usr/local/sbin, timer omve-nightly.timer at nightly.time) dumps databases,
#   copies a ZFS snapshot of the fast pools, then syncs and scrubs the array parity.
#   Config for it: /etc/omve/nightly.json; passphrase: /etc/omve/backup.pass (root 0600).

OMVE_NIGHTLY_BIN=/usr/local/sbin/omve-nightly
OMVE_NIGHTLY_CONF=/etc/omve/nightly.json
OMVE_NIGHTLY_UNIT=/etc/systemd/system/omve-nightly
OMVE_BACKUP_PASS=/etc/omve/backup.pass
OMVE_BACKUP_SHARE=omve-backups

# @description Where the `use: backup` folder is.
# @stdout "dir<TAB>mount entry uuid<TAB>folder inside that file system ("/" or "backups/")".
backup_location() {
  local ds f disk mnt dir
  ds=$(jq -r '[.datasets[] | select(.use == "backup") | .path][0] // empty' <<< "$OMVE_CFG")
  if [[ -n "$ds" ]]; then
    printf '%s\t%s\t/\n' "$(zfs get -H -o value mountpoint "$ds")" "$(mntent_uuid "$ds")"
    return 0
  fi
  array_on || return 0
  f=$(jq -r '[.array.folders[] | select(.use == "backup") | .path][0] // empty' <<< "$OMVE_CFG")
  [[ -n "$f" ]] || return 0
  disk=$(jq -r '.array.data[0]' <<< "$OMVE_CFG")
  mnt=$(array_mntent "$disk")
  dir=$(omv-confdbadm read conf.system.filesystem.mountpoint | jq -r --arg u "$mnt" '.[] | select(.uuid == $u) | .dir')
  printf '%s\t%s\t%s/\n' "$dir/$f" "$mnt" "$f"
}

# @description The repository passphrase: profile, else OMVE_BACKUP_PASSPHRASE in
#   /root/omve.secrets, else the one already in use (/etc/omve/backup.pass), else a new one,
#   saved in /root/omve.secrets and shown once.
# @stdout The passphrase.
backup_passphrase() {
  local p="${OMVE_BACKUP_PASSPHRASE:-}"
  [[ -n "$p" ]] || p=$(cat "$OMVE_BACKUP_PASS" 2>/dev/null || true)
  if [[ -z "$p" ]]; then
    p=$(head -c 24 /dev/urandom | base64 | tr -d '/+=' | cut -c1-28)
    (umask 077; printf 'OMVE_BACKUP_PASSPHRASE=%q\n' "$p" >> "$OMVE_SECRETS_FILE")
    chmod 600 "$OMVE_SECRETS_FILE"
    warn "New backup passphrase: keep it in your password manager (without it the backups cannot be read)." >&2
    warn "It is in $OMVE_SECRETS_FILE (OMVE_BACKUP_PASSPHRASE); to see it: sudo grep BACKUP $OMVE_SECRETS_FILE"  >&2
  fi
  printf '%s\n' "$p"
}

# @description Create the repository once (repokey-blake2) or check that the passphrase opens
#   it; only then the passphrase is saved for omve-nightly (/etc/omve/backup.pass, 0600).
# @arg $1 string Repository folder.
# @arg $2 string Passphrase.
backup_repo() {
  local repo=$1 out
  export BORG_PASSPHRASE=$2 BORG_BASE_DIR=/root BORG_EXIT_CODES=modern
  if [[ -f "$repo/config" ]]; then
    out=$(borg info "$repo" 2>&1) || die "The passphrase does not open the backups in $repo: $(tail -n 2 <<< "$out" | tr '\n' ' ')"
    ok "Backups: repository present in $repo"
  else
    [[ -z "$(ls -A "$repo" 2>/dev/null)" ]] || die "$repo has files but is not a backup repository: check it"
    install -d -m 0700 "$repo"
    out=$(borg init --encryption=repokey-blake2 "$repo" 2>&1) || die "Could not create the repository: $out"
    ok "Backups: encrypted repository created in $repo"
  fi
  unset BORG_PASSPHRASE
  if [[ "$(cat "$OMVE_BACKUP_PASS" 2>/dev/null)" != "$2" ]]; then
    install -d -m 0755 "$(dirname "$OMVE_BACKUP_PASS")"
    (umask 077; printf '%s\n' "$2" > "$OMVE_BACKUP_PASS")
  fi
}

# @description The repository in OMV's BorgBackup plugin (existing repo, no plugin schedule).
# @arg $1 string Mount entry uuid of the backup folder.
# @arg $2 string Folder of the repository inside that file system (e.g. "borg/").
backup_register() {
  local share
  share_setup "$OMVE_BACKUP_SHARE" "$1" "$2" "" "backups"
  share=$(share_uuid "$OMVE_BACKUP_SHARE")
  if [[ -n "$(omv-confdbadm read conf.service.borgbackup.repo 2>/dev/null | jq -r --arg s "$share" '.[] | select(.sharedfolderref == $s) | .uuid')" ]]; then
    ok "Backups visible in OMV (Services → Borg Backup)"
    return 0
  fi
  run_secret omv-rpc -u admin BorgBackup setRepo "$(jq -nc --arg u "$OMVE_NEW_UUID" --arg s "$share" --rawfile p "$OMVE_BACKUP_PASS" \
    '{uuid: $u, name: "omve", type: "local", uri: "", sharedfolderref: $s, passphrase: ($p | rtrimstr("\n")),
      encryption: true, skipinit: true, storquota: ""}')"
  omv_apply
  ok "Backups added to OMV (Services → Borg Backup → repository omve)"
}

# @description /etc/omve/nightly.json for omve-nightly, from the profile.
# @arg $1 string Repository folder ("" without backups).
backup_write_conf() {
  local repo=$1 pools fastmnt skip parity='{"enabled": false}' name ign="" want
  pools=$(jq -c '[.pools[] | select(.role == "fast") | .name]' <<< "$OMVE_CFG")
  fastmnt=$(jq -r '[.pools[] | select(.role == "fast") | .mountpoint][0] // ""' <<< "$OMVE_CFG")
  skip=$(jq -c '[.datasets[] | select(.use == "docker-data" or .use == "vms" or .backup == false) | .path]' <<< "$OMVE_CFG")
  if array_on; then
    name=$(cfg '.array.name')
    [[ -n "$repo" ]] && ign="$(jq -r '[.array.folders[] | select(.use == "backup") | .path][0] // empty' <<< "$OMVE_CFG")"
    [[ -n "$ign" ]] && ign="$ign/borg/"
    parity=$(jq -c --arg n "$name" --arg i "$ign" '{enabled: true, name: $n, conf: "/etc/snapraid/\($n).conf",
      delete_threshold: .array.delete_threshold, scrub: .array.scrub, ignore: $i}' <<< "$OMVE_CFG")
  fi
  want=$(jq -n --arg repo "$repo" --argjson pools "$pools" --argjson skip "$skip" --arg m "$fastmnt" \
    --argjson parity "$parity" --argjson b "$(cfg '.backup')" '{
      backup: {enabled: ($repo != ""), repo: $repo, pools: $pools, skip: $skip,
        exclude: ($b.exclude + [$pools[] + "/.omve-cache"]), keep: $b.keep, check_day: $b.check_day,
        dumps: ($m + "/.omve-dumps"), cache: ($m + "/.omve-cache/borg")},
      parity: $parity}')
  write_if_changed "$OMVE_NIGHTLY_CONF" "$want" && log "nightly.json updated"
  return 0
}

# @description The nightly script and its timer at nightly.time.
nightly_install() {
  local svc tmr changed=0 time
  time=$(cfg '.nightly.time' 01:30)
  if ! cmp -s "$OMVE_DIR/sbin/omve-nightly" "$OMVE_NIGHTLY_BIN"; then
    run install -m 0755 "$OMVE_DIR/sbin/omve-nightly" "$OMVE_NIGHTLY_BIN"
  fi
  svc=$(printf '%s\n' "[Unit]" "Description=OMVE: nightly backups and parity" "After=zfs-mount.service docker.service" \
    "[Service]" "Type=oneshot" "ExecStart=$OMVE_NIGHTLY_BIN run" "Nice=10" "IOSchedulingClass=idle")
  tmr=$(printf '%s\n' "[Unit]" "Description=OMVE: nightly backups and parity at $time" \
    "[Timer]" "OnCalendar=*-*-* $time:00" "Persistent=true" "[Install]" "WantedBy=timers.target")
  write_if_changed "$OMVE_NIGHTLY_UNIT.service" "$svc" && changed=1
  write_if_changed "$OMVE_NIGHTLY_UNIT.timer" "$tmr" && changed=1
  if (( changed )); then run systemctl daemon-reload; fi
  systemctl is-enabled -q omve-nightly.timer 2>/dev/null || run systemctl enable omve-nightly.timer
  if (( changed )) || ! systemctl is-active -q omve-nightly.timer; then run systemctl restart omve-nightly.timer; fi
  ok "Nightly job at $time (omve-nightly.timer)"
}

# @description Neither backups nor array: no nightly job (the last result stays for SpyTower).
nightly_off() {
  if [[ -f "$OMVE_NIGHTLY_UNIT.timer" ]]; then
    run systemctl disable --now omve-nightly.timer
    rm -f "$OMVE_NIGHTLY_UNIT.timer" "$OMVE_NIGHTLY_UNIT.service" "$OMVE_NIGHTLY_CONF"
    run systemctl daemon-reload
    ok "Nightly job turned off"
  fi
}

# @description Block 9 entry point: repository, OMV registration, nightly config and timer.
setup_backup() {
  title "Block 9: backups and nightly job"
  local loc dir mnt rel repo="" pass
  if [[ "$(cfg '.backup.enabled')" != "true" ]] && ! array_on; then
    nightly_off
    ok "No backups and no array in the profile: no nightly job"
    return 0
  fi
  if (( OMVE_DRY_RUN )); then info "[dry-run] backups and nightly job at $(cfg '.nightly.time')"; return 0; fi
  if [[ "$(cfg '.backup.enabled')" == "true" ]]; then
    ensure_packages borgbackup openmediavault-borgbackup
    loc=$(backup_location)
    IFS=$'\t' read -r dir mnt rel <<< "$loc"
    [[ -n "$dir" && -n "$mnt" ]] || die "The 'use: backup' folder is not there (omve storage not run yet?)"
    [[ -d "$dir" && "$(findmnt -no TARGET -T "$dir")" != "/" ]] || die "The backup folder $dir is not mounted"
    repo="$dir/borg"
    load_secrets
    pass=$(backup_passphrase)
    backup_repo "$repo" "$pass"
    backup_register "$mnt" "${rel#/}borg/"
    info "Restoring files: OMV → Services → Borg Backup (mount or extract), or README (Backups)."
  else
    warn "Backups turned off (backup.enabled): the nightly job only syncs the parity"
  fi
  backup_write_conf "$repo"
  nightly_install
}
