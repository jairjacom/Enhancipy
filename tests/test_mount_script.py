"""Root mount path regression tests (system/mount.sh + installer root branch).

Field report: `su` does not start in the workspace, so the old relative
`apps/<App>/<ver>.apk` paths failed ("Can't open file", "cp: bad ... No such
file"). These tests run the real script from an unrelated cwd against stub
binaries, with the device-only absolute dirs rewritten into a sandbox.
"""

from __future__ import annotations

import os
import shlex
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.installer import AppInstaller

MOUNT = Path(__file__).resolve().parent.parent / "system" / "mount.sh"
# Termux has no /usr/bin/env; a literal shebang makes every stub fail to exec and
# the script silently falls through to the device's real pm/dumpsys.
SHEBANG = f"#!{shutil.which('bash')}\n"
STUBS = {
    "pm": 'case "$1" in\n'
          '  list) [ -e "$SB/installed" ] && echo package:com.test.app ;;\n'
          '  path) echo package:$SB/stock/base.apk ;;\n'
          '  install) echo "pm $*" >> "$SB/pm.log"; [ -f "${@: -1}" ] || exit 1; touch "$SB/installed" ;;\n'
          '  clear) ;;\nesac\n',
    "dumpsys": 'echo "    versionName=1.0"\n',
    "am": "exit 0\n",
    "chcon": "exit 0\n",
    "chown": "exit 0\n",
    "umount": "exit 0\n",
    "mount": 'echo "$*" >> "$SB/mount.log"; echo "x $3 y" >> "$SB/proc_mounts"\n',
}


class TestMountScript(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.sb = self.tmp / "sb"
        bins = self.tmp / "bin"
        bins.mkdir(parents=True)
        for name, body in STUBS.items():
            f = bins / name
            f.write_text(SHEBANG + body)
            f.chmod(f.stat().st_mode | stat.S_IEXEC)
        text = MOUNT.read_text()
        # Device-only absolute dirs -> sandbox.
        for a, b in (("/data/local/tmp", f"{self.sb}/tmp"), ("/data/adb", f"{self.sb}/adb"),
                     ("/storage/emulated/0", f"{self.sb}/sd")):
            text = text.replace(a, b)
        text = text.replace("/proc/mounts", f"{self.sb}/proc_mounts")
        (self.sb / "sd" / "Enhancipy").mkdir(parents=True)
        (self.sb / "tmp").mkdir()
        (self.sb / "adb" / "service.d").mkdir(parents=True)
        (self.sb / "adb" / "post-fs-data.d").mkdir()
        (self.sb / "proc_mounts").write_text("")
        (self.sb / "stock").mkdir()
        (self.sb / "stock" / "base.apk").write_text("stock")
        self.ws = self.tmp / "My Workspace"
        (self.ws / "system").mkdir(parents=True)
        self.script = self.ws / "system" / "mount.sh"
        self.script.write_text(text)
        self.apps = self.ws / "apps" / "Test App"
        self.apps.mkdir(parents=True)
        (self.apps / "1.0.apk").write_text("stock-apk")
        self.patched = self.apps / "1.0-Src One.apk"
        self.patched.write_text("patched")
        self.env = {**os.environ, "SB": str(self.sb), "PATH": f"{bins}:{os.environ['PATH']}"}

    def run_script(self, *extra):
        return subprocess.run(
            ["bash", str(self.script), "com.test.app", "Test App", "1.0", "Src One", *extra],
            cwd=self.tmp, env=self.env, capture_output=True, text=True, timeout=30,
        )

    def log(self):
        return (self.sb / "sd" / "Enhancipy" / "mount_log.txt").read_text()

    def test_mounts_from_unrelated_cwd_with_absolute_args(self):
        r = self.run_script(str(self.ws), str(self.patched))
        self.assertEqual(r.returncode, 0, self.log() + r.stderr)
        self.assertEqual((self.sb / "tmp/enhancipy/com.test.app.apk").read_text(), "patched")
        self.assertIn("Install Successful", self.log())

    def test_workspace_derived_from_script_location_without_args(self):
        r = self.run_script()
        self.assertEqual(r.returncode, 0, self.log() + r.stderr)
        self.assertEqual((self.sb / "tmp/enhancipy/com.test.app.apk").read_text(), "patched")

    def test_stock_install_is_staged_outside_workspace(self):
        self.run_script(str(self.ws), str(self.patched))
        pm_log = (self.sb / "pm.log").read_text()
        self.assertIn("/tmp/enhancipy/stock_com.test.app.apk", pm_log)
        self.assertNotIn(str(self.ws), pm_log)

    def test_failed_stock_install_is_not_logged_as_success(self):
        (self.apps / "1.0.apk").unlink()
        self.run_script(str(self.ws), str(self.patched))
        self.assertNotIn("1.0 installed", self.log())

    def test_stock_apk_override_used_when_not_in_workspace(self):
        """Imported APKs live outside apps/<App>/; Python passes the exact file."""
        (self.apps / "1.0.apk").unlink()
        imported = self.tmp / "Download" / "yt.apk"
        imported.parent.mkdir()
        imported.write_text("imported-stock")
        r = self.run_script(str(self.ws), str(self.patched), str(imported))
        self.assertEqual(r.returncode, 0, self.log() + r.stderr)
        self.assertIn("1.0 installed", self.log())

    def test_missing_stock_but_app_installed_mounts_with_clear_log(self):
        (self.apps / "1.0.apk").unlink()
        (self.sb / "installed").write_text("")
        (self.tmp / "bin" / "dumpsys").write_text(SHEBANG + 'echo "    versionName=2.0"\n')
        r = self.run_script(str(self.ws), str(self.patched))
        self.assertEqual(r.returncode, 0, self.log() + r.stderr)
        self.assertIn("NOT installed (found 2.0)", self.log())
        self.assertIn("Stock APK for Test App 1.0 not found", self.log())
        self.assertNotIn("install failed", self.log())
        self.assertIn("Install Successful", self.log())

    def test_already_installed_same_version_skips_stock_install(self):
        (self.sb / "installed").write_text("")
        self.run_script(str(self.ws), str(self.patched))
        self.assertFalse((self.sb / "pm.log").exists())
        self.assertNotIn("NOT installed", self.log())

    def test_multiline_versionname_does_not_force_reinstall(self):
        """dumpsys prints versionName once per package entry; only the first counts."""
        (self.sb / "installed").write_text("")
        dumpsys = self.tmp / "bin" / "dumpsys"
        dumpsys.write_text(SHEBANG + 'echo "    versionName=1.0"\necho "    versionName=0.9"\n')
        self.run_script(str(self.ws), str(self.patched))
        self.assertNotIn("NOT installed", self.log())

    def test_package_match_is_exact(self):
        """com.test.app must not match com.test.app.music."""
        pm = self.tmp / "bin" / "pm"
        pm.write_text(pm.read_text().replace("echo package:com.test.app ;;", "echo package:com.test.app.music ;;"))
        self.run_script(str(self.ws), str(self.patched))
        self.assertIn("NOT installed", self.log())


class TestInstallerRootBranch(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / "system").mkdir()
        (self.tmp / "system" / "mount.sh").write_text("#!/bin/sh\n")
        self.apk = self.tmp / "apps" / "p.apk"
        self.apk.parent.mkdir()
        self.apk.write_text("x")
        self.installer = AppInstaller(workspace_dir=self.tmp)

    def test_root_passes_quoted_absolute_paths(self):
        with patch("src.installer.run_command", return_value=(0, "", "")) as rc:
            self.installer.install_or_export(
                self.apk, "Test App", "com.test.app", "1.0", "MorpheApp v2.5.0",
                has_root=True, has_rish=False)
        argv = shlex.split(rc.call_args[0][0][-1])
        self.assertEqual(argv[3:5], ["Test App", "1.0"])
        self.assertEqual(argv[5], "MorpheApp v2.5.0")
        self.assertEqual(argv[6], str(self.tmp))
        self.assertEqual(argv[7], str(self.apk.resolve()))

    def test_root_passes_stock_apk_when_it_exists(self):
        stock = self.tmp / "imported.apk"
        stock.write_text("s")
        with patch("src.installer.run_command", return_value=(0, "", "")) as rc:
            self.installer.install_or_export(
                self.apk, "A", "com.test.app", "1.0", "S",
                has_root=True, has_rish=False, stock_apk=stock)
        self.assertEqual(shlex.split(rc.call_args[0][0][-1])[8], str(stock.resolve()))

    def test_root_never_resigns_with_custom_keystore(self):
        with patch("src.installer.config.is_on", side_effect=lambda k: k == "Use_CUSTOM_KEYSTORE"), \
             patch.object(AppInstaller, "sign_with_keystore") as sign, \
             patch.object(AppInstaller, "realign_apk") as realign, \
             patch("src.installer.run_command", return_value=(0, "", "")):
            res = self.installer.install_or_export(
                self.apk, "A", "com.test.app", "1.0", "S", has_root=True, has_rish=False)
        self.assertTrue(res.ok)
        sign.assert_not_called()
        realign.assert_not_called()


if __name__ == "__main__":
    unittest.main()
