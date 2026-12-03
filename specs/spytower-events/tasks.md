# Tasks — SpyTower "Eventos"
Phase 1: collector + storage (security, containers, system)
- [x] T1: Profile `use: events` (0700) + `events.keep_months` (defaults, example, profile_check),
  Block 7 writes /etc/omve/events.conf (AC8, AC10). Check: profile_check good/bad values.
- [x] T2: Block 3 Samba `auth_audit:2` in extra options, idempotent (AC2). Check: VM rerun.
- [x] T3: omve-events core: state, journal reader, storage (month files, spool, flush, gzip,
  retention), grouping (AC1, AC7-AC10). Check: tests/test-events.py.
- [x] T4: Security parsers: ssh, web, sudo, smb, faillock (AC2). Check: fixtures from the VM.
- [x] T5: Containers diff + system (boot/unclean, failed units, VMs, mirror) (AC3, AC4).
  Check: test-events.py.
- [x] T6: omve-alert: rename autoheal, structured journal entries (critical restart, mails) (AC3, AC4).
- [x] T7: Plugin 0.19.0: timer/service, postinst, build; VM: cause every failure for real.
  Done 2026-12-03 on the VM: bad SSH/web/sudo/Samba logins, faillock lock, restart loop (exit
  code from docker events), OOM, unhealthy, docker stop, failed unit, VM killed (crashed),
  critical restart of a frozen Pi-hole + alert mails, events dataset unmounted (spool) and back
  (flushed), power cut (unclean) vs clean reboot (boot only). Not tested yet: mirror events.
Phase 2: page
- [x] T8: RPC getEvents (AC11). Check: VM + mock. Done: omv-rpc and rpc.php with a session.
- [x] T9: View "Eventos", lang keys x6, links (AC11-AC13). Check: test-lang, mock screenshots, VM.
  Done (plugin 0.20.0): page asks 30 days once a minute and filters by kind/period itself;
  bursts merged within 10 min; stability table always 7 d; "Ver en OMV" per source (journal ->
  system logs, docker -> compose containers, libvirt -> KVM); red container/VM/mirror issues
  link to "Ver en Eventos". Mock: tmp/mock (getEvents sample week, EVCASE=spool).
Phase 3: versions + disks
- [x] T10: apt history, omve-update, omve runs, pool/scrub/resilver changes (AC5, AC6).
  Done (plugin 0.21.0): apt history.log (inode + offset; first run = whole current file),
  image changes from the container diff (same name, new image id: by hand or automatic),
  omve-update logs only failed automatic updates, `omve` logs every changing run (start_run),
  zpool status snapshot. VM: scrub, Vault disk offline (DEGRADED) / online (resilver, ONLINE),
  container recreated with another image, apt purge. Alert events reworded "Aviso por correo:
  …" (they record the notification, not the problem again).
- [x] T11: Docs (README, AGENTS, CONTEXT), OMVE 0.12.0, commit per phase.
