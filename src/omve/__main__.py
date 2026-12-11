"""Entry point of the `omve` launcher: puts src/ on sys.path (python3 -I drops it) and runs the CLI."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from omve.cli import main  # noqa: E402

if __name__ == "__main__":
    main()
