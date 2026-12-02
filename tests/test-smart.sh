#!/bin/bash
# Check omve-smart's record() against sample smartctl outputs (tests/smart/*.json). Run anywhere
# with bash + jq: tests/test-smart.sh
set -euo pipefail
cd "$(dirname "$0")/smart"
# shellcheck disable=SC2034  # read by record() below
now=1700000000
# Load only the record() function from the script.
eval "$(sed -n '/^record() {/,/^}/p' ../../plugin/openmediavault-omve/usr/sbin/omve-smart)"
fail=0
check() {  # name, jq test, json, rc, prev
  local out; out=$(record "$(cat "$3")" "$4" "$5" "id-$1" /dev/x 1)
  if jq -e "$2" >/dev/null <<< "$out"; then echo "ok   $1"; else echo "FAIL $1: $out"; fail=1; fi
}
check hdd-ok   '.smart and .passed and .realloc == 0 and .crc == 3 and .crc_base == 3 and .rotational and .temp == 38 and .hours == 21432 and .asleep == false' hdd-ok.json 0 null
check hdd-bad  '.passed == false and .realloc == 24 and .pending == 8 and .uncorrectable == 2 and .temp == 56' hdd-bad.json 8 null
check baseline '.realloc == 24 and .realloc_base == 10' hdd-bad.json 8 '{"realloc_base":10,"crc_base":0}'
check nvme     '.smart and .rotational == false and .nvme.percentage_used == 3 and .nvme.spare == 100 and .realloc == null' nvme.json 0 null
check standby  '.asleep and .temp == 38 and .checked == 1690000000' standby.json 2 '{"id":"id-standby","temp":38,"checked":1690000000,"smart":true}'
check standby-first '.asleep and .smart == null' standby.json 2 null
check nosmart  '.smart == false and .passed == null and .model == "QEMU HARDDISK" and .usb == false' nosmart.json 4 null
out=$(record "$(jq 'del(.model_name, .user_capacity)' nosmart.json)" 4 null id-usb /dev/x 1 usb 61530439680 "DataTraveler 3.0")
if jq -e '.usb and .model == "DataTraveler 3.0" and .size == 61530439680' >/dev/null <<< "$out"; then
  echo "ok   usb-model"
else
  echo "FAIL usb-model: $out"; fail=1
fi
exit $fail
