"""PlatformIO unit tests with sanitizers, formatting and static analysis."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from helpers import run

FLAGS = ["-std=c++17", "-fsanitize=address,undefined"]


class Firmware(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/work")
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_platformio_native_unit_test(self):
        (self.dir / "platformio.ini").write_text(
            "[env:native]\nplatform = platformio/native@1.2.1\ntest_framework = unity\n"
            f"build_flags = {' '.join(FLAGS)}\n")
        (self.dir / "test/test_sum").mkdir(parents=True)
        (self.dir / "test/test_sum/main.cpp").write_text(
            "#include <unity.h>\nvoid setUp(){} void tearDown(){}\n"
            "void t(){TEST_ASSERT_EQUAL(4, 2+2);}\n"
            "int main(){UNITY_BEGIN();RUN_TEST(t);return UNITY_END();}\n")
        self.assertIn("1 succeeded", run("pio", "test", "-e", "native", cwd=self.dir))

    def test_sanitizer_reports_a_bug(self):
        src = self.dir / "bug.cpp"
        src.write_text("int main(int c, char**){int* p = new int[2]; int v = p[c + 1]; delete[] p; return v;}\n")
        run("g++", *FLAGS, "-o", str(self.dir / "bug"), str(src))
        p = subprocess.run([str(self.dir / "bug")], capture_output=True, text=True, check=False)
        self.assertIn("heap-buffer-overflow", p.stderr)

    def test_format_and_tidy(self):
        src = self.dir / "a.cpp"
        src.write_text("int* f() { return 0; }\n")
        run("clang-format-19", "--dry-run", "--Werror", "--style=Google", str(src))
        (self.dir / "compile_commands.json").write_text(json.dumps(
            [{"directory": str(self.dir), "file": str(src), "command": f"g++ -c {src}"}]))
        out = subprocess.run(["run-clang-tidy-19", "-quiet", "-checks=-*,modernize-use-nullptr", "-p", str(self.dir)],
                             capture_output=True, text=True, check=False).stdout
        self.assertIn("modernize-use-nullptr", out)

    def test_tool_cache_is_writable(self):
        self.assertEqual(os.environ["PLATFORMIO_CORE_DIR"], "/opt/platformio")
        self.assertTrue(os.access("/opt/platformio", os.W_OK))
        self.assertIsNotNone(shutil.which("pio"))


if __name__ == "__main__":
    unittest.main()
