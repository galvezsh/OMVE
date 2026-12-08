# Spec — OMVE version, array in the banner, reviewed events (approved 2026-12-08)

Three small additions before the first real install (OMVE 1.0.0 stays, plugin 0.24.1 → 0.25.0).

## 1. Array row in the SSH banner (fastfetch "Discos")
- AC1: with an `array:` tier (/etc/omve/array.json), "Discos" shows one more row after the ZFS
  pools: `<name>  used / total (pct%) - STATE`, space by statfs of the MergerFS mountpoint
  (0 I/O on the disks, like SpyTower).
- AC2 (changed twice 2026-12-08 by the user: MergerFS has no health state of its own; one word,
  the same in every language): the row ends with OK (green), WARNING (yellow: parity sync held
  back, older than 2 days, or never run 2 days after the array was made) or ERROR (red: a disk
  of array.json missing (by-id) or not mounted, mountpoint not mounted (0 / 0), last sync
  failed or older than 7 days). Same limits as SpyTower. omve-nightly writes
  /var/lib/omve/parity-state.json (0644: result + last_sync only; nightly.json stays 0600).
- AC2b (user): names are shown as they really are everywhere (banner and SpyTower): SpyTower no
  longer capitalises pool/array names (one rule for ZFS and the array).
- AC3: without array.json nothing changes. One array per profile (`array:`), so one row.

## 2. OMVE version
- AC4: every changing `omve` run (not `status`, not `--dry-run`) writes its version to
  /etc/omve/version (0644).
- AC5 (changed 2026-12-08 by the user: no line of its own): the OMV line ends with
  " - OMVE <version>"; nothing when the file is missing. The text keeps 17 lines with one pool +
  the array, the height of the logo (an 18th line hung below it).
- AC6: SpyTower's header shows `OMV x · OMVE y · Kernel z` (no SpyTower version: it always
  ships with OMVE). The OMV dashboard widget does not change.

## 3. Reviewed events (SpyTower "Eventos")
- AC7: the Seguridad, Contenedores and Sistema tiles get a "✓ Revisado" button when they show
  something. It saves, on the server (shared by every browser), "reviewed up to" = the time of
  the newest event of that tile the page was showing (so an event collected a minute later
  still counts as new).
- AC8: a tile counts only events after its mark: it turns green, and lights up again with the
  next new event. Bursts are not merged across the mark.
- AC9: nothing is deleted: reviewed events stay in the list, dimmed. The tile's sub-line says
  when it was reviewed, with "Deshacer" (back to the previous mark).
- AC10: RPC `Omve.ackEvents {kind: security|containers|system, upTo: int}` (admins only;
  upTo 0 = undo), stored in SpyTower's settings file; `getEvents` returns `acks`.
  Texts in the 6 languages (tests/test-lang.py).

## Tests
- Banner: on the VM (array layout): row present, ONLINE; one disk's mount gone → DEGRADED.
- Version: `omve storage` writes /etc/omve/version; banner + SpyTower header show it.
- Acks: VM with failed SSH logins → tile yellow → Revisado → green, rows dimmed → new failure
  → yellow again; Deshacer restores; mark survives a reload in another browser.

## Results (2026-12-08, VM array layout, `omve install` rerun rc=0, shellcheck + php -l clean)
- Banner (after the user's changes): `<array> 689.95 MiB / 31.87 GiB (2%) - OK` after a real
  nightly run (parity-state.json 0644, readable by the admin); faked states: held → WARNING,
  sync 3 days old → WARNING, 8 days → ERROR, failed → ERROR, missing disk → ERROR; colours
  32/93/91; `OMV 8.8.3-1 (Synchrony) - OMVE 1.0.0`; rendered with a
  terminal emulator (pyte): IP is the last line next to the logo. /etc/omve/version = 1.0.0.
- getServer: tiles omv / omve / kernel; page header "OMV 8.8.3-1 · OMVE 1.0.0 · Kernel …".
- ackEvents: mark, cap at now, undo to the previous mark, kind "disks" rejected; settings file
  keeps critical + dismissed. Page (mock with the VM's events): no mark → 7 failures yellow;
  mark between failures → only the 4 newer counted; mark at the newest → green, "Revisado hoy
  11:32 · Deshacer", security rows dimmed. tests/test-lang.py + tests/test-events.py ok.
