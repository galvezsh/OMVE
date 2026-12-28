# Block: access (F3) — accounts, SSH, lockout, banner
Reference (0.18): `git show 8d6dc27:lib/identity.sh`, `8d6dc27:lib/ssh.sh`, `8d6dc27:lib/banner.sh`.
All OMV-managed accounts go through OMV RPC (UserMgmt); service accounts with useradd (OMV must
not list them as login users). Passwords: secrets.env or asked (ui.ask_password) only when the
account does not exist yet; ≥ 10 chars; passed to RPC with secret=True.

## Pre-check (inside check() of the first step, also run by `omve plan`)
Slot check for every account/group (admin, smb, omve-media 2100, every app account and group):
a name that exists with another id, or an id owned by another name → E-ID-CONFLICT (nothing changed).

| # | Step id | check (None when…) | apply | Notes |
|---|---|---|---|---|
| 1 | access.media-group | group omve-media gid 2100 exists | `UserMgmt.setGroup {name, gid: 2100, comment: "OMVE: media library and downloads", members: []}` | |
| 2 | access.service:<name> (one per app account) | user + private group (gid = uid) exist, shell /usr/sbin/nologin, locked (`passwd -S` field 2 = L), extra groups present | `groupadd -g UID NAME`; `useradd -M -N -d /nonexistent -s /usr/sbin/nologin -u UID -g UID -c "OMVE service account" NAME`; `usermod -L -s /usr/sbin/nologin`; `usermod -aG G` per group | never in OMV's user list |
| 3 | access.admin | OMV user exists with uid, shell /bin/bash, groups ⊇ {users, sudo, _ssh, openmediavault-admin, omve-media}, home /home/<u> 0700 | `UserMgmt.setUser {name, uid, groups, shell, password (new only, else ""), email: "", comment: "OMVE administrator", disallowusermod: false, sshpubkeys: <current keys>}` (secret); home: `install -d -m0700 -o U -g users`, copy /etc/skel, chown -R | existing user: keep password + keys (read with UserMgmt.getUser) |
| 4 | access.admin-no-samba | `pdbedit -L -w` line of admin has `D` flag (or no line) | `smbpasswd -d <admin>` | OMV gives every user a Samba account |
| 5 | access.sudo-policy | no NOPASSWD rule in /etc/sudoers{,.d/*} (non-comment) | none: Fatal E-SUDO-NOPASSWD (owner must remove it) | check-only step |
| 6 | access.admin-groups | admin not in docker, libvirt, kvm | none: Fatal E-ADMIN-GROUPS | check-only |
| 7 | access.smb-user | OMV user exists, uid, shell /usr/sbin/nologin, groups ⊇ {users, omve-media} | `UserMgmt.setUser` (comment "OMVE Samba only") | |
| 8 | access.apply | Config.isDirty false | apply_changes | |
| 9 | access.web-admin-locked | `passwd -S admin` field 2 = L | `usermod -L admin` | web UI is used with the admin user |
| 10 | access.web-lockout | /etc/pam.d/openmediavault-common-auth pam_faillock lines have deny=3 unlock_time=300 fail_interval=300 | rewrite only those 3 values in the pam_faillock lines (file is an OMV conffile, kept on upgrade) | file missing or no pam_faillock → warning, no change |
| 11 | access.smb-lockout | `pdbedit -P "<policy>"` values: bad lockout attempt=3, lockout duration=5, reset count minutes=5 | `pdbedit -P "<policy>" -C <value>` | Samba not installed → warning |
| 12 | access.sshd-defaults | /etc/default/openmediavault has the block `# >>> omve` … `# <<< omve` with OMV_SSHD_X11FORWARDING="no", OMV_SSHD_ALLOWGROUPS="_ssh", OMV_SSHD_LOGINGRACETIME="30"; and /srv/pillar/omv/default.sls has `SSHD_X11FORWARDING: no` | rewrite the block; `omv-salt stage run prepare` | prepare stage renders the defaults into the pillar |
| 13 | access.admin-keys | every valid key of keys/*.pub is in the admin's OMV sshpubkeys (compare key bodies, field 2) | merge (keep existing) and `UserMgmt.setUser` with all user fields from getUser + new sshpubkeys | validate each key with `ssh-keygen -l -f <tmpfile>`; RFC4716 → `ssh-keygen -i -f`; invalid key → warning |
| 14 | access.ssh | `SSH.get` matches: enable true, port, passwordauthentication = not confirmed, pubkeyauthentication true, permitrootlogin false, tcpforwarding false, compression false, extraoptions = "MaxAuthTries 3" (+ "\nAuthenticationMethods publickey" when confirmed) | `SSH.set {…}`; apply_changes; `sshd -t` | see confirmation flow below |
| 15 | access.banner | files of the login banner equal | install /etc/xdg/fastfetch/config.jsonc (language words), /etc/profile.d/omve-banner.sh, /usr/local/lib/omve/banner-info, /usr/local/lib/omve/logo.txt; /etc/omve/language | port from 8d6dc27:lib/banner.sh into files/banner/ (static) + a small renderer for the language words; keep exact layout (tested with fastfetch 2.40, logo 26x32 px = 16 lines + 1 padding) |

## SSH key confirmation (anti-lockout)
- state.ssh_keys_confirmed false → passwords stay ON. If the admin has ≥ 1 key: print
  `ssh <admin>@<first IP of hostname -I>` and ask (tty, never auto-yes unless
  --confirm-ssh-keys) "Did you log in with the key?" → yes sets the state and the SSH step turns
  passwords off in the same run.
- No key → warning "passwords stay on; add keys to keys/ and run again".
- Verify after step 14 with `sshd -T -C user=<admin>,host=localhost,addr=127.0.0.1`:
  permitrootlogin no, allowgroups _ssh, passwordauthentication (no when confirmed),
  x11forwarding no, allowtcpforwarding no, maxauthtries 3.
- If libpam-google-authenticator is installed → warning only.

Traps: `omv-rpc setUser` echoes the password: never log RPC output with secrets. A new tab of the
OMV web UI needs its own login (sessionStorage) — irrelevant here but do not "fix" it.
