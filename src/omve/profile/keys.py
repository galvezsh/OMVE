"""SSH public keys of the admin (keys/*.pub): OpenSSH lines or RFC4716 blocks -> OpenSSH lines."""

import base64
import binascii
import re
import struct

from omve.errors import E_PROFILE_VALUE, Problem

TYPES = (
    "ssh-ed25519",
    "ssh-rsa",
    "ecdsa-sha2-nistp256",
    "ecdsa-sha2-nistp384",
    "ecdsa-sha2-nistp521",
    "sk-ssh-ed25519@openssh.com",
    "sk-ecdsa-sha2-nistp256@openssh.com",
)
MIN_RSA_BITS = 2048
ED25519_LEN = 32
COMMENT = re.compile(r"^[\x20-\x7e]{0,200}$")


def _strings(blob: bytes, count: int) -> list[bytes]:
    """The first `count` SSH wire-format strings of a key blob (struct.error if short)."""
    out, pos = [], 0
    for _ in range(count):
        (size,) = struct.unpack(">I", blob[pos : pos + 4])
        if pos + 4 + size > len(blob):
            raise struct.error("truncated")
        out.append(blob[pos + 4 : pos + 4 + size])
        pos += 4 + size
    return out


def check_blob(kind: str, b64: str) -> str | None:
    """Why a key body is not valid for its type, or None."""
    if kind not in TYPES:
        return f"key type {kind!r} not accepted (use ssh-ed25519)"
    try:
        blob = base64.b64decode(b64, validate=True)
        parts = _strings(blob, 3 if kind == "ssh-rsa" else 2 if kind == "ssh-ed25519" else 1)
    except (binascii.Error, struct.error, ValueError):
        return "key body is not valid base64 key data"
    if parts[0].decode(errors="replace") != kind:
        return "key body does not match its type"
    if kind == "ssh-ed25519" and len(parts[1]) != ED25519_LEN:
        return "ed25519 key body has the wrong length"
    if kind == "ssh-rsa":
        bits = int.from_bytes(parts[2], "big").bit_length()
        if bits < MIN_RSA_BITS:
            return f"RSA key has {bits} bits (at least {MIN_RSA_BITS}; better ssh-ed25519)"
    return None


def _rfc4716(file: str, text: str, problems: list[Problem]) -> list[str]:
    """One RFC4716 block -> one OpenSSH line (headers dropped, Comment kept)."""
    lines = [line.strip() for line in text.strip().splitlines()]
    if lines[-1] != "---- END SSH2 PUBLIC KEY ----":
        problems.append(Problem(file, "", E_PROFILE_VALUE, "RFC4716 block without its END line"))
        return []
    body, comment, cont = [], "", False
    for line in lines[1:-1]:
        if cont or ":" in line:
            cont = line.endswith("\\")
            if line.lower().startswith("comment:"):
                comment = line.split(":", 1)[1].strip().strip('"')
            continue
        body.append(line)
    b64 = "".join(body)
    try:
        kind = _strings(base64.b64decode(b64, validate=True), 1)[0].decode()
    except (binascii.Error, struct.error, ValueError, UnicodeDecodeError):
        problems.append(Problem(file, "", E_PROFILE_VALUE, "RFC4716 body is not valid base64 key data"))
        return []
    return _checked(file, "", kind, b64, comment, problems)


def _checked(file: str, where: str, kind: str, b64: str, comment: str, problems: list[Problem]) -> list[str]:
    """[OpenSSH line] when valid, else [] and a problem."""
    why = check_blob(kind, b64)
    if why is None and not COMMENT.match(comment):
        why = "comment has unusual characters"
    if why:
        problems.append(Problem(file, where, E_PROFILE_VALUE, why))
        return []
    return [f"{kind} {b64} {comment}".rstrip()]


def parse(file: str, text: str) -> tuple[list[str], list[Problem]]:
    """Keys of one .pub file as OpenSSH lines; options before the type are refused."""
    problems: list[Problem] = []
    if text.lstrip().startswith("---- BEGIN SSH2 PUBLIC KEY ----"):
        return _rfc4716(file, text, problems), problems
    keys: list[str] = []
    for n, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 2)
        if len(parts) < 2 or parts[0] not in TYPES and not parts[0].startswith(("ssh-", "ecdsa-", "sk-")):
            problems.append(
                Problem(
                    file,
                    f"line {n}",
                    E_PROFILE_VALUE,
                    "not a public key line (type base64 [comment]; no options)",
                )
            )
            continue
        keys += _checked(file, f"line {n}", parts[0], parts[1], parts[2] if len(parts) > 2 else "", problems)
    return keys, problems
