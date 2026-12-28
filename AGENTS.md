# AGENTS.md — OMVE (Open Media Virtual Environment)

Python tool that turns a fresh OpenMediaVault 8 (Debian 13) into the home server described by a
short profile (NAS + Docker apps + KVM on ZFS, optional hard-disk array), plus SpyTower, an own
OMV plugin (dashboard, alerts, image updates). Runs on the server as root.
`main` = the Python rewrite (0.20, squash of the local branch `rebuild`, never pushed: its old
commits hold private data). Old Bash 0.18 for reference only: `git show 8d6dc27:lib/<file>.sh`.
Design: specs/rebuild/ (installer), specs/spytower-*, specs/block-7-dashboard and
specs/version-array-acks (SpyTower); state: CONTEXT.md. Licence AGPL-3.0-only (LICENSE).

## Architecture (details: specs/rebuild/core.md)
Core library + thin CLI, desired-state engine: every step is check → apply → verify.
```
omve                        launcher: python3 -I src/omve/__main__.py
src/omve/cli.py             commands: check | plan | apply | status | profile | apps | nightly | backup | version
src/omve/apps_cmd.py        omve apps list|up|down|restart|logs|update
src/omve/errors.py          OmveError + codes (E-…); tests assert codes, never text
src/omve/ui.py, log.py      terminal lines ([OK] [DONE] [PLAN] [WARN] [FAIL]), prompts on /dev/tty, log file
src/omve/profile/           load (perm checks) → validate (all problems) → frozen model; secrets.env
src/omve/engine/            Step, runner (idle wait, retry/backoff, verify, NeedsReboot), state.json
src/omve/system/            the ONLY code that touches the machine: proc, files, idle, apt, omv, zfs,
                            disks, users, systemd, docker, virt, borg, nightly_ops, mail, host
src/omve/blocks/            what to do, one module per block, returns Steps from the profile
src/omve/nightly.py         nightly job (dumps → ZFS snapshot → Borg → prune → SnapRAID → check)
src/omve/storage_map.py     storage map verify (pure): where each thing is vs where it should be
files/                      static files installed verbatim (banner, units)
apps/<app>/                 generic app templates: compose.yaml + app.yaml (apps/README.md)
plugin/openmediavault-omve/ SpyTower plugin (PHP RPC + plain JS page, 6 languages); kept as is
tools/                      build-plugin.sh, render-logo.py
tests/unit/                 unittest + FakeSys (tests/fake.py); tests/fixtures/profiles/
tests/vm/                   VM helpers (vm.sh, fullrun.sh, typed.py); private.env git-ignored
tests/test-{lang,events}.py, test-smart.sh   SpyTower plugin tests
```
Block order: preflight, base, access, storage, docker, apps, vms, health, dashboard, backup, map.

## Rules
- Python 3.13 (server), stdlib + PyYAML only; no pip on the server. Type hints; frozen
  dataclasses for the profile; one-line docstring on every function and class.
- Blocks never import subprocess; system/* never reads the profile. Helpers live once, in system/.
- Errors are exceptions with a code; never swallow (`except Exception` only in cli.py and per
  nightly step). No shell=True; argv lists; secrets via stdin/0600 files, never argv or logs.
- check() never changes anything; apply() is followed by check() again (must be None).
- Before every apt/OMV step: wait_idle(); retry only Transient errors.
- OMV-managed things only through OMV RPC (`openmediavault.rpc.call`) + Config.applyChanges; never
  edit files OMV regenerates (ssh, samba, smart, fstab entries of OMV, snapraid.conf, mergerfs).
- Data disks: never formatted unless recognised as new; wipe needs `wipe: true` + typed name.
- User-facing text of the CLI: English. SpyTower texts only in www/lang/*.json (run test-lang.py).
- Personal data never in this public repo: generic names (sysadmin, smbuser, flash, bulk, tank,
  /mnt/bulk, TZ Etc/UTC). CONTEXT.md is local only (git-ignored).
- Commits GPG-signed by the owner (pinentry): when nobody can type the passphrase, leave the
  work staged and say so.

## Build and test
- `tests/run`: ruff (src, tests), unittest on Python 3.13 via uv, compileall, plugin tests. Must
  pass before every commit.
- VM tests: specs/rebuild/testing.md (layouts, snapshots, per-block procedure, fault injection).
- Plugin package: `tools/build-plugin.sh` → dist/ (git-ignored); the dashboard block builds it on the server.
