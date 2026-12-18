"""The patch log says which native-lib ABIs the input APK holds, next to the Optimize Libs setting."""

import tempfile
import unittest
import zipfile
from pathlib import Path

from src.config import config
from src.patcher import native_libs_line, strip_libs_line


def _apk(path: Path, *entries: str) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        for name in entries:
            z.writestr(name, b"x")
    return path


class TestNativeLibsLine(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.tmp = Path(self._td.name)

    def test_counts_files_per_abi(self):
        apk = _apk(
            self.tmp / "a.apk",
            "lib/arm64-v8a/a.so", "lib/arm64-v8a/b.so", "lib/x86/a.so", "classes.dex", "lib/readme.txt",
        )
        config.set("OPTIMIZE_LIBS", "on")
        self.assertEqual(
            native_libs_line(apk),
            "arm64-v8a (2 files), x86 (1 files) in input APK; Optimize Libs: on",
        )

    def test_apk_without_libs_and_setting_off(self):
        apk = _apk(self.tmp / "a.apk", "classes.dex")
        config.set("OPTIMIZE_LIBS", "off")
        self.assertEqual(native_libs_line(apk), "none in input APK; Optimize Libs: off")

    def test_missing_or_corrupt_apk_does_not_break_the_log(self):
        config.set("OPTIMIZE_LIBS", "on")
        self.assertEqual(native_libs_line(self.tmp / "gone.apk"), "input APK unreadable; Optimize Libs: on")
        bad = self.tmp / "bad.apk"
        bad.write_bytes(b"not a zip")
        self.assertEqual(native_libs_line(bad), "input APK unreadable; Optimize Libs: on")


class TestStripLibsLine(unittest.TestCase):
    def test_on_names_the_arch_for_mpp(self):
        config.set("CLI_RIPLIB_ANTISPLIT", "on")
        self.assertRegex(strip_libs_line(Path("p.mpp")), r"^on \(.+\)$")

    def test_off_when_switch_off(self):
        config.set("CLI_RIPLIB_ANTISPLIT", "off")
        self.assertEqual(strip_libs_line(Path("p.mpp")), "off")

    def test_non_mpp_is_off_even_with_switch_on(self):
        config.set("CLI_RIPLIB_ANTISPLIT", "on")
        self.assertEqual(strip_libs_line(Path("p.rvp")), "off (only applies to .mpp bundles)")


if __name__ == "__main__":
    unittest.main()
