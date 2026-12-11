# Blocks: vms (F7), health and dashboard (F8)
Reference (0.18): `git show main:lib/virt.sh`, `main:lib/health.sh`, `main:lib/dashboard.sh`.

## vms (features.vms; off = nothing of KVM is installed or touched)
| # | Step id | check (None when…) | apply | Notes |
|---|---|---|---|---|
| 1 | vms.plugin | openmediavault-kvm installed; libvirtd enabled + active | apt install; `systemctl enable --now libvirtd.service` | |
| 2 | vms.guests | /etc/default/libvirt-guests has exactly `ON_SHUTDOWN=shutdown`, `SHUTDOWN_TIMEOUT=<vms.shutdown_timeout>`, `PARALLEL_SHUTDOWN=4` | replace/append those keys only (Debian conffile) | Debian's 300 s held every power-off with an ACPI-deaf VM |
| 3 | vms.pool | `virsh -c qemu:///system pool-info omve-vms` exists, target <F mp>/vms, State running, Autostart yes | `pool-define-as omve-vms dir --target <F mp>/vms`; `pool-start`; `pool-autostart` | |
| 4 | vms.apply | Config.isDirty false | apply_changes | |

## health
| # | Step id | check (None when…) | apply | Notes |
|---|---|---|---|---|
| 1 | health.smart | `Smart.getSettings` enable true, powermode standby, interval 1800 | `Smart.setSettings {enable: true, interval: 1800, powermode: "standby", tempdiff, tempmax (kept)}` | never wakes sleeping disks |
| 2 | health.smart-disk:<byid> (every pool/array disk AND the system disk) | `conf.service.smartmontools.device` has its devicefile enabled | `Smart.setDeviceSettings {uuid: NEW_UUID, devicefile: <readlink -f>, enable: true}` | failure on virtual disks → warning, step done |
| 3 | health.smart-tests:<byid> (same disks) | jobs with comment `OMVE S <byid>` and `OMVE L <byid>` exist | `Smart.setScheduledTest {uuid: NEW_UUID, enable: true, devicefile, type: S|L, comment, month: "*", hour: S "03" / L "04", dayofmonth: S "*" / L "01", dayofweek: S "7" / L "*"}` | dayofweek is 1-7 (7 = Sunday) |
| 4 | health.scrub:<pool> | `conf.service.zfs.scrubjob` has pool == <pool> or "*" | `Zfs.setScrubJob {uuid: NEW_UUID, enable: true, pool, execution: "monthly", minute: ["0"], hour: ["2"], dayofmonth: ["1"], month: ["*"], dayofweek: ["*"], everynminute: false, everynhour: false, everyndayofmonth: false, sendemail: true, emailonerror: true, comment: "OMVE scrub <pool>"}` | |
| 5 | health.snapshots:<dataset>:<unit> (folders with snapshots, apps) | job with comment `OMVE <unit> <dataset>` has retention + recursive as wanted | `Zfs.setSnapshotJob {uuid: existing or NEW_UUID, enable: true, dataset, prefix: "omve-<unit>", retention: N, retentionunit: "count", recursive, execution: <unit>, minute: ["0"], hour: ["3"], dayofmonth: ["*"], month: ["*"], dayofweek: ["*"], everynminute: false, everynhour: false, everyndayofmonth: false, sendemail: false, emailonerror: true, comment}` | app datasets: recursive true (children together) |
| 6 | health.spindown:<byid> (rotational disks of the hdd tier; `/sys/block/<dev>/queue/rotational` = 1) | APM disks (`smartctl -g apm` shows "APM level is" or "APM feature is: Disabled"): `conf.system.hdparm` entry apm 127, spindowntime = code, writecache true; others: listed in /etc/default/hd-idle | APM: `DiskMgmt.setHdParm {uuid, devicefile, apm: 127, aam: 0, spindowntime: code, writecache: true}` + apply + `systemctl start smartctl-hdparm.service`; non-APM: /etc/default/hd-idle = `# Managed by OMVE` / `START_HD_IDLE=true` / `HD_IDLE_OPTS="-i 0 -a <byid> -i <secs> …"` + enable + restart hd-idle | code = minutes ≤ 20 → m*12; else min(251, 240 + ceil(m/30)). WD40EFAX (SMR) has no APM → hd-idle |
| 7 | health.system-image | (backups place exists) openmediavault-backup installed; `Backup.get` sharedfolderref = share `backups`, method, keep, keepmode count; omve-sysbackup.timer enabled | install; `Backup.set {sharedfolderref, method, root (kept), extraoptions (kept), keep, keepmode: "count", passwd: "", verbose: false}`; units /etc/systemd/system/omve-sysbackup.service (`Type=oneshot`, `ExecStart=/usr/sbin/omv-backup`) + .timer (`OnCalendar=Sun *-*-* 05:00`, `Persistent=true`, `RandomizedDelaySec=15min`) | default method fsarchiver (copies used files only; dd copies the whole disk): prove a restore path in the VM (T8.2); fall back to dd if fsarchiver fails. Exclude /var/lib/docker and /var/lib/containerd from the image (re-downloaded at start): check how openmediavault-backup passes `extraoptions` to fsarchiver (`--exclude=`) in T8.2 |
| 8 | health.apply | Config.isDirty false | apply_changes | |
| 9 | health.mail | no `mail:` → check-only warning when `EmailNotification.get` enable false. With `mail:`: get() fields {enable, server, port, tls, sender, authenable, username, password, primaryemail, secondaryemail} equal wanted | `EmailNotification.set` (secret) + apply; `EmailNotification.sendTestEmail`; after 15 s `postqueue -p` last line "Mail queue is empty" else warning | Gmail shows app passwords in groups of 4: remove spaces. Notifications off links sendmail → /bin/true (mail silently dropped) |

VM results 2026-12-10 (b5-L1): OMV stores SMART/hdparm device files as by-id links (NVMe without
the `_1` namespace suffix): compare by real device. App snapshot jobs are recursive only when no
child dataset has its own `snapshots:` (plex/transcode, transmission/incomplete have `{}`): then one
job per dataset. hd-idle: always written; with no disk needing it START_HD_IDLE=false + unit
disabled (it failed at every boot). System image T8.2: fsarchiver of the 58 GB root (4.6 GB used)
took 218 s; `extraoptions` reach fsarchiver as extra args, `--exclude=/var/lib/docker
--exclude=/var/lib/containerd` work; restfs to an 8 GB loop file: 83655 files, 0 errors, omve
present, containerd folder absent. fsarchiver stays the default.

System-disk health in SpyTower (T8.3): omve-smart must read the system disk too, and the
"Disco de sistema" card shows its wear for SATA SSDs as well (today only NVMe `percentage_used`):
smartctl JSON device statistics "Percentage Used Endurance Indicator" or the vendor attribute
(Crucial: 202 Percent_Lifetime_Remain) — check the field names on a real BX500 `smartctl -j -x`;
yellow ≥ 90 % used, red ≥ 100 %, plus reallocated/pending sectors and unsafe shutdowns growth.

T8.3 done 2026-12-10: omve-smart runs `smartctl -a -l devstat`; `wear` = NVMe percentage_used, else
(SSDs only: rotation_rate 0) devstat "Percentage Used Endurance Indicator", else 100 - normalized
value of attribute 202/231; `unsafe` = NVMe unsafe_shutdowns or attribute 174, warned when it grows
over its first reading (n_unsafe, 6 languages). Not yet checked on a real BX500. Plugin 0.28.1:
postinst restarts openmediavault-engined before the timers (first omve-alert run failed with "RPC
service 'Omve' not found"). VM: every Omve RPC answers; the visual check at 390 px needs an OMV
login in a browser: left to the owner.

## dashboard (features.dashboard)
| # | Step id | check | apply | Notes |
|---|---|---|---|---|
| 1 | dashboard.language | /etc/omve/language = language (auto → locale, unknown → en) | write | read by SpyTower, omve-alert, banner |
| 2 | dashboard.events | /etc/omve/events.conf = `DIR=/var/lib/omve/events` (system disk, 0.20) / `KEEP_MONTHS=<n>` and the folder exists 0700 | write + ensure_dir (/var/lib/omve 0755 first) | |
| 3 | dashboard.plugin | `dpkg-query -W openmediavault-omve` version = plugin/…/DEBIAN/control Version | `dpkg-deb --root-owner-group -Zxz --build plugin/openmediavault-omve <tmp>/openmediavault-omve_<v>_all.deb`; apt install that file | prints the page URL http://<ip>/spytower/ |

## Contract files SpyTower reads (must exist with these formats)
/etc/omve/version (text), /etc/omve/language (text), /etc/omve/array.json (array.md step 11),
/etc/omve/events.conf, /etc/omve/nightly.json + /var/lib/omve/nightly.json +
/var/lib/omve/parity-state.json (backup block), /etc/omve/backup.pass (0600). Plugin-owned:
/var/lib/omve/{smart,updates,alerts,critical-restarts,autoheal}.json, /run/omve/*.
