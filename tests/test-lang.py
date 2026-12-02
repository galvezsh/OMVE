#!/usr/bin/env python3
"""Check SpyTower's language files: same keys as en.json, same {placeholders}, and every key the
page (omve.js, index.html) and the RPC (omve.inc) and scripts ask for exists. Run: tests/test-lang.py"""
import json
import re
import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent / "plugin" / "openmediavault-omve"
WWW = PLUGIN / "usr" / "share" / "openmediavault-omve" / "www"
fail = False
en = json.loads((WWW / "lang" / "en.json").read_text())
holes = lambda s: set(re.findall(r"\{\w+\}", s))
for f in sorted((WWW / "lang").glob("*.json")):
    d = json.loads(f.read_text())
    missing, extra = set(en) - set(d), set(d) - set(en)
    wrong = [k for k in en if k in d and holes(en[k]) != holes(d[k])]
    ok = not (missing or extra or wrong)
    fail |= not ok
    print(("ok  " if ok else "FAIL"), f.name, *(x for x in (missing and f"missing {sorted(missing)}",
          extra and f"extra {sorted(extra)}", wrong and f"placeholders {wrong}") if x))
used = set()
# Keys built in parts (t("s_" + level), t("z_" + state)) are left out: they end with "_".
used |= {k for k in re.findall(r'\bt\("([a-z_]+)"', (WWW / "omve.js").read_text()) if not k.endswith("_")}
used |= set(re.findall(r'data-i18n(?:-title)?="([a-z_]+)"', (WWW / "index.html").read_text()))
used |= set(re.findall(r'\$this->t\("([a-z_]+)"', (PLUGIN / "usr/share/openmediavault/engined/rpc/omve.inc").read_text()))
for script in ("omve-alert", "omve-update"):
    used |= set(re.findall(r"(?:\$\(t|^\s+t) ([a-z]+_[a-z_]+)", (PLUGIN / "usr/sbin" / script).read_text(), re.M))
unknown = sorted(k for k in used if k not in en)
print("ok   keys used by the code" if not unknown else f"FAIL keys used but not defined: {unknown}")
sys.exit(1 if fail or unknown else 0)
