"""Smoke test: the package imports and carries a semantic version."""

import re
import unittest

import omve


class PackageTest(unittest.TestCase):
    """The package itself."""

    def test_version_is_semver(self) -> None:
        """VERSION is X.Y.Z."""
        self.assertRegex(omve.VERSION, re.compile(r"^\d+\.\d+\.\d+$"))


if __name__ == "__main__":
    unittest.main()
