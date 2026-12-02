#!/usr/bin/env python3
"""Render the OMVE and SpyTower logo SVGs (assets/logo) to PNG; copy SpyTower's page icons into the plugin.

Uses librsvg through GdkPixbuf (already on a GNOME desktop), no extra packages.
Run from anywhere: tools/render-logo.py
"""
import shutil
from pathlib import Path

import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
LOGO = ROOT / "assets" / "logo"
WWW = ROOT / "plugin" / "openmediavault-omve" / "usr" / "share" / "openmediavault-omve" / "www"

# (source svg, png name, width, height)
RENDERS = [
    ("omve.svg", "omve-512.png", 512, 512),
    ("omve.svg", "omve-192.png", 192, 192),
    ("omve-banner.svg", "omve-banner.png", 1120, 240),
    ("omve-banner-dark.svg", "omve-banner-dark.png", 1120, 240),
    ("spytower.svg", "spytower-512.png", 512, 512),
    ("spytower.svg", "spytower-192.png", 192, 192),
    ("favicon.svg", "favicon-32.png", 32, 32),
    ("spytower-banner.svg", "spytower-banner.png", 990, 240),
    ("spytower-banner-dark.svg", "spytower-banner-dark.png", 990, 240),
]
# Files the SpyTower page serves (header mark, favicons, touch icon).
TO_WWW = ["spytower.svg", "favicon.svg", "favicon-32.png", "spytower-192.png"]


def render(svg: str, png: str, width: int, height: int) -> None:
    """Render one SVG to a PNG of the given size."""
    pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(LOGO / svg), width, height, True)
    pix.savev(str(LOGO / png), "png", [], [])


def main() -> None:
    """Render every PNG, then copy the page's files into the plugin."""
    for svg, png, w, h in RENDERS:
        render(svg, png, w, h)
        print(f"{png} ({w}x{h})")
    for name in TO_WWW:
        shutil.copy2(LOGO / name, WWW / name)
    print(f"Copied to {WWW.relative_to(ROOT)}: {', '.join(TO_WWW)}")


if __name__ == "__main__":
    main()
