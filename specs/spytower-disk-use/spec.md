# Spec — SpyTower: how much each disk has worked (approved by the owner 2026-12-28)

Plugin 0.29.1 → 0.30.0, OMVE 0.20.1 → 0.20.2. Status: built and tested on the laptop; left: see it on a real server.

- AC1: "Horas" keeps the raw hours. Its tooltip says what they mean: `Encendido: 1050 días (2 años y 320 días)`; under a year, only the days.
  Years of 365 days, whole days, rounded down.
- AC2: the same tooltip adds how long the disk really worked, when it says so: hard disks `Motor girando: 12.294 h (1 año y 147 días)`,
  NVMe `Leyendo o escribiendo: 16 h`. SATA SSDs do not count it: no line.
- AC3: new column "Leído / escrito" after "Horas" in the three tables (ZFS, arrays, others): totals since the disk was made, in decimal
  units as the makers rate them (`55,7 TB / 11,3 TB`; under 1 TB, `860 GB`). `—` when the disk does not say.
- AC4: a phone has no hover: there the tooltip's lines are written under the hours. Nothing wider than the screen at 390 px.
- AC5: a sleeping disk is not woken up and keeps its last values. No new alerts.

## Sources (checked on 9 real disks: 4 WD Red, 1 Crucial BX500, 2 SATA P3, 2 KingSpec NVMe)
- NVMe: `data_units_read/written` x 512000 bytes; `controller_busy_time` is in MINUTES.
- ATA: device statistics (`-l devstat`, already asked for): "Logical Sectors Read/Written" x logical block size, "Spindle Motor
  Power-on Hours"; only when the entry is marked valid.
- Some SATA SSDs (seen: P3 2 TB) keep only 32 bits of those counters: back to zero every 2.2 TB, so alone they say 1.7 TB written where it
  is 6.1. Their attributes 241/242 hold the whole count in units of 65536 sectors (32 MiB), and complete it only when both agree in the
  bits they share (one unit apart at most). Otherwise the attributes are ignored: their unit changes with the maker.

## Where
`usr/sbin/omve-smart` record(): read_bytes, written_bytes, spin_hours, busy_minutes · omve.inc diskInfo(): the same · omve.js: hoursCell(),
usageCell(), three tables · index.html (table "others") · omve.css · lang/*.json: th_usage, usage_title, hours_on, hours_spin, hours_busy.
Units and plurals come from Intl (no texts for them).

## Tests
tests/test-smart.sh (devstat, invalid entry, NVMe, disk that says nothing, asleep) · tests/test-disk-use.js (node: tooltip and totals) · test-lang ·
page with the real values, desktop and 390 px · on the real server after the update.

## Results (2026-12-28)
tests/run passes. Real readings of the 9 disks through record(), diskInfo() (PHP 8 in a container) and the page: every disk shows its totals; e.g.
a WD Red 25,209 h, 55.7 TB / 11.3 TB; the BX500 860 GB / 886 GB; an NVMe 391 h, 16 h busy. Pictures at 1400 px and 390 px: nothing cut.
Corrected the same day: the first version showed the two P3 as 1.8 TB / 1.7 TB (the wrapped counter); with their attributes, 39.2 / 6.1 TB
and 34.8 / 6.1 TB. Checked with their real numbers in tests/test-smart.sh and by hand, not again in the page.
