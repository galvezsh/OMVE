# Block 2 — Plan

## Files
| File | Role |
|---|---|
| `omve.conf` | names, IDs, ranges, services, keys file, secrets file |
| `lib/identity.sh` | ID-range validation, groups, service accounts, admin, Samba user, web `admin` lock |
| `lib/ssh.sh` | OMV SSH settings, keys, anti-lockout |
| `lib/banner.sh` | fastfetch config (system-wide) + login hook for the admin |
| `omve` | runs Block 2 after Block 1 stage 2; flag `--confirm-ssh-keys` |
| `keys/` | public keys to install for the admin (git-ignored except README) |

## How (OMV way, checked on VM 2026-11-28)
- Humans via `omv-rpc UserMgmt setUser` (params: name, uid, groups, shell, password, email,
  comment, disallowusermod, sshpubkeys[openssh or RFC4716]). Side effects seen:
  - creates a Samba account automatically (pdbedit) → admin's Samba entry disabled with
    `smbpasswd -d`; service accounts are NOT created through OMV.
  - home dir is not created (user homes disabled in OMV) → OMVE creates /home/<admin> (0700).
  - keys stored as RFC4716; to merge, convert with `ssh-keygen -i` and compare key bodies.
  - marks modules dirty (ssh, postfix) → `omv-rpc Config applyChanges {"modules":[],"force":false}`.
- Groups with fixed GID via `omv-rpc UserMgmt setGroup` (name, gid, comment, members) for
  `omve-media` (visible in OMV for shares later); private service groups via `groupadd`.
- Service accounts: `useradd -M -N -d /nonexistent -s /usr/sbin/nologin -u UID -g GID`,
  password locked (`!`). Never in OMV → no Samba entry, not usable in the web UI.
- SSH: `omv-rpc SSH set` (enable, port, passwordauthentication, pubkeyauthentication,
  permitrootlogin, tcpforwarding, compression, extraoptions). Template keywords that the
  settings do not cover come from `/etc/default/openmediavault` (conffile, kept on upgrades):
  OMVE writes a marked block with `OMV_SSHD_X11FORWARDING="no"`, `OMV_SSHD_ALLOWGROUPS="_ssh"`,
  `OMV_SSHD_LOGINGRACETIME="30"`. sshd uses the first value of a keyword, and extraoptions go
  after the template ones, so extraoptions only add new keywords: `MaxAuthTries 3`, and after
  confirmation `AuthenticationMethods publickey`.
- Web `admin`: `usermod -L admin` (OMV authenticates with PAM, so a locked password = no login).
- Passwords: from `OMVE_SECRETS_FILE` (root:root 0600, keys OMVE_ADMIN_PASSWORD,
  OMVE_SMB_PASSWORD) or asked twice with `read -s`. Min 10 chars (12 before 2026-11-29). Passed to omv-rpc with
  `run_secret` (command not logged).
- fastfetch 2.40.4 (Debian): has Zpool, Disk, PhysicalDisk modules. Config at
  `/etc/xdg/fastfetch/config.jsonc`; hook `/etc/profile.d/omve-banner.sh` shows it only for
  interactive SSH logins of `OMVE_ADMIN_USER`.

## State keys
`BLOCK2_DONE`, `SSH_KEYS_CONFIRMED`.

## Risks
- Disabling root SSH removes the test path used so far: VM tests continue as the admin with key
  and `sudo -S` (password from the secrets file).
- `--yes` must never confirm SSH keys: only an interactive "s" or `--confirm-ssh-keys`.
