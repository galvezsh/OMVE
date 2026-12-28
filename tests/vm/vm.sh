#!/bin/bash
# Helpers for the test VM omve-test (specs/rebuild/testing.md §3). Runs on the laptop.
# Usage: tests/vm/vm.sh revert <snap> | start | off | snap <name> | names | push [<layout>|<dir>] | omve <args> | ssh [cmd]
# Private disk models/serials come from tests/vm/private.env (git-ignored, optional).
set -euo pipefail

HERE=$(dirname "$(readlink -f "$0")")
REPO=$(dirname "$(dirname "$HERE")")
VM_NAME=${VM_NAME:-omve-test}
VM_IP=${VM_IP:-192.168.122.234}
VM_USER=${VM_USER:-root}
VM_DISKS=""
# shellcheck source=/dev/null
[[ -f "$HERE/private.env" ]] && . "$HERE/private.env"
TMPD=$(mktemp -d); trap 'rm -rf "$TMPD"' EXIT
SSHO=(-o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null
      -o LogLevel=ERROR -o ConnectTimeout=5)

# Print a message and exit with an error.
die() { echo "vm.sh: $*" >&2; exit 1; }

# Run virsh against the system libvirt with untranslated output.
v() { LC_ALL=C virsh -q -c qemu:///system "$@"; }

# Print the VM state in English ("running", "shut off", ...).
state() { v domstate "$VM_NAME"; }

VM_ADMIN=${VM_ADMIN:-sysadmin}
ROOT_OK=""

# The fixture admin's password (sudo after the access block turned root login off).
# OMVE_VM_SECRETS: another profile's secrets.env (e.g. a private copy of the owner's profile).
admin_pass() { sed -n 's/^ADMIN_PASSWORD=//p' "${OMVE_VM_SECRETS:-$REPO/tests/fixtures/profiles/l1/secrets.env}"; }

# True when root may still log in with the laptop key (before the access block).
#   Remembered only once one of the two logins worked (the VM may still be booting). The probes
#   read nothing from stdin (it may carry a tar for vpipe).
root_ok() {
    if [[ -z "$ROOT_OK" ]]; then
        if ssh "${SSHO[@]}" "$VM_USER@$VM_IP" true </dev/null 2>/dev/null; then ROOT_OK=1
        elif ssh "${SSHO[@]}" "$VM_ADMIN@$VM_IP" true </dev/null 2>/dev/null; then ROOT_OK=0
        else return 0; fi
    fi
    ((ROOT_OK))
}

# Run a command as root on the VM (no tty): root over SSH, else the admin + sudo.
vssh() {
    if root_ok; then ssh "${SSHO[@]}" "$VM_USER@$VM_IP" "$@"; return; fi
    ssh "${SSHO[@]}" "$VM_ADMIN@$VM_IP" "sudo -S -p '' bash -c $(printf '%q' "$*")" <<< "$(admin_pass)"
}

# Run one command as root on the VM with the caller's stdin as its input (binary safe).
vpipe() {
    if root_ok; then ssh "${SSHO[@]}" "$VM_USER@$VM_IP" "$1"; return; fi
    { admin_pass; cat; } | ssh "${SSHO[@]}" "$VM_ADMIN@$VM_IP" "sudo -S -p '' bash -c $(printf '%q' "$1")"
}

# Run a script read from stdin as root on the VM (bash -s).
vscript() {
    if root_ok; then ssh "${SSHO[@]}" "$VM_USER@$VM_IP" bash -s; return; fi
    { admin_pass; cat; } | ssh "${SSHO[@]}" "$VM_ADMIN@$VM_IP" "sudo -S -p '' bash -s"
}

# Wait until the VM state is the given one, up to N seconds.
wait_state() {
    local want=$1 n=$2
    for ((i = 0; i < n; i++)); do [[ $(state) == "$want" ]] && return 0; sleep 1; done
    die "VM not '$want' after ${n}s (now: $(state))"
}

# Wait until SSH answers, up to N seconds.
wait_ssh() {
    local n=$1
    for ((i = 0; i < n; i += 5)); do vssh true 2>/dev/null && return 0; sleep 5; done
    die "no SSH on $VM_IP after ${n}s"
}

# Give the disks the private models/serials, and the `ssd` line rotation_rate 1 (VM off;
#   snapshots keep the old names).
apply_disk_names() {
    [[ -n "$VM_DISKS" ]] || { echo "no private.env disks: generic disk names kept"; return 0; }
    local x; x=$(mktemp)
    v dumpxml --inactive "$VM_NAME" > "$x"
    VM_DISKS="$VM_DISKS" python3 -I - "$x" <<'PY'
import os, sys, xml.etree.ElementTree as ET
Q = "http://libvirt.org/schemas/domain/qemu/1.0"
ET.register_namespace("qemu", Q)
disks = {}
for line in os.environ["VM_DISKS"].strip().splitlines():
    f = line.split("|")
    disks[f[0]] = (f[1], f[2], f[3], len(f) > 4 and f[4] == "ssd")
tree = ET.parse(sys.argv[1]); dom = tree.getroot()
for d in dom.find("devices").findall("disk"):
    src = d.find("source")
    name = src.get("file", "").rsplit("/", 1)[-1] if src is not None else ""
    if name not in disks:
        continue
    alias, _model, serial, _ssd = disks[name]
    s = d.find("serial")
    (s if s is not None else ET.SubElement(d, "serial")).text = serial
    a = d.find("alias")
    (a if a is not None else ET.SubElement(d, "alias")).set("name", alias)
ov = dom.find(f"{{{Q}}}override")
if ov is not None:
    dom.remove(ov)
ov = ET.SubElement(dom, f"{{{Q}}}override")
for alias, model, _serial, ssd in disks.values():
    fe = ET.SubElement(ET.SubElement(ov, f"{{{Q}}}device", alias=alias), f"{{{Q}}}frontend")
    ET.SubElement(fe, f"{{{Q}}}property", name="model", type="string", value=model)
    if ssd:  # report "not rotational", like a real SSD
        ET.SubElement(fe, f"{{{Q}}}property", name="rotation_rate", type="unsigned", value="1")
tree.write(sys.argv[1])
PY
    v define "$x" >/dev/null
    rm -f "$x"
    echo "private disk names applied"
}

# Power the VM off from inside (it ignores ACPI) and wait until it is shut off.
cmd_off() {
    [[ $(state) == "shut off" ]] && return 0
    vssh 'systemctl poweroff' 2>/dev/null || true
    wait_state "shut off" 180
    echo "VM off"
}

# Revert to a snapshot (forced off first) and re-apply the private disk names.
cmd_revert() {
    local snap=${1:?snapshot name}
    [[ $(state) == "shut off" ]] || v destroy "$VM_NAME" >/dev/null
    v snapshot-revert "$VM_NAME" "$snap"
    apply_disk_names
    echo "reverted to $snap"
}

# Start the VM and wait for SSH.
cmd_start() {
    [[ $(state) == "running" ]] || v start "$VM_NAME" >/dev/null
    wait_ssh 300
    # After a revert udev may miss a by-id link of a renamed disk: ask it again.
    vssh 'udevadm trigger --subsystem-match=block --action=change && udevadm settle' || true
    echo "VM up ($VM_IP)"
}

# Take an internal snapshot with the VM off, replacing one with the same name.
cmd_snap() {
    local name=${1:?snapshot name}
    cmd_off
    if v snapshot-info "$VM_NAME" "$name" >/dev/null 2>&1; then
        v snapshot-delete "$VM_NAME" "$name" >/dev/null
    fi
    v snapshot-create-as "$VM_NAME" "$name" >/dev/null
    echo "snapshot $name taken"
}

# Copy the repo to /root/omve and, if given, the fixture profile tests/fixtures/profiles/<layout>
# to /root/profile with the placeholders ata-DISK_A1, A2, B1, B2, C1, C2 / nvme-DISK_N1..N4
# replaced by the VM's by-id names: A1..C2 = the 1st..6th non-ssd VM_DISKS line (by serial, never
# by sdX), N1..N4 = the NVMe disks in serial order.
cmd_push() {
    local layout=${1:-}
    local sers
    sers=$(printf '%s\n' "$VM_DISKS" | awk -F'|' 'NF >= 4 && $5 != "ssd" {print $4}')
    [[ -n "$layout" && -z "$sers" ]] && die "push <layout> needs tests/vm/private.env (VM_DISKS)"
    # Tracked + new files, minus everything .gitignore keeps private (CONTEXT*, tmp/, private.env).
    # Files deleted but not committed yet are still listed by git: skipped.
    (cd "$REPO" && git ls-files -co --exclude-standard -z \
        | while IFS= read -r -d '' f; do [[ ! -e "$f" ]] || printf '%s\0' "$f"; done \
        | tar -c --null -T - -f "$TMPD/repo.tar")
    if [[ -n "$layout" ]]; then
        local p="$REPO/tests/fixtures/profiles/$layout"
        [[ "$layout" == */* ]] && p=$layout  # a profile folder outside the repo (kept private)
        [[ -d "$p" ]] || die "no profile folder $p"
        mkdir -p "$TMPD/profile" && cp -a "$p/." "$TMPD/profile/"
        # The laptop's key too, so the admin can log in after root is turned off (VM only).
        cp ~/.ssh/id_ed25519.pub "$TMPD/profile/keys/laptop.pub"
        tar -C "$TMPD/profile" -c . > "$TMPD/profile.tar"
    fi
    vpipe 'rm -rf /root/omve && mkdir -p /root/omve && tar -C /root/omve -x && chown -R root:root /root/omve' \
        < "$TMPD/repo.tar"
    if [[ -n "$layout" ]]; then
        vpipe 'rm -rf /root/profile && mkdir -p /root/profile && tar -C /root/profile -x' < "$TMPD/profile.tar"
        { printf 'SERS=(%s)\n' "$(printf '%q ' $sers)"; cat <<'SH'; } | vscript
set -euo pipefail
ser() { udevadm info -q property "$1" | sed -n 's/^ID_SERIAL=//p'; }
args=()
i=0
for ph in A1 A2 B1 B2 C1 C2; do
    s=${SERS[i++]:-}
    [[ -n "$s" ]] || break
    shopt -s nullglob; l=(/dev/disk/by-id/ata-*_"$s"); shopt -u nullglob
    ((${#l[@]} == 1)) || { echo "vm.sh push: no single by-id link for serial $s" >&2; exit 1; }
    args+=(-e "s/ata-DISK_$ph\b/${l[0]##*/}/g")
done
# NVMe by serial order: the kernel's nvmeXn1 numbers change between boots.
mapfile -t nv < <(for d in /dev/nvme?n1; do ser "$d"; done | sort)
for n in 1 2 3 4; do args+=(-e "s/nvme-DISK_N$n\b/nvme-${nv[n - 1]}/g"); done
find /root/profile -name '*.yaml' -exec sed -i "${args[@]}" {} +
chown -R root:root /root/profile
find /root/profile -type d -exec chmod 700 {} +
find /root/profile -type f -exec chmod 600 {} +
SH
    fi
    echo "pushed repo${layout:+ and profile $layout}"
}

case ${1:-} in
    revert) cmd_revert "${2:-}" ;;
    start) cmd_start ;;
    off) cmd_off ;;
    snap) cmd_snap "${2:-}" ;;
    push) cmd_push "${2:-}" ;;
    omve) shift; vssh /root/omve/omve "$@" ;;
    ssh) shift; if (($#)); then vssh "$@"; elif root_ok; then ssh -t "${SSHO[@]}" "$VM_USER@$VM_IP"
         else ssh -t "${SSHO[@]}" "$VM_ADMIN@$VM_IP"; fi ;;
    names) [[ $(state) == "shut off" ]] || die "VM must be off"; apply_disk_names ;;
    *) sed -n '2,4p' "$0" >&2; exit 2 ;;
esac
