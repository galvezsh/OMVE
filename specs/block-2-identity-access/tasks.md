# Block 2 — Tasks

- [x] T1: config + `lib/identity.sh` ranges, groups, service accounts (AC0, AC12–AC14).
  Check: `getent passwd/group` IDs, `passwd -S` locked, no pdbedit entry, wrong range stops.
- [x] T2: admin + Samba user + web admin lock (AC1–AC5, AC11). Check: groups, sudo asks
  password, `smbpasswd -d` on admin, web login works with admin (RPC authUser), `admin` locked.
- [x] T3: `lib/ssh.sh` keys + settings + anti-lockout (AC6–AC10). Check: key login works,
  root denied, password still on before confirmation, off after `--confirm-ssh-keys`.
- [x] T4: `lib/banner.sh` (AC15). Check: banner on `ssh -t`, nothing on `ssh host true`.
- [x] T5: idempotence + log without secrets (AC16–AC17). Check: second run changes nothing,
  `grep` of the passwords in the log finds nothing.

All checked on VM `omve-test` (2026-11-28) from snapshot `bloque1`: accounts, IDs, locked
service accounts without Samba, admin Samba entry disabled, web roles (sysadmin admin,
smbuser user, `admin` and services rejected), sudo asks password, root/password/smbuser SSH
denied after `--confirm-ssh-keys`, banner only on interactive login, second run changes no file
nor OMV config, 0 secrets in the log. Not checked: shellcheck; interactive password prompts
(tests used the secrets file).
