# shellcheck shell=bash
# @file common.sh
# @brief Common helpers: output, logging, state file, prompts, apt.

OMVE_STATE_FILE="/var/lib/omve/state"
OMVE_LOG_DIR="/var/log/omve"
OMVE_LOG_FILE="$OMVE_LOG_DIR/omve.log"
OMVE_ASSUME_YES=0
# shellcheck disable=SC2034  # read by omve (cmd_backup --now)
OMVE_NOW=0
OMVE_FAILURES=0

if [[ -t 1 ]]; then
  C_OK=$'\e[32m'; C_WARN=$'\e[33m'; C_FAIL=$'\e[31m'; C_HEAD=$'\e[1;36m'; C_OFF=$'\e[0m'
else
  C_OK=""; C_WARN=""; C_FAIL=""; C_HEAD=""; C_OFF=""
fi

# @description Create the log folder and file readable by root only (the log can hold RPC answers).
log_init() {
  mkdir -p "$OMVE_LOG_DIR" 2>/dev/null || return 0
  chmod 0700 "$OMVE_LOG_DIR"
  touch "$OMVE_LOG_FILE" && chmod 0600 "$OMVE_LOG_FILE"
}

# @description Stop if another OMVE run is in progress (two runs would fight over apt and OMV).
#   The lock is released by the kernel when this process ends, whatever the reason.
single_instance() {
  exec 9> /run/omve.lock
  flock -n 9 || die "Another OMVE run is in progress. Wait for it to finish."
}

# @description Write a timestamped line to the log file only.
# @arg $@ string Text to log.
log() {
  [[ -w "$OMVE_LOG_DIR" ]] || return 0
  printf '%s %s\n' "$(date '+%F %T')" "$*" >> "$OMVE_LOG_FILE"
}

# @description Print a section title.
title() { printf '\n%s== %s ==%s\n' "$C_HEAD" "$*" "$C_OFF"; log "== $* =="; }

# @description Print a successful (or already done) step.
# @arg $@ string Message.
ok() { printf '  %s[OK]%s    %s\n' "$C_OK" "$C_OFF" "$*"; log "OK $*"; }

# @description Print a warning that does not stop the script.
warn() { printf '  %s[WARN] %s %s\n' "$C_WARN" "$C_OFF" "$*"; log "WARN $*"; }

# @description Print a failed check and count it.
fail() { printf '  %s[FAIL]%s  %s\n' "$C_FAIL" "$C_OFF" "$*"; log "FAIL $*"; OMVE_FAILURES=$((OMVE_FAILURES + 1)); }

# @description Print an informative line.
# @arg $@ string Message.
info() { printf '          %s\n' "$*"; log "INFO $*"; }

# @description Stop the script with an error message.
die() { printf '\n%sERROR:%s %s\n' "$C_FAIL" "$C_OFF" "$*" >&2; log "DIE $*"; exit 1; }

# @description Run a command, sending its output to the log; on error show the log tail and stop.
run() {
  log "RUN $*"
  if ! "$@" >> "$OMVE_LOG_FILE" 2>&1; then
    printf '%sFailed:%s %s\n' "$C_FAIL" "$C_OFF" "$*" >&2
    tail -n 15 "$OMVE_LOG_FILE" >&2
    die "See the full log in $OMVE_LOG_FILE"
  fi
}

# @description True when there is a terminal to ask the user. Prompts read /dev/tty, never
#   stdin: inside `while read ... done < <(list)` loops stdin is the list, not the keyboard.
# @exitcode 0 A terminal is available.
have_tty() { { : < /dev/tty; } 2>/dev/null; }

# @description Ask a yes/no question (default no). --yes answers yes.
# @arg $@ string Question.
# @exitcode 0 Yes (or --yes).
# @exitcode 1 No.
ask() {
  local answer
  (( OMVE_ASSUME_YES )) && return 0
  have_tty || return 1
  read -r -p "  $* [y/N] " answer < /dev/tty
  [[ "$answer" =~ ^[yY] ]]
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

# @description Read a value from the state file.
# @arg $1 string Key.
# @stdout The value (empty if unset).
state_get() {
  [[ -f "$OMVE_STATE_FILE" ]] || return 0
  sed -n "s/^$1=//p" "$OMVE_STATE_FILE" | tail -n 1
}

# @description Set a value in the state file.
state_set() {
  mkdir -p "$(dirname "$OMVE_STATE_FILE")"
  touch "$OMVE_STATE_FILE"
  sed -i "/^$1=/d" "$OMVE_STATE_FILE"
  printf '%s=%s\n' "$1" "$2" >> "$OMVE_STATE_FILE"
  log "STATE $1=$2"
}

# @description Current boot identifier (changes on every reboot).
boot_id() { cat /proc/sys/kernel/random/boot_id; }

# @description True if a Debian package is installed.
#   (Never pipe into grep -q: with pipefail the writer's SIGPIPE makes the test fail.)
# @arg $1 string Package name.
# @exitcode 0 Installed.
pkg_installed() { [[ "$(dpkg-query -W -f='${Status}' "$1" 2>/dev/null || true)" == "install ok installed" ]]; }

# @description True if a package has an install candidate in the configured repositories.
pkg_available() { grep -q 'Candidate: [^(]' <<< "$(apt-cache policy "$1" 2>/dev/null || true)"; }

# @description Wait until no other salt run is active (OMV starts one at boot), up to ~5 minutes.
wait_for_salt() {
  local i
  for i in $(seq 1 60); do
    pgrep -f 'salt-call' >/dev/null || return 0
    (( i == 1 )) && info "Waiting for OMV to finish another configuration task (salt)..."
    sleep 5
  done
  die "OMV is still busy with another salt task; try again in a few minutes"
}

# @description Apply an OMV configuration module the OMV way.
# @arg $@ string OMV salt module names.
omv_deploy() {
  wait_for_salt
  run omv-salt deploy run "$@"
}

# @description Like run, but logs neither the arguments nor the output: both can carry secrets
#   (omv-rpc setUser echoes the user back, password included).
# @arg $@ string Command and its arguments (never logged).
# @exitcode 0 On success; stops the script otherwise.
run_secret() {
  local err
  log "RUN (secret) $1 $2 $3 $4 $5"
  if ! err=$("$@" 2>&1 >/dev/null); then
    printf '%sFailed:%s %s %s %s %s (arguments and output hidden)\n' "$C_FAIL" "$C_OFF" "$1" "$2" "$3" "$4" >&2
    log "FAIL (secret) $1 $2 $3 $4 $5: ${#err} bytes of error hidden"
    die "The error is not shown because it could contain passwords."
  fi
}

# @description Apply every pending OMV change, like the "Apply" button of the web UI.
#   Applying a module can install packages whose dpkg trigger restarts the OMV engine in the
#   middle of the call ("Invalid RPC response"), and a monit reload right before leaves no
#   /run/monit.sock for a moment (seen after installing omv-extras); both are retried up to 3 times.
# @exitcode 0 On success; stops the script after 3 failed attempts.
omv_apply() {
  local i out
  for i in 1 2 3; do
    wait_for_salt
    log "RUN omv-rpc -u admin Config applyChanges (attempt $i)"
    if out=$(omv-rpc -u admin Config applyChanges '{"modules": [], "force": false}' 2>&1) \
       && ! grep -q '"error":{' <<< "$out"; then
      log "$out"
      return 0
    fi
    log "$out"
    grep -q -E "Invalid RPC response|monit\.sock" <<< "$out" || break
    info "OMV was restarting a service while applying changes; retrying ($i/3)..."
    sleep 10
  done
  printf '%s\n' "$out" | tail -n 5 >&2
  die "OMV could not apply the pending changes. See $OMVE_LOG_FILE"
}

# @description Install packages non-interactively, keeping existing config files.
# @arg $@ string Package names.
apt_install() {
  run env DEBIAN_FRONTEND=noninteractive apt-get install -y \
    -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold "$@"
}

# @description Install each package that is missing; report the ones already there.
ensure_packages() {
  local p missing=()
  for p in "$@"; do
    if pkg_installed "$p"; then ok "$p already installed"; else missing+=("$p"); fi
  done
  if (( ${#missing[@]} )); then
    info "Instalando: ${missing[*]}"
    apt_install "${missing[@]}"
    for p in "${missing[@]}"; do ok "$p installed"; done
  fi
}
