# AGENTS.md — OMVE (Open Media Virtual Environment)

Bash provisioning tool that turns a fresh OpenMediaVault 8 + omv-extras install into the OMVE
home server (NAS + Docker + KVM on ZFS). Runs on the server as root.

## Architecture
Core library + thin command line, plain Bash (no extra dependencies on the server).

```
omve                 entry point: parses flags, runs preflight, dispatches stages
profiles/defaults.yaml  every option with its generic default (committed)
profiles/example.yaml   documented example profile; real profiles live OUTSIDE the repo
lib/config.sh        loads profiles/defaults.yaml + --profile FILE.yaml (python3-yaml + jq),
                     cfg/cfg_json readers, exports OMVE_* vars for blocks 1-3
lib/profile_check.py validates the merged config (JSON on stdin) before any change: every
                     name/path/number that reaches a root command is checked here
lib/common.sh        logging, prompts, state file, run/try helpers
lib/<area>.sh        one file per area: preflight, kernel, zfs, packages (omv-extras), memory,
                     sysdisk (system disk care), identity, ssh, banner, storage (B3), docker (B4),
                     virt (B5), health (B6), dashboard (B7), mirror (B8)
sbin/omve-mirror     standalone script installed on the server by B8 (/usr/local/sbin): syncs the
                     system disk mirror (timer), result in /var/lib/omve/mirror.json
specs/block-N-*/     spec.md, plan.md, tasks.md per block (user calls them "bloques")
stacks/<svc>/        hardened compose.yaml + .env.example per service (see stacks/README.md)
plugin/openmediavault-omve/  own OMV plugin (dashboard): DEBIAN/ + files at their install paths
tools/build-plugin.sh        builds dist/openmediavault-omve_<ver>_all.deb (dist/ git-ignored)
assets/logo/                 OMVE logo (omve*, README header) and SpyTower logo (spytower*): SVG + PNGs
tools/render-logo.py         renders the PNGs (librsvg via GdkPixbuf) and copies the page's icons
tests/test-smart.sh          checks omve-smart's parser against sample smartctl JSON (tests/smart/)
tests/test-lang.py           checks SpyTower's language files (www/lang/*.json) and the keys the code uses
tests/test-events.py         checks omve-events (plugin usr/sbin, Python 3 stdlib: SpyTower "Eventos"
                             collector) on sample journal lines (tests/events/), diffs and storage
```

- State lives on the server in `/var/lib/omve/state` (stage done, reboot pending).
- No compatibility with old profile keys or old installs (user's choice 2026-12-03: nobody else
  has profiles yet): rename keys freely and update tmp/perfil-vm and the private profile.
- Log: `/var/log/omve/omve.log` (dir 0700, file 0600). One run at a time: flock on /run/omve.lock.
- `omve` exports LC_ALL=C.UTF-8: tool output (virsh, sshd -T, zpool...) is parsed, never localized.

## Configuration
- `omve install --profile FILE` reads the profile (any .yaml name; a folder means
  <folder>/perfil.yaml) and merges it over profiles/defaults.yaml (maps merged, lists replaced).
  The profile path is remembered in the state file (PROFILE) for later stages.
- Passwords may live in the profile (admin.password, smb.password): the file must be 0600/0400
  or OMVE stops. SSH keys: admin.ssh_keys and DIR/keys/*.pub.
- The profile, its folder and keys/ must not be group/other-writable (root runs what they
  say). A new profile key needs: a default in profiles/defaults.yaml, a check in
  lib/profile_check.py and a line in profiles/example.yaml.
- Personal data never goes into this repo: defaults, example, README and stacks use generic
  names (sysadmin, smbuser, pools tank/flash, /mnt/tank, TZ Etc/UTC). Release checklist:
  RELEASE.md.

## Code documentation (shdoc style, like Javadoc)
Every function has a comment block right above it:
```
# @description What it does (continuation lines indented with "#   ").
# @arg $1 type Meaning.          (one per positional argument; $@ for variadic)
# @stdout What it prints.        (when the output is used)
# @exitcode N Meaning.           (when the status matters)
```
Each lib file starts with `# @file name.sh` and `# @brief one line`.

## Rules
- Do it the OMV way: use OMV/omv-extras tools (`omv-installproxmox`, `omv-removekernels`,
  `omv-rpc`, `omv-salt deploy`) instead of editing files OMV regenerates (ssh, samba, smart...).
- Every step idempotent: check first, change only if needed, safe to re-run.
- Preflight never changes anything; a failed check stops the script.
- Never touch data disks or pools unless a spec says so.
- Secrets only in the private profile (perfil.yaml 0600) or /root/omve.secrets; never in the repo.
- User-facing messages of the omve script in Spanish; SpyTower texts only in www/lang/*.json
  (6 languages, run tests/test-lang.py); code, comments and agent docs in English.
- `shellcheck -x -S style` clean; `set -Eeuo pipefail` in the entry point.
- Prompts read /dev/tty (`have_tty`), never stdin: blocks run inside `while read` loops.
- Never `cmd | grep -q` under pipefail (SIGPIPE): use a here-string. jq `a // b` treats false
  as missing: never use it for booleans.
- Pools: only data vdevs (stripe, mirror, raidz1-3, any mix). cache/log/special/spare/dedup
  are out of scope on purpose (profile_check rejects them with a hint to use `zpool add`).
- Any value from the profile goes to jq with --arg/--argjson and to commands as one quoted
  argument; it is validated by lib/profile_check.py first.

## Testing
Test VM `omve-test` on the dev laptop (libvirt `qemu:///system`): 8 GiB RAM, 4 vCPU with
host-passthrough (nested virt), UEFI without Secure Boot, system disk on USB bus (64 GiB),
6 SATA disks of 16 GiB for two test pools (2x2 mirrors + 1 mirror) that carry the real server's
models and serial numbers (same /dev/disk/by-id names as the private profile; the 2 SSDs report
"not rotational"), set by tmp/vm-disknames.sh (git-ignored: private serials; VM off; re-run after a
snapshot revert, fulltest.sh does it), and a second USB disk of 16 GiB (serial ESPEJO0001, boot
order 2) as the system disk mirror (B8).
Take a libvirt snapshot before each stage test so it can be rolled back (VM shut off).
shellcheck is not installed on the laptop: run it inside the VM (`apt install shellcheck`).
Full test = revert snapshot `limpio-sin-extras`, copy repo to /root/omve + profile + secrets
(/root/omve.secrets 0600, passwords >= 10 chars), `omve install --profile ... --yes --reboot
--confirm-ssh-keys` twice (stage 1, reboot, stage 2), then once more to prove idempotence.
