"""VM tests only: run a command on a pty and answer its prompts ("Type X to go on:" -> X, "[y/N]" -> y),
so a destructive change (grow a pool, wipe a disk) can be tested without a person typing.
Usage in the VM, as root:
  python3 -I /root/omve/tests/vm/typed.py /root/omve/omve apply --profile /root/profile"""

import os
import pty
import re
import sys

_buf = b""


def _read(fd: int) -> bytes:
    """Answer a prompt when its text ends the output (pty.spawn prints what this returns)."""
    global _buf
    data = os.read(fd, 4096)
    _buf = (_buf + data)[-400:]
    m = re.search(rb"Type (\S+) to go on: $", _buf)
    if m:
        os.write(fd, m.group(1) + b"\n")
        _buf = b""
    elif re.search(rb"\[y/N\] ?$", _buf):
        os.write(fd, b"y\n")
        _buf = b""
    return data


if __name__ == "__main__":
    sys.exit(os.waitstatus_to_exitcode(pty.spawn(sys.argv[1:], _read)))
