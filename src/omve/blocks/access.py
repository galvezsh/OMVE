"""Block access: accounts, lockouts, SSH (key confirmation first) and the login banner
(specs/rebuild/blocks/2-access.md)."""

import re
from collections.abc import Iterator
from pathlib import Path

from omve.blocks.base import source_root, warn_once
from omve.engine.step import Block, Change, Ctx, Step
from omve.errors import E_ADMIN_GROUPS, E_ID_CONFLICT, E_SUDO_NOPASSWD, E_VERIFY, OmveError

MEDIA_GROUP = "omve-media"
MEDIA_GID = 2100
ADMIN_GROUPS = ("users", "sudo", "_ssh", "openmediavault-admin", MEDIA_GROUP)
SMB_GROUPS = ("users", MEDIA_GROUP)
FORBIDDEN_ADMIN_GROUPS = ("docker", "libvirt", "kvm")
NOLOGIN = "/usr/sbin/nologin"
PAM_AUTH = "/etc/pam.d/openmediavault-common-auth"
LOCKOUT_SECONDS = 300
SAMBA_POLICY = (("bad lockout attempt", 3), ("lockout duration", 5), ("reset count minutes", 5))
OMV_DEFAULTS = "/etc/default/openmediavault"
SSHD_BLOCK = (
    '# >>> omve\nOMV_SSHD_X11FORWARDING="no"\nOMV_SSHD_ALLOWGROUPS="_ssh"\n'
    'OMV_SSHD_LOGINGRACETIME="30"\n# <<< omve\n'
)
PILLAR = "/srv/pillar/omv/default.sls"
MIN_PASSWORD = 10
LABELS = {
    "es": (
        "Hardware",
        "Software",
        "Equipo",
        "Memoria",
        "Discos",
        "Sistema",
        "Encendido",
        "Paquetes",
        "en RAM",
    ),
    "pt": ("Hardware", "Software", "Máquina", "Memória", "Discos", "Sistema", "Ligado", "Pacotes", "na RAM"),
    "fr": ("Matériel", "Logiciel", "Machine", "Mémoire", "Disques", "Système", "Allumé", "Paquets", "en RAM"),
    "de": (
        "Hardware",
        "Software",
        "Rechner",
        "Speicher",
        "Laufwerke",
        "System",
        "Laufzeit",
        "Pakete",
        "im RAM",
    ),
    "it": (
        "Hardware",
        "Software",
        "Macchina",
        "Memoria",
        "Dischi",
        "Sistema",
        "Acceso da",
        "Pacchetti",
        "in RAM",
    ),
    "en": ("Hardware", "Software", "Host", "Memory", "Disks", "System", "Uptime", "Packages", "in RAM"),
}
FASTFETCH = "/etc/xdg/fastfetch/config.jsonc"
HOOK = "/etc/profile.d/omve-banner.sh"
BANNER_INFO = "/usr/local/lib/omve/banner-info"
LOGO = "/usr/local/lib/omve/logo.txt"
LANGUAGE_FILE = "/etc/omve/language"
HOOK_TEXT = """# Managed by OMVE: system summary for the admin on interactive SSH logins only.
case "$-" in *i*) ;; *) return 0 2>/dev/null || exit 0 ;; esac
if [ -n "${SSH_TTY:-}" ] && [ "$(id -un)" = "@ADMIN@" ] && command -v fastfetch >/dev/null 2>&1; then
  # fastfetch counts each module as one line, so the multi-line memory/disk lines leave empty
  # lines at the end: keep only one of them.
  fastfetch --pipe false | awk '{ t = $0; gsub(/\\033\\[[0-9;?]*[A-Za-z]|\\r/, "", t)
    if (t == "") { b++; next } for (; b > 0; b--) print ""; print } END { print "" }'
fi
"""


# --- accounts ---------------------------------------------------------------------------------
def app_accounts(ctx: Ctx) -> list:
    """Every service account of the apps (main account first, then extra ones), once each."""
    seen: dict[str, object] = {}
    for app in ctx.profile.apps:
        for acc in (app.account, *app.accounts):
            seen.setdefault(acc.name, acc)
    return list(seen.values())


def slot_conflicts(ctx: Ctx) -> list[str]:
    """Names that exist with another id, or ids owned by another name."""
    u = ctx.sys.users
    srv = ctx.profile.server
    users = [(srv.admin.user, srv.admin.uid), (srv.smb.user, srv.smb.uid)]
    users += [(a.name, a.uid) for a in app_accounts(ctx)]
    groups = [(MEDIA_GROUP, MEDIA_GID)] + [(a.name, a.uid) for a in app_accounts(ctx)]
    bad = []
    for name, uid in users:
        found = u.user(name)
        if found is not None and found.uid != uid:
            bad.append(f"user {name} has uid {found.uid}, the profile says {uid}")
        owner = u.user_by_uid(uid)
        if owner is not None and owner != name:
            bad.append(f"uid {uid} belongs to {owner}, the profile gives it to {name}")
    for name, gid in groups:
        found_gid = u.group_gid(name)
        if found_gid is not None and found_gid != gid:
            bad.append(f"group {name} has gid {found_gid}, the profile says {gid}")
        owner = u.group_by_gid(gid)
        if owner is not None and owner != name:
            bad.append(f"gid {gid} belongs to group {owner}, the profile gives it to {name}")
    return bad


def _media_check(ctx: Ctx) -> Change | None:
    """Pre-check of every id slot, then the media group."""
    bad = slot_conflicts(ctx)
    if bad:
        raise OmveError(
            E_ID_CONFLICT, "; ".join(bad), "rename or renumber in the profile; OMVE changes nothing"
        )
    if ctx.sys.users.group_gid(MEDIA_GROUP) == MEDIA_GID:
        return None
    return Change(f"group {MEDIA_GROUP} ({MEDIA_GID})")


def _media_apply(ctx: Ctx) -> None:
    """Create the media group the OMV way."""
    params = {
        "name": MEDIA_GROUP,
        "gid": MEDIA_GID,
        "comment": "OMVE: media library and downloads",
        "members": [],
    }
    ctx.sys.omv.call("UserMgmt", "setGroup", params)


def service_step(acc) -> Step:
    """A locked service account outside OMV: own group, no home, no shell, extra groups."""

    def check(ctx: Ctx) -> Change | None:
        """Exists exactly so."""
        u = ctx.sys.users
        found = u.user(acc.name)
        if (
            found is not None
            and found.uid == acc.uid
            and found.gid == acc.uid
            and u.group_gid(acc.name) == acc.uid
            and found.shell == NOLOGIN
            and set(acc.groups) <= found.groups
            and u.locked(acc.name)
        ):
            return None
        return Change(f"service account {acc.name} ({acc.uid})")

    def apply(ctx: Ctx) -> None:
        """groupadd/useradd as needed, lock, add groups."""
        u = ctx.sys.users
        if u.group_gid(acc.name) is None:
            u.add_group(acc.name, acc.uid)
        found = u.user(acc.name)
        if found is None:
            u.add_service_user(acc.name, acc.uid, acc.uid)
            found = u.user(acc.name)
        u.lock(acc.name, NOLOGIN)
        for g in acc.groups:
            if found is None or g not in found.groups:
                u.add_to_group(acc.name, g)

    return Step(f"access.service:{acc.name}", f"service account {acc.name}", check, apply, idle=False)


def password(ctx: Ctx, key: str, user: str) -> str:
    """A new account's password: secrets.env, else asked twice on the terminal (≥ 10 chars)."""
    value = ctx.profile.secrets.get(key) or ctx.ui.ask_password(user)
    if len(value) < MIN_PASSWORD:
        raise OmveError(E_VERIFY, f"the password of {user} is shorter than {MIN_PASSWORD} characters")
    return value


def omv_user_step(
    sid: str,
    title: str,
    name: str,
    uid: int,
    shell: str,
    groups: tuple[str, ...],
    comment: str,
    secret_key: str,
    home: bool,
) -> Step:
    """An account OMV manages (admin or Samba user): uid, shell, groups; password only when new."""

    def check(ctx: Ctx) -> Change | None:
        """Exists with uid, shell, groups (and a private 0700 home for the admin)."""
        found = ctx.sys.users.user(name)
        if (
            found is not None
            and found.uid == uid
            and found.shell == shell
            and set(groups) <= found.groups
            and (not home or ctx.sys.users.home_mode(f"/home/{name}") == 0o700)
        ):
            return None
        return Change(f"{title} {name} ({uid})")

    def apply(ctx: Ctx) -> None:
        """UserMgmt.setUser (secret); existing users keep their password and keys."""
        found = ctx.sys.users.user(name)
        if found is None:
            pw, keys, extra = password(ctx, secret_key, name), [], set()
        else:
            current = ctx.sys.omv.call("UserMgmt", "getUser", {"name": name})
            pw, keys = "", list(current.get("sshpubkeys") or [])
            extra = set(found.groups) - {"users"} - {g for g in found.groups if g == name}
        params = {
            "name": name,
            "uid": uid,
            "groups": sorted(set(groups) | extra),
            "shell": shell,
            "password": pw,
            "email": "",
            "comment": comment,
            "disallowusermod": False,
            "sshpubkeys": keys,
        }
        ctx.sys.omv.call("UserMgmt", "setUser", params, secret=True)
        if home:
            ctx.sys.users.make_home(name, f"/home/{name}")

    return Step(sid, f"{title} {name}", check, apply)


def _admin_samba_check(ctx: Ctx) -> Change | None:
    """The admin has no usable Samba account (OMV gives one to every user)."""
    name = ctx.profile.server.admin.user
    return None if ctx.sys.users.samba_disabled(name) else Change(f"turn off Samba for {name}")


def _sudo_check(ctx: Ctx) -> Change | None:
    """No password-less sudo rule anywhere (check only: the owner removes it)."""
    rules = ctx.sys.users.nopasswd_rules()
    if rules:
        raise OmveError(
            E_SUDO_NOPASSWD,
            "password-less sudo rules found: " + "; ".join(rules),
            "remove the NOPASSWD rules (visudo), then run again",
        )
    return None


def _admin_groups_check(ctx: Ctx) -> Change | None:
    """The admin is not in groups that equal root (check only)."""
    found = ctx.sys.users.user(ctx.profile.server.admin.user)
    bad = sorted(set(FORBIDDEN_ADMIN_GROUPS) & set(found.groups)) if found else []
    if bad:
        raise OmveError(
            E_ADMIN_GROUPS,
            f"the admin is in {', '.join(bad)} (as good as root)",
            f"gpasswd -d {found.name} <group> for each, then run again",
        )
    return None


def _never(ctx: Ctx) -> None:
    """Check-only steps never apply."""
    raise AssertionError("check-only step")


# --- lockouts ---------------------------------------------------------------------------------
def _pam_wanted(text: str) -> str:
    """OMV's web login lockout file with 3 tries and 5-minute lockouts on the pam_faillock lines."""
    out = []
    for ln in text.splitlines(keepends=True):
        if "pam_faillock.so" in ln and not ln.lstrip().startswith("#"):
            ln = re.sub(r"\bdeny=\d+", "deny=3", ln)
            ln = re.sub(r"\bunlock_time=\d+", f"unlock_time={LOCKOUT_SECONDS}", ln)
            ln = re.sub(r"\bfail_interval=\d+", f"fail_interval={LOCKOUT_SECONDS}", ln)
        out.append(ln)
    return "".join(out)


def _pam_check(ctx: Ctx) -> Change | None:
    """Web lockout values as wanted (missing file or no pam_faillock: warning only)."""
    text = ctx.sys.files.read_text(PAM_AUTH)
    if text is None or "pam_faillock.so" not in text:
        warn_once(ctx, f"no pam_faillock in {PAM_AUTH}: web login lockout unchanged")
        return None
    return None if _pam_wanted(text) == text else Change("web login: 3 tries, then 5 minutes locked")


def _pam_apply(ctx: Ctx) -> None:
    """Rewrite only those values."""
    ctx.sys.files.write_if_changed(PAM_AUTH, _pam_wanted(ctx.sys.files.read_text(PAM_AUTH) or ""))


def _smb_lockout_check(ctx: Ctx) -> Change | None:
    """Samba account policy: 3 tries, 5 minutes."""
    values = [ctx.sys.users.samba_policy(p) for p, _ in SAMBA_POLICY]
    if any(v is None for v in values):
        warn_once(ctx, "Samba is not installed: no Samba lockout")
        return None
    if values == [v for _, v in SAMBA_POLICY]:
        return None
    return Change("Samba login: 3 tries, then 5 minutes locked")


def _smb_lockout_apply(ctx: Ctx) -> None:
    """pdbedit -P ... -C ... for each value."""
    for p, v in SAMBA_POLICY:
        if ctx.sys.users.samba_policy(p) != v:
            ctx.sys.users.set_samba_policy(p, v)


# --- SSH --------------------------------------------------------------------------------------
def _defaults_wanted(text: str) -> str:
    """/etc/default/openmediavault with OMVE's sshd block (kept where it is when right, else appended;
    plugins may append their own lines after it)."""
    if len(re.findall(r"# >>> omve\n", text)) == 1 and SSHD_BLOCK in text:
        return text
    text = re.sub(r"# >>> omve\n.*?# <<< omve\n?", "", text, flags=re.DOTALL)
    return text.rstrip("\n") + ("\n" if text.strip() else "") + SSHD_BLOCK


def _defaults_check(ctx: Ctx) -> Change | None:
    """sshd extra values in OMV's defaults and rendered into the pillar."""
    text = ctx.sys.files.read_text(OMV_DEFAULTS) or ""
    pillar = ctx.sys.files.read_text(PILLAR) or ""
    if _defaults_wanted(text) == text and re.search(r"^ *SSHD_X11FORWARDING: '?no'?$", pillar, re.MULTILINE):
        return None
    return Change("sshd: no X11, only group _ssh, 30 s to log in")


def _defaults_apply(ctx: Ctx) -> None:
    """Write the block, render the pillar (omv-salt stage run prepare)."""
    text = ctx.sys.files.read_text(OMV_DEFAULTS) or ""
    ctx.sys.files.write_if_changed(OMV_DEFAULTS, _defaults_wanted(text))
    ctx.sys.omv.stage_prepare()


def key_body(key: str) -> str:
    """The base64 body of an OpenSSH line or an RFC4716 block."""
    if key.lstrip().startswith("---- BEGIN SSH2 PUBLIC KEY ----"):
        lines = [ln.strip() for ln in key.strip().splitlines()[1:-1]]
        body, cont = [], False
        for ln in lines:
            if cont or ":" in ln:  # header lines (Comment: ..., continued with a backslash)
                cont = ln.endswith("\\")
                continue
            body.append(ln)
        return "".join(body)
    parts = key.split()
    return parts[1] if len(parts) > 1 else ""


def admin_user(ctx: Ctx) -> dict:
    """The admin as OMV stores it."""
    return ctx.sys.omv.call("UserMgmt", "getUser", {"name": ctx.profile.server.admin.user})


def _missing_keys(ctx: Ctx) -> list[str]:
    """Profile keys the admin does not have yet in OMV."""
    if ctx.sys.users.user(ctx.profile.server.admin.user) is None:
        return list(ctx.profile.keys)
    have = {key_body(k) for k in admin_user(ctx).get("sshpubkeys") or []}
    return [k for k in ctx.profile.keys if key_body(k) not in have]


def _keys_check(ctx: Ctx) -> Change | None:
    """Every key of keys/ is in the admin's OMV keys."""
    missing = _missing_keys(ctx)
    return Change(f"add {len(missing)} SSH key(s) to the admin") if missing else None


def _keys_apply(ctx: Ctx) -> None:
    """Merge (keys added in the web UI stay), store with every user field, apply."""
    current = admin_user(ctx)
    keys = list(current.get("sshpubkeys") or []) + _missing_keys(ctx)
    params = {
        "name": current["name"],
        "uid": current["uid"],
        "groups": current.get("groups") or [],
        "shell": current.get("shell") or "/bin/bash",
        "password": "",
        "email": current.get("email") or "",
        "comment": current.get("comment") or "",
        "disallowusermod": bool(current.get("disallowusermod")),
        "sshpubkeys": keys,
    }
    ctx.sys.omv.call("UserMgmt", "setUser", params, secret=True)
    ctx.sys.omv.apply_changes()


def confirm_keys(ctx: Ctx) -> None:
    """Anti-lockout: passwords stay on until the owner says key login works."""
    if ctx.state.ssh_keys_confirmed or ctx.flags.plan:
        return
    admin = ctx.profile.server.admin.user
    if not (admin_user(ctx).get("sshpubkeys") or []):
        ctx.ui.warn("the admin has no SSH key: passwords stay on; add keys to keys/ and run again")
        return
    if ctx.flags.confirm_ssh_keys:
        ctx.state.confirm_ssh_keys()
        return
    ctx.ui.info(f"From another terminal, log in with your key: ssh {admin}@{ctx.sys.users.first_ip()}")
    if ctx.ui.ask("Did you log in with the key? (no = passwords stay on for now)", allow_yes=False):
        ctx.state.confirm_ssh_keys()
    else:
        ctx.ui.warn("SSH passwords stay on; run `omve apply` again after testing the key")


def ssh_wanted(ctx: Ctx) -> dict:
    """OMV's SSH settings wanted (passwords off only after the key was confirmed)."""
    confirmed = ctx.state.ssh_keys_confirmed
    extra = "MaxAuthTries 3" + ("\nAuthenticationMethods publickey" if confirmed else "")
    return {
        "enable": True,
        "port": ctx.profile.server.ssh.port,
        "passwordauthentication": not confirmed,
        "pubkeyauthentication": True,
        "permitrootlogin": False,
        "tcpforwarding": False,
        "compression": False,
        "extraoptions": extra,
    }


def _ssh_check(ctx: Ctx) -> Change | None:
    """SSH.get has every wanted value."""
    current = ctx.sys.omv.call("SSH", "get") or {}
    want = ssh_wanted(ctx)
    if all(current.get(k) == v for k, v in want.items()):
        return None
    return Change(
        "SSH: keys"
        + (" only" if not want["passwordauthentication"] else " + passwords")
        + f", port {want['port']}, no root, 3 tries"
    )


def _ssh_apply(ctx: Ctx) -> None:
    """SSH.set, apply, sshd -t."""
    ctx.sys.omv.call("SSH", "set", ssh_wanted(ctx))
    ctx.sys.omv.apply_changes()
    ctx.sys.users.sshd_test()


def _ssh_verify(ctx: Ctx) -> None:
    """sshd's effective values for the admin."""
    want = {
        "permitrootlogin": "no",
        "allowgroups": "_ssh",
        "x11forwarding": "no",
        "allowtcpforwarding": "no",
        "maxauthtries": "3",
    }
    if ctx.state.ssh_keys_confirmed:
        want["passwordauthentication"] = "no"
    got = ctx.sys.users.sshd_effective(ctx.profile.server.admin.user)
    wrong = {k: got.get(k) for k, v in want.items() if got.get(k) != v}
    if wrong:
        raise OmveError(E_VERIFY, f"sshd effective values differ: {wrong}")
    if ctx.sys.apt.installed("libpam-google-authenticator"):
        warn_once(
            ctx, "libpam-google-authenticator is installed: OMVE does not use it (check /etc/pam.d/sshd)"
        )


# --- banner -----------------------------------------------------------------------------------
def language(ctx: Ctx) -> str:
    """Banner language: the profile's, or the server's locale with auto (unknown -> en)."""
    lang = ctx.profile.server.language
    if lang == "auto":
        text = ctx.sys.files.read_text("/etc/default/locale") or ""
        m = re.search(r"^LANG=[\"']?([a-z]{2})", text, re.MULTILINE)
        lang = m.group(1) if m else "en"
    return lang if lang in LABELS else "en"


def fastfetch_config(template: str, lang: str) -> str:
    """The fastfetch config in one language: keys padded to 9, section rules 44 wide."""
    w = LABELS[lang]

    def rule(title: str) -> str:
        """── Title ─────…"""
        return f"── {title} ".ljust(44, "─")

    out = template.replace("@HW@", rule(w[0])).replace("@SW@", rule(w[1]))
    for tok, word in zip(("HOST", "MEM", "DISKS", "SYS", "UP", "PKG"), w[2:8], strict=True):
        out = out.replace(f"@{tok}@", word.ljust(9))
    return out.replace("@RAM@", w[8])


def banner_files(ctx: Ctx) -> list[tuple[str, str, int]]:
    """(path, content, mode) of every banner file."""
    src = source_root() / "files" / "banner"
    lang = language(ctx)
    return [
        (FASTFETCH, fastfetch_config((src / "fastfetch.jsonc.in").read_text(encoding="utf-8"), lang), 0o644),
        (HOOK, HOOK_TEXT.replace("@ADMIN@", ctx.profile.server.admin.user), 0o644),
        (BANNER_INFO, (src / "banner-info").read_text(encoding="utf-8"), 0o755),
        (LOGO, (src / "logo.txt").read_text(encoding="utf-8"), 0o644),
        (LANGUAGE_FILE, lang + "\n", 0o644),
    ]


def _banner_check(ctx: Ctx) -> Change | None:
    """Every banner file as wanted."""
    f = ctx.sys.files
    if all(f.read_text(p) == text for p, text, _ in banner_files(ctx)):
        return None
    return Change(f"login banner (language {language(ctx)})")


def _banner_apply(ctx: Ctx) -> None:
    """Write them."""
    for path, text, mode in banner_files(ctx):
        ctx.sys.files.ensure_dir(str(Path(path).parent))
        ctx.sys.files.write_if_changed(path, text, mode=mode)


def steps(ctx: Ctx) -> Iterator[Step]:
    """Accounts, lockouts, SSH (keys confirmed before passwords go off), banner."""
    srv = ctx.profile.server
    yield Step("access.media-group", f"group {MEDIA_GROUP}", _media_check, _media_apply)
    for acc in app_accounts(ctx):
        yield service_step(acc)
    yield omv_user_step(
        "access.admin",
        "administrator",
        srv.admin.user,
        srv.admin.uid,
        "/bin/bash",
        ADMIN_GROUPS,
        "OMVE administrator",
        "ADMIN_PASSWORD",
        home=True,
    )
    yield Step(
        "access.admin-no-samba",
        "no Samba for the admin",
        _admin_samba_check,
        lambda c: c.sys.users.samba_disable(c.profile.server.admin.user),
        idle=False,
    )
    yield Step("access.sudo-policy", "sudo always asks for a password", _sudo_check, _never, idle=False)
    yield Step(
        "access.admin-groups", "admin not in docker/libvirt/kvm", _admin_groups_check, _never, idle=False
    )
    yield omv_user_step(
        "access.smb-user",
        "Samba user",
        srv.smb.user,
        srv.smb.uid,
        NOLOGIN,
        SMB_GROUPS,
        "OMVE Samba only",
        "SMB_PASSWORD",
        home=False,
    )
    yield Step(
        "access.apply",
        "OMV changes applied",
        lambda c: Change("apply OMV's pending changes") if c.sys.omv.is_dirty() else None,
        lambda c: c.sys.omv.apply_changes(),
    )
    yield Step(
        "access.web-admin-locked",
        "OMV's built-in admin locked",
        lambda c: None if c.sys.users.locked("admin") else Change("lock OMV's built-in admin account"),
        lambda c: c.sys.users.lock("admin"),
        idle=False,
    )
    yield Step("access.web-lockout", "web login lockout", _pam_check, _pam_apply, idle=False)
    yield Step(
        "access.smb-lockout", "Samba login lockout", _smb_lockout_check, _smb_lockout_apply, idle=False
    )
    yield Step("access.sshd-defaults", "sshd extra settings", _defaults_check, _defaults_apply)
    yield Step("access.admin-keys", "admin SSH keys", _keys_check, _keys_apply)
    confirm_keys(ctx)
    yield Step("access.ssh", "SSH settings", _ssh_check, _ssh_apply, verify=_ssh_verify)
    yield Step("access.banner", "login banner", _banner_check, _banner_apply, idle=False)


BLOCK = Block("access", "Access: accounts and SSH", steps)
