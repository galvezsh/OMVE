#!/bin/bash
# Full run of one layout from omv8-clean (testing.md §6). Usage: tests/vm/fullrun.sh l1|l2|l3|<profile dir>
# Log: tmp/full-<name>.log (git-ignored).
set -u
L=$1; V=$(dirname "$(readlink -f "$0")")/vm.sh; R=$(dirname "$(dirname "$(dirname "$V")")"); mkdir -p "$R/tmp"; LOG=$R/tmp/full-$(basename "$L").log
say() { echo "[$(date +%H:%M:%S)] $*" | tee -a "$LOG"; }
: > "$LOG"
$V off >/dev/null 2>&1; $V revert omv8-clean >/dev/null && $V start >/dev/null && $V push "$L" >/dev/null || { say "setup failed"; exit 1; }
$V ssh "systemd-run --unit=omve-race sh -c 'sleep 15; apt-get update; apt-get install -y --reinstall cowsay; sleep 20'" >/dev/null 2>&1
say "race injected"
for i in 1 2 3 4 5; do
  $V omve apply --profile /root/profile --yes --reboot --confirm-ssh-keys > $R/tmp/omve-$(basename "$L")-$i.out 2>&1; rc=$?
  grep -E "\[FAIL\]|change\(s\)" $R/tmp/omve-$(basename "$L")-$i.out | tail -3 >> "$LOG"
  say "stage $i rc=$rc"
  [ $rc -eq 0 ] && break
  if [ $rc -eq 3 ] || [ $rc -eq 255 ]; then sleep 45; $V start >/dev/null 2>&1; continue; fi
  tail -20 $R/tmp/omve-$(basename "$L")-$i.out >> "$LOG"; say "FAILED"; exit 1
done
$V omve apply --yes > $R/tmp/omve-$(basename "$L")-re.out 2>&1; say "re-run rc=$? $(grep 'change(s)' $R/tmp/omve-$(basename "$L")-re.out | tail -1)"
grep -E "\[DONE\]" $R/tmp/omve-$(basename "$L")-re.out >> "$LOG"
$V ssh 'systemctl reboot' >/dev/null 2>&1; sleep 45; $V start >/dev/null 2>&1; sleep 90
$V omve apply --yes > $R/tmp/omve-$(basename "$L")-boot.out 2>&1; say "after reboot rc=$? $(grep 'change(s)' $R/tmp/omve-$(basename "$L")-boot.out | tail -1)"
grep -E "\[DONE\]" $R/tmp/omve-$(basename "$L")-boot.out >> "$LOG"
say "failed units: $($V ssh 'systemctl --failed --no-legend --plain | cut -d" " -f1 | tr "\n" " "' 2>&1)"
say "containers: $($V ssh 'docker ps -a --format "{{.Names}}:{{.Status}}" 2>/dev/null | tr "\n" " "' 2>&1)"
say "done"
