"""What every image promises to a project."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import run


class Common(unittest.TestCase):
    def test_python_is_the_venv(self):
        self.assertEqual(sys.prefix, "/opt/venv")
        self.assertEqual(sys.version_info[:2], (3, 13))
        run("pip", "check")

    def test_home_and_work_are_writable(self):
        self.assertEqual(Path.home(), Path("/home/tool"))
        cache = Path.home() / ".cache"
        cache.mkdir(exist_ok=True)
        for folder in (Path.home(), cache, Path("/work")):
            with tempfile.TemporaryDirectory(dir=folder):
                pass

    def test_git_accepts_a_repository_with_another_owner(self):
        self.assertIn("*", run("git", "config", "--system", "--get-all", "safe.directory"))

    def test_no_package_lists_left(self):
        self.assertEqual(os.listdir("/var/lib/apt/lists"), [])
