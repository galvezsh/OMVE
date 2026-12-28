"""Smoke test: the package imports and carries a semantic version."""

import re
import unittest
from pathlib import Path

import omve


class PackageTest(unittest.TestCase):
    """The package itself."""

    def test_version_is_semver(self) -> None:
        """VERSION is X.Y.Z, the same as in pyproject.toml."""
        self.assertRegex(omve.VERSION, re.compile(r"^\d+\.\d+\.\d+$"))
        project = (Path(__file__).parents[2] / "pyproject.toml").read_text()
        self.assertIn(f'version = "{omve.VERSION}"', project)


if __name__ == "__main__":
    unittest.main()
