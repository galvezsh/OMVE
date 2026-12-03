# shellcheck shell=bash
# @file mirror.sh
# @brief Block 8: a second system disk kept as a bootable copy (sbin/omve-mirror + its timer).
# @description
#   Profile system.mirror: {disk, every, warn}. The disk is prepared once (ESP "OMVE-ESP" +
#   ext4 "omve-mirror", own UUIDs) after typing the end of its serial number when it holds
#   data; then omve-mirror.timer copies the changes every `every`. Run at the end of
#   `omve install` and alone with `omve system-mirror [--dry-run]`.

OMVE_MIRROR_CONF=/etc/omve/mirror.conf
OMVE_MIRROR_UNIT=/etc/systemd/system/omve-mirror
OMVE_MIRROR_BIN=/usr/local/sbin/omve-mirror
OMVE_MIRROR_ESP_MIB=512

# @description Partition N of a whole disk (sdb → sdb2, nvme0n1 → nvme0n1p2).
# @arg $1 string Disk device (/dev/...).
# @arg $2 number Partition number.
# @stdout Partition device, empty if missing.
mirror_part() { lsblk -lnpo NAME,PARTN "$1" | awk -v n="$2" '$2 == n {print $1; exit}'; }

# @description One line to recognise a disk: model, size and serial number.
# @arg $1 string Disk device.
mirror_desc() {
  local model size serial
  model=$(lsblk -dno MODEL "$1" | xargs); size=$(lsblk -dno SIZE "$1" | xargs); serial=$(lsblk -dno SERIAL "$1" | xargs)
  printf '%s · %s · SN %s (%s)' "${model:-?}" "$size" "${serial:-?}" "$1"
}

# @description True when the disk was already prepared by OMVE (both labels in place).
# @arg $1 string Disk device.
mirror_prepared() {
  local esp root
  esp=$(mirror_part "$1" 1); root=$(mirror_part "$1" 2)
  [[ -n "$esp" && -n "$root" && "$(blkid -s LABEL -o value "$root")" == "omve-mirror" \
     && "$(blkid -s TYPE -o value "$root")" == "ext4" && "$(blkid -s LABEL -o value "$esp")" == "OMVE-ESP" ]]
}

# @description Whole disks used by ZFS pools (e.g. sdc), one per line.
pool_whole_disks() {
  local p
  while read -r p; do
    p=$(readlink -f "$p")
    lsblk -no PKNAME "$p" 2>/dev/null | head -n 1 | grep . || basename "$p"
  done < <(zpool status -P 2>/dev/null | awk '$1 ~ /^\/dev\// {print $1}')
}

# @description Stop (AC4) when the disk cannot be a mirror; nothing is written before this.
# @arg $1 string Disk device.
mirror_check_disk() {
  local dev="$1" name need size
  name=$(basename "$dev")
  [[ -d /sys/firmware/efi ]] || die "El servidor arranca en modo BIOS (legacy): el espejo necesita arranque UEFI."
  [[ "$(lsblk -dno TYPE "$dev")" == "disk" ]] || die "system.mirror.disk no es un disco entero: $dev"
  if grep -qx "$name" <<< "$(pool_whole_disks)"; then die "El disco espejo $(mirror_desc "$dev") está en un pool ZFS. No se toca."; fi
  if [[ -n "$(lsblk -lno MOUNTPOINTS "$dev" | tr -d '[:space:]')" ]]; then
    die "El disco espejo $(mirror_desc "$dev") tiene una partición montada. Desmóntala o elige otro disco."
  fi
  need=$(( $(df -B1 --output=used / | tail -n 1) + (2048 + OMVE_MIRROR_ESP_MIB) * 1048576 ))
  size=$(lsblk -bdno SIZE "$dev")
  (( size >= need )) || die "El disco espejo es pequeño: $(( size / 1073741824 )) GiB; hacen falta al menos $(( need / 1073741824 + 1 )) GiB."
}

# @description Partition and format the mirror disk (AC5). With data on it, the user types the
#   last 4 characters of its serial number in a terminal first.
# @arg $1 string Disk device.
mirror_prepare() {
  local dev="$1" serial answer p
  serial=$(lsblk -dno SERIAL "$dev" | xargs)
  if [[ -n "$(lsblk -lnpo NAME "$dev" | tail -n +2)" || -n "$(wipefs -n "$dev" 2>/dev/null | tail -n +2)" ]]; then
    warn "El disco espejo tiene datos: $(mirror_desc "$dev"). Se BORRARÁ entero."
    if (( OMVE_DRY_RUN )); then info "[prueba] Se pediría confirmarlo y se prepararía el disco"; return 0; fi
    have_tty || die "Borrar el disco espejo requiere confirmarlo en una terminal (omve system-mirror)."
    [[ ${#serial} -ge 4 ]] || die "El disco no da número de serie: no se puede confirmar con seguridad."
    read -r -p "  Escribe los 4 últimos caracteres de su número de serie para confirmar: " answer < /dev/tty
    [[ "${answer^^}" == "${serial: -4}" || "$answer" == "${serial: -4}" ]] || die "Confirmación incorrecta: no se ha tocado el disco."
  elif (( OMVE_DRY_RUN )); then
    info "[prueba] Se prepararía el disco vacío $(mirror_desc "$dev")"; return 0
  fi
  for p in $(lsblk -lnpo NAME "$dev" | tail -n +2); do run wipefs -a "$p"; done
  run wipefs -a "$dev"
  run sgdisk --zap-all "$dev"
  run sgdisk -n "1:0:+${OMVE_MIRROR_ESP_MIB}M" -t 1:EF00 -c 1:OMVE-ESP -n 2:0:0 -t 2:8300 -c 2:omve-mirror "$dev"
  run partprobe "$dev"
  run udevadm settle
  run mkfs.vfat -F 32 -n OMVE-ESP "$(mirror_part "$dev" 1)"
  run mkfs.ext4 -q -F -L omve-mirror "$(mirror_part "$dev" 2)"
  mirror_prepared "$dev" || die "El disco espejo no ha quedado preparado (revisa $OMVE_LOG_FILE)"
  ok "Disco espejo preparado: $(mirror_desc "$dev")"
}

# @description Write a file only when its content changes.
# @arg $1 string Path.
# @arg $2 string Content (a final newline is added).
# @exitcode 0 Written (changed). 1 Already like that.
write_if_changed() {
  [[ "$(cat "$1" 2>/dev/null)" != "$2" ]] || return 1
  mkdir -p "$(dirname "$1")"
  printf '%s\n' "$2" > "$1"
}

# @description /etc/omve/mirror.conf for omve-mirror and SpyTower (also without a mirror: warn).
mirror_write_conf() {
  local want
  want=$(printf '%s\n' "# Written by omve from the profile (system.mirror). Do not edit: change the profile." \
    "DISK=${OMVE_MIRROR_DISK}" "EVERY=${OMVE_MIRROR_EVERY}" "WARN=$([[ "$OMVE_MIRROR_WARN" == "true" ]] && echo 1 || echo 0)")
  write_if_changed "$OMVE_MIRROR_CONF" "$want" || true
}

# @description The sync script and its timer (every EVERY after the previous one ends).
mirror_install() {
  local svc tmr changed=0
  if ! cmp -s "$OMVE_DIR/sbin/omve-mirror" "$OMVE_MIRROR_BIN"; then
    run install -m 0755 "$OMVE_DIR/sbin/omve-mirror" "$OMVE_MIRROR_BIN"
  fi
  svc=$(printf '%s\n' "[Unit]" "Description=OMVE: sync the system disk mirror" \
    "[Service]" "Type=oneshot" "ExecStart=$OMVE_MIRROR_BIN sync" "Nice=10" "IOSchedulingClass=idle")
  tmr=$(printf '%s\n' "[Unit]" "Description=OMVE: sync the system disk mirror every $OMVE_MIRROR_EVERY" \
    "[Timer]" "OnBootSec=15min" "OnUnitInactiveSec=$OMVE_MIRROR_EVERY" "[Install]" "WantedBy=timers.target")
  write_if_changed "$OMVE_MIRROR_UNIT.service" "$svc" && changed=1
  write_if_changed "$OMVE_MIRROR_UNIT.timer" "$tmr" && changed=1
  if (( changed )); then run systemctl daemon-reload; fi
  systemctl is-enabled -q omve-mirror.timer 2>/dev/null || run systemctl enable omve-mirror.timer
  if (( changed )) || ! systemctl is-active -q omve-mirror.timer; then run systemctl restart omve-mirror.timer; fi
  ok "Sincronización del espejo cada $OMVE_MIRROR_EVERY (omve-mirror.timer)"
}

# @description No mirror in the profile: timer off (the script and conf stay for SpyTower).
mirror_off() {
  if [[ -f "$OMVE_MIRROR_UNIT.timer" ]]; then
    run systemctl disable --now omve-mirror.timer
    rm -f "$OMVE_MIRROR_UNIT.timer" "$OMVE_MIRROR_UNIT.service"
    run systemctl daemon-reload
    ok "Sincronización del espejo desactivada"
  fi
}

# @description Block 8: check, prepare and keep in sync the system disk mirror.
setup_system_mirror() {
  title "Bloque 8: espejo del disco de sistema"
  local link dev
  (( OMVE_DRY_RUN )) || mirror_write_conf
  if [[ -z "$OMVE_MIRROR_DISK" ]]; then
    (( OMVE_DRY_RUN )) || mirror_off
    if [[ "$OMVE_MIRROR_WARN" == "true" ]]; then
      warn "Sin espejo: si el disco de sistema falla, el servidor no arranca hasta reinstalar. Añádelo en system.mirror.disk."
    else
      ok "Sin espejo del disco de sistema (elegido en el perfil)"
    fi
    return 0
  fi
  link="/dev/disk/by-id/$OMVE_MIRROR_DISK"
  if [[ ! -e "$link" ]]; then
    warn "El disco espejo no está conectado ($OMVE_MIRROR_DISK). Conéctalo y ejecuta: omve system-mirror"
    if (( ! OMVE_DRY_RUN )) && [[ -x "$OMVE_MIRROR_BIN" ]]; then mirror_install; fi
    return 0
  fi
  dev=$(readlink -f "$link")
  if [[ "$(basename "$dev")" == "$(system_disk)" ]]; then
    die "El servidor ha arrancado desde el disco espejo ($(mirror_desc "$dev")): el principal falló. Pon un disco nuevo en system.mirror.disk y vuelve a ejecutar omve system-mirror."
  fi
  (( OMVE_DRY_RUN )) || ensure_packages rsync gdisk dosfstools
  if mirror_prepared "$dev"; then
    ok "Disco espejo: $(mirror_desc "$dev")"
  else
    mirror_check_disk "$dev"
    mirror_prepare "$dev"
  fi
  if (( OMVE_DRY_RUN )); then info "[prueba] Se instalaría omve-mirror cada $OMVE_MIRROR_EVERY y se lanzaría una copia"; return 0; fi
  mirror_install
  run systemctl start --no-block omve-mirror.service
  ok "Copia al espejo en marcha (la primera tarda unos minutos). Resultado: SpyTower o 'omve-mirror status'."
}
