# Block 2 — Identity and access
Status: done (SSH keys of phone and beach desktop still pending from the user)

## Goal
Create the people and service accounts of an OMVE server with least privilege: a human admin
who needs `sudo` for anything powerful, a Samba-only account, one locked account per service and
group-based access to data. Names are generic and configurable so the script can be published.

## Accounts (defaults, all overridable in omve.conf)
| Variable | Default | UID/GID | Purpose |
|---|---|---|---|
| `OMVE_ADMIN_USER` | `sysadmin` | 1000 | Human admin: SSH (keys only), sudo with password, OMV web admin |
| `OMVE_SMB_USER` | `smbuser` | 1001 | Samba only: no shell, no SSH, no sudo |
| `OMVE_MEDIA_GROUP` | `omve-media` | 2100 | Shared media library + downloads |
| `OMVE_SERVICES` | see below | 20xx–22xx | One locked account per container |

ID ranges by domain (a shared group, when the domain has one, takes the first id):
| Range | Domain | Shared group | Accounts |
|---|---|---|---|
| 1000–1099 | People | — | 1000 admin, 1001 Samba |
| 2000–2099 | Cloud & network | none (private groups) | 2001 omve-nextcloud, 2002 omve-nextcloud-db, 2003 omve-nextcloud-redis, 2010 omve-wireguard, 2011 omve-duckdns |
| 2100–2199 | Media | 2100 omve-media | 2101 omve-transmission, 2102 omve-plex, 2103 omve-filebrowser |
| 2200–2299 | Virtualization | reserved | none (VMs run as libvirt-qemu) |

Default `OMVE_SERVICES` (name:uid:extra-groups), each with a private group of the same id:
`omve-nextcloud:2001: omve-nextcloud-db:2002: omve-nextcloud-redis:2003: omve-wireguard:2010:
omve-duckdns:2011: omve-transmission:2101:omve-media omve-plex:2102:omve-media
omve-filebrowser:2103:omve-media`
- AC0: Every service UID must fall inside a configured domain range; otherwise the script stops.

## User stories
- As the owner, I want my admin account to need a password for root-level actions, so that a
  stolen SSH key alone cannot take over the server.
- As the owner, I want each container to own only its data, so that a compromised service
  cannot reach the others.
- As the owner, I want to log in by SSH only from my own devices (laptop, phone, beach desktop).
- As someone publishing OMVE, I want account names and IDs in config, not in the code.

## Acceptance criteria
### Admin account
- AC1: It creates `OMVE_ADMIN_USER` through OMV (visible in the web UI) with UID 1000, shell
  bash, groups: sudo, _ssh, openmediavault-admin, `OMVE_MEDIA_GROUP`. Never docker or libvirt.
- AC2: It asks for its password twice (hidden) or reads it from a root-only secrets file; it is
  never written to the log or the config.
- AC3: sudo always asks the admin's password (no NOPASSWD rule anywhere).
- AC4: The default web user `admin` gets its password locked but is not deleted; the admin
  account can log into the web UI as administrator.
- AC5: If UID 1000 or the name already exists with other settings, it stops and explains.

### SSH (configured through OMV settings, not by editing sshd_config)
- AC6: It installs the public keys listed in `OMVE_ADMIN_SSH_KEYS_FILE` for the admin account.
- AC7: Root login over SSH is disabled; only members of `_ssh` can log in.
- AC8: Anti-lockout: password login stays enabled until there is at least one valid key AND the
  user confirms a successful key login from another terminal. Without that, it says what is
  missing and keeps passwords on.
- AC9: After confirmation: password and keyboard-interactive login off, public keys only,
  no TCP forwarding, no X11 forwarding.
- AC10: The old TOTP setup (pam_google_authenticator) is not installed or used.

### Samba account
- AC11: It creates `OMVE_SMB_USER` through OMV with shell nologin, groups `OMVE_MEDIA_GROUP`
  only, not in _ssh, sudo or openmediavault-admin; password asked like AC2 (Samba password
  synced by OMV).

### Service accounts
- AC12: For each entry of `OMVE_SERVICES` it creates a private group and a user with that fixed
  UID/GID, shell nologin, no home, locked password, plus the listed extra groups.
- AC13: A service account cannot log in by SSH, web UI or console.
- AC14: An existing account with a different UID/GID stops the script (no silent changes).

### Login banner
- AC15: On interactive SSH login, the admin sees a fastfetch summary split into
  "Hardware" (host, CPU, GPU, RAM, swap, "Discos": Root + every ZFS pool with real usage and health) and "Software" (OMV version,
  OS, kernel, uptime, packages, IP). Not shown in non-interactive sessions (scp, scripts).

### General
- AC16: Re-running changes nothing when everything is already as configured.
- AC17: Every action is logged; secrets never are.

## Out of scope
- Folders, shared folders, ACLs, Samba shares (Block 4, once pools exist).
- Docker daemon (Block 3). 2FA (maybe later, web + SSH together).
- virt-manager from the laptop: needs the libvirt group, which the admin will not have;
  VMs are managed from the OMV web UI (or `sudo virsh` over SSH).

## Open questions
- (Q1 closed: names approved, ID ranges by domain approved.)
- Q2 PENDING: phone and beach-desktop public keys — the user will send them later. Until then
  only the laptop key (~/.ssh/id_ed25519.pub) is installed; AC8 keeps that safe.
