# SpyTower "Eventos" — event history
Status: done 2026-12-03 (plugin 0.21.0, OMVE 0.12.0; all phases tested on the VM); plan.md, tasks.md

## Goal
OMV keeps few, shallow events and the raw logs are scattered. The owner wants ONE curated place
that answers "what happened, and when?": above all security attempts and containers that run
now but kept failing before, plus system events and version changes to match a problem with
the change that caused it.

## User stories
- As the owner, I want to see failed and blocked logins (web, SSH, Samba, sudo) with user and
  IP, so I know if someone is trying to get in.
- As the owner, I want each container's crashes and restarts over 24 h / 7 d, so an unstable
  container that is "running now" does not go unnoticed.
- As the owner, I want unclean shutdowns, failed services, VM crashes, alerts sent and mirror
  results, and every update (OMV, kernel, packages, images), in one timeline.
- As the owner, I want to know where each event came from, so I can check it in the original log.

## Acceptance criteria
Collection (no new daemon, nothing new installed)
- AC1: A timer (omve-events, every minute) reads each source only from where it stopped last
  time (saved cursor), so nothing is lost across reboots and nothing is read twice.
- AC2: Security: failed/locked logins on the OMV web, SSH (failed, accepted with user + IP),
  Samba auth failures, sudo failures; successful OMV web logins. Samba only logs failed logins
  with `auth_audit:2`: Block 3 adds it to OMV's Samba extra options (only setting changed).
  Bursts are grouped: "23 intentos fallidos por SSH desde X en 10 min".
- AC3: Containers (by comparing `docker inspect` between runs: Docker keeps only a short
  in-memory event buffer that health checks fill in minutes): died (exit code), restarted, OOM-killed, healthy → unhealthy, and the
  automatic restart of CRITICAL containers (★ / label omve.critical, done by omve-alert).
- AC4: System: boot after an unclean shutdown, failed systemd units, VM crashed/started/stopped,
  red alerts e-mailed (new/resolved), system disk mirror failures.
- AC5: Versions: OMV/kernel/package upgrades (apt history), container image updates
  (omve-update), runs of omve.
- AC6: Disks: only state changes (pool state, scrub/resilver start-end with errors): the detail
  stays in the Discos view (no repeated information).
- AC7: Every event keeps: time, kind (security | containers | system | versions | disks), level
  (info | warn | bad), object (container, user, IP, pool...), a text key + values (translated by
  the page, 6 languages), its source (e.g. journal:sshd, docker, apt) and the original line.
Storage
- AC8: Events go to the dataset marked `use: events` in the profile (on an SSD pool), one JSON
  lines file per month, written once per run (little wear); old months gzip-compressed.
- AC9: Without that dataset, or while its pool is missing, events go to a small spool on the
  system disk and move to the dataset when it is back ("pool faulted" is still recorded).
- AC10: Retention from the profile (`events.keep_months`, default 12); files readable by root
  only.
Page (read-only, admins only)
- AC11: A third view "Eventos": filter chips per kind with counts, period 24 h / 7 d / 30 d,
  4 summary tiles (security, containers, system, versions), container stability table
  (restarts 24 h / 7 d, per-day bars, last failure + cause), timeline grouped by day.
- AC12: Hovering an event shows its source and original line; "Ver en OMV ↗" opens OMV's logs
  page when OMV has one for that source.
- AC13: Red issues at the top that have events link to "Ver en Eventos".

## Out of scope
Raw logs (OMV's Diagnostics → Logs), actions from the page, new collectors (sensors, network
traffic per client), tamper-proof hash chain (maybe later).

## Open questions
None. (Decided: name "Eventos"; keep 12 months by default, configurable; dataset `use: events`,
the owner's profile puts it on flash.)
