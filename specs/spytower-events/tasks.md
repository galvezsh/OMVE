# Tasks — SpyTower "Eventos"
Phase 1: collector + storage (security, containers, system)
- [ ] T1: Profile `use: events` (0700) + `events.keep_months` (defaults, example, profile_check),
  Block 7 writes /etc/omve/events.conf (AC8, AC10). Check: profile_check good/bad values.
- [ ] T2: Block 3 Samba `auth_audit:2` in extra options, idempotent (AC2). Check: VM rerun.
- [ ] T3: omve-events core: state, journal reader, storage (month files, spool, flush, gzip,
  retention), grouping (AC1, AC7-AC10). Check: tests/test-events.py.
- [ ] T4: Security parsers: ssh, web, sudo, smb, faillock (AC2). Check: fixtures from the VM.
- [ ] T5: Containers diff + system (boot/unclean, failed units, VMs, mirror) (AC3, AC4).
  Check: test-events.py.
- [ ] T6: omve-alert: rename autoheal, structured journal entries (critical restart, mails) (AC3, AC4).
- [ ] T7: Plugin 0.19.0: timer/service, postinst, build; VM: cause every failure for real.
Phase 2: page
- [ ] T8: RPC getEvents (AC11). Check: VM + mock.
- [ ] T9: View "Eventos", lang keys x6, links (AC11-AC13). Check: test-lang, mock screenshots, VM.
Phase 3: versions + disks
- [ ] T10: apt history, omve-update, omve runs, pool/scrub/resilver changes (AC5, AC6).
- [ ] T11: Docs (README, AGENTS, CONTEXT), OMVE 0.12.0, commit per phase.
