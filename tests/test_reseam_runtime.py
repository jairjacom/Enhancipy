"""The Reseam runtime: fetch pinned artifacts, compile the launcher, report health.

Seam 2: the real Python integration against stub ``java``/``javac`` scripts and
a fake artifact server, so no engine, network or JDK is needed. The real engine
is covered by the on-device check.
"""
from __future__ import annotations

import hashlib
import io
import os
import shutil
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path
from typing import Dict
from unittest import mock

from src import reseam, reseam_runtime
from src.reseam_runtime import LauncherExit, ReseamRuntime, parse_java_version

BASH = shutil.which("bash")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def make_aar() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("classes.jar", b"classes")
        z.writestr("jni/arm64-v8a/libreseam-sdk-native.so", b"\x7fELF-arm64")
        z.writestr("jni/x86_64/libreseam-sdk-native.so", b"\x7fELF-x86")
    return buf.getvalue()


FILES: Dict[str, bytes] = {
    "https://repo.example/app/reseam/sdk/1.0.0/sdk-1.0.0.aar": make_aar(),
    "https://repo.example/app/reseam/patch/1.0.0/patch-1.0.0.jar": b"patch-sdk",
    "https://central.example/org/kotlin/stdlib/2.0.0/stdlib-2.0.0.jar": b"stdlib",
}


def make_pin(files=None, **over) -> Dict:
    pin = {
        "engine": "1.0.0",
        "min_java": 17,
        "artifacts": {
            "sdk": {"coordinates": "app.reseam:sdk:1.0.0", "type": "aar", "repository": "https://repo.example"},
            "patch_sdk": {"coordinates": "app.reseam:patch:1.0.0", "type": "jar", "repository": "https://repo.example"},
            "kotlin_stdlib": {"coordinates": "org.kotlin:stdlib:2.0.0", "type": "jar", "repository": "https://central.example"},
        },
    }
    for art in pin["artifacts"].values():
        art["sha256"] = sha((files or FILES)[reseam_runtime.artifact_url(art)])
    pin.update(over)
    return pin


JAVA_STUB = """#!{bash}
echo "stub-java $*" >> "$STUB_LOG"
case "$1" in
  -version) echo 'openjdk version "'"${{STUB_JAVA_VERSION:-17.0.21.1}}"'" 2026-11-17' >&2; exit 0;;
esac
if [ -n "$STUB_LAUNCHER_FILE" ]; then
  while IFS= read -r line || [ -n "$line" ]; do printf '%s\n' "$line"; done < "$STUB_LAUNCHER_FILE"
elif [ -n "$STUB_LAUNCHER_JSON" ]; then echo "$STUB_LAUNCHER_JSON"; else echo '{{"ok":true,"message":"engine self-test passed"}}'; fi
if [ -n "$STUB_WRITE_OUT" ]; then : > "$STUB_WRITE_OUT"; fi
exit "${{STUB_LAUNCHER_EXIT:-0}}"
"""

JAVAC_STUB = """#!{bash}
echo "stub-javac $*" >> "$STUB_LOG"
if [ "$1" = "-version" ]; then echo "javac ${{STUB_JAVAC_VERSION:-17.0.21.1}}"; exit 0; fi
while [ $# -gt 0 ]; do [ "$1" = "-d" ] && out="$2"; shift; done
mkdir -p "$out" && echo compiled > "$out/Main.class"
"""


class RuntimeCase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.td = Path(self._td.name)
        self.bin = self.td / "bin"
        self.bin.mkdir()
        self.log = self.td / "stub.log"
        self.log.write_text("")
        self.fetched = []
        self.install_tool("java", JAVA_STUB)
        self.install_tool("javac", JAVAC_STUB)
        # Only the stubs and mkdir: the machine's real java/javac must not be reachable.
        tools = self.td / "tools"
        tools.mkdir()
        (tools / "mkdir").symlink_to(shutil.which("mkdir"))
        env = mock.patch.dict(
            os.environ,
            {"PATH": f"{self.bin}{os.pathsep}{tools}", "STUB_LOG": str(self.log)},
        )
        env.start()
        self.addCleanup(env.stop)
        for k in ("STUB_JAVA_VERSION", "STUB_JAVAC_VERSION", "STUB_LAUNCHER_JSON", "STUB_LAUNCHER_EXIT",
                  "STUB_LAUNCHER_FILE", "STUB_WRITE_OUT"):
            os.environ.pop(k, None)
        self.files = dict(FILES)
        self.rt = self.runtime()

    def install_tool(self, name: str, template: str):
        path = self.bin / name
        path.write_text(template.format(bash=BASH))
        path.chmod(path.stat().st_mode | stat.S_IXUSR)

    def fetch(self, url, dest, progress):
        self.fetched.append(url)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(self.files[url])
        return True

    def runtime(self, **kw) -> ReseamRuntime:
        return ReseamRuntime(self.td / "ws", pin=kw.pop("pin", make_pin(self.files)), fetch=self.fetch, machine="aarch64")

    def calls(self, tool: str):
        return [l for l in self.log.read_text().splitlines() if l.startswith(f"stub-{tool} ") and " -version" not in l]

    def leftovers(self):
        root = self.td / "ws" / "reseam_runtime"
        return [p.name for p in root.iterdir() if p.name.startswith(".tmp")] if root.exists() else []


class TestFirstAndSecondRun(RuntimeCase):
    def test_fresh_cache_downloads_verifies_compiles_and_passes(self):
        report = self.rt.health()
        self.assertTrue(report.ok, report.summary())
        self.assertEqual(len(self.fetched), 3)
        self.assertEqual(len(self.calls("javac")), 1)
        self.assertIn("--release 17", self.calls("javac")[0])
        self.assertEqual([c.name for c in report.checks], ["Java", "javac", "Engine 1.0.0", "Launcher", "Self-test"])

    def test_second_run_reuses_the_cache_and_does_not_recompile(self):
        self.rt.health()
        self.fetched.clear()
        again = self.runtime().health()
        self.assertTrue(again.ok, again.summary())
        self.assertEqual(self.fetched, [])
        self.assertEqual(len(self.calls("javac")), 1)
        self.assertIn("cached", again.checks[3].detail)

    def test_both_library_names_resolve_to_one_file(self):
        self.rt.health()
        lib = self.rt.engine_dir / "lib"
        first, second = (lib / n for n in reseam_runtime.LIB_NAMES)
        self.assertTrue(first.samefile(second))
        self.assertEqual(first.read_bytes(), b"\x7fELF-arm64")  # the device ABI's library, not x86

    def test_changed_launcher_source_recompiles_and_drops_the_old_build(self):
        self.rt.health()
        src = self.td / "java"
        (src / "p").mkdir(parents=True)
        (src / "p" / "Main.java").write_text("class Main {}")
        with mock.patch.object(reseam_runtime, "LAUNCHER_SRC", src):
            self.runtime().health()
            (src / "p" / "Main.java").write_text("class Main { int x; }")
            self.runtime().health()
        builds = [p.name for p in self.rt.engine_dir.glob("launcher-*")]
        self.assertEqual(len(builds), 1)
        self.assertEqual(len(self.calls("javac")), 3)

    def test_changed_pin_hash_for_the_same_engine_fetches_again(self):
        self.rt.health()
        self.files["https://repo.example/app/reseam/patch/1.0.0/patch-1.0.0.jar"] = b"patch-sdk-rebuilt"
        self.fetched.clear()
        self.assertTrue(self.runtime(pin=make_pin(self.files)).health().ok)
        self.assertEqual(len(self.fetched), 3)


class TestCacheHygiene(RuntimeCase):
    def test_install_clears_killed_run_leftovers_and_old_engine_versions(self):
        root = self.td / "ws" / "reseam_runtime"
        (root / ".tmp-1.0.0-dead").mkdir(parents=True)
        (root / "0.9.0").mkdir()
        self.assertTrue(self.rt.health().ok)
        self.assertEqual(sorted(p.name for p in root.iterdir()), [".lock", "1.0.0"])

    def test_disk_error_is_reported_not_raised(self):
        with mock.patch.object(reseam_runtime.shutil, "move", side_effect=OSError(28, "No space left on device")):
            report = self.rt.health()
        self.assertFalse(report.ok)
        self.assertIn("No space left", report.checks[-1].detail)
        self.assertEqual(self.leftovers(), [])


class TestBadArtifacts(RuntimeCase):
    def test_wrong_hash_fails_clearly_and_leaves_no_half_installed_cache(self):
        self.files["https://central.example/org/kotlin/stdlib/2.0.0/stdlib-2.0.0.jar"] = b"tampered"
        report = self.rt.health()
        self.assertFalse(report.ok)
        failed = report.checks[-1]
        self.assertEqual(failed.name, "Engine 1.0.0")
        self.assertIn("stdlib-2.0.0.jar", failed.detail)
        self.assertIn("checksum", failed.detail)
        self.assertFalse(self.rt.engine_dir.exists())
        self.assertEqual(self.leftovers(), [])
        self.assertEqual(self.calls("javac"), [])

    def test_download_failure_leaves_nothing_behind(self):
        with mock.patch.object(self, "fetch", return_value=False):
            report = ReseamRuntime(self.td / "ws", pin=make_pin(), fetch=self.fetch, machine="aarch64").health()
        self.assertFalse(report.ok)
        self.assertIn("network", report.checks[-1].detail)
        self.assertFalse(self.rt.engine_dir.exists())
        self.assertEqual(self.leftovers(), [])

    def test_device_without_a_library_for_its_cpu_is_named(self):
        rt = ReseamRuntime(self.td / "ws", pin=make_pin(), fetch=self.fetch, machine="riscv64")
        self.assertIn("riscv64", rt.health().checks[-1].detail)


class TestJavaTools(RuntimeCase):
    def test_missing_javac_names_javac_and_downloads_nothing(self):
        (self.bin / "javac").unlink()
        report = self.rt.health()
        self.assertFalse(report.ok)
        self.assertEqual(report.checks[-1].name, "javac")
        self.assertIn("javac was not found", report.checks[-1].detail)
        self.assertEqual(self.fetched, [])

    def test_missing_java_names_java(self):
        (self.bin / "java").unlink()
        failed = self.rt.health().checks[-1]
        self.assertEqual(failed.name, "java")
        self.assertIn("java was not found", failed.detail)

    def test_java_below_17_names_the_tool_and_the_needed_version(self):
        os.environ["STUB_JAVA_VERSION"] = "11.0.2"
        failed = self.rt.health().checks[-1]
        self.assertIn("java 11 is too old", failed.detail)
        self.assertIn("17", failed.detail)
        self.assertEqual(self.fetched, [])

    def test_old_javac_is_refused_too(self):
        os.environ["STUB_JAVAC_VERSION"] = "1.8.0_302"
        failed = self.rt.health().checks[-1]
        self.assertIn("javac 8 is too old", failed.detail)

    def test_unreadable_version_is_filed_under_the_tool(self):
        self.install_tool("javac", "#!{bash}\necho garbage\n")
        failed = self.rt.health().checks[-1]
        self.assertEqual(failed.name, "javac")
        self.assertIn("Could not read the version of javac", failed.detail)

    def test_version_parsing(self):
        self.assertEqual(parse_java_version('openjdk version "25.0.5" 2026-10-20'), (25, "25.0.5"))
        self.assertEqual(parse_java_version('java version "1.8.0_302"'), (8, "1.8.0_302"))
        self.assertEqual(parse_java_version("javac 17.0.21.1"), (17, "17.0.21.1"))
        self.assertIsNone(parse_java_version("nothing"))


class TestLauncherContract(RuntimeCase):
    def test_every_failure_exit_code_is_reported_with_the_launcher_message(self):
        for code in (c for c in LauncherExit if c != LauncherExit.SUCCESS):
            with self.subTest(code=code.name):
                os.environ["STUB_LAUNCHER_EXIT"] = str(int(code))
                os.environ["STUB_LAUNCHER_JSON"] = '{"ok":false,"message":"boom"}'
                check = self.runtime().health().checks[-1]
                self.assertEqual((check.name, check.ok), ("Self-test", False))
                self.assertIn("boom", check.detail)
                self.assertNotIn("exit code", check.detail)  # a known code gets its meaning, not a number

    def test_unknown_exit_code_and_unreadable_output_still_fail_cleanly(self):
        os.environ["STUB_LAUNCHER_EXIT"] = "77"
        os.environ["STUB_LAUNCHER_JSON"] = "not json"
        check = self.runtime().health().checks[-1]
        self.assertFalse(check.ok)
        self.assertIn("exit code 77", check.detail)

    def test_launcher_gets_the_library_path_classpath_and_health_command(self):
        self.rt.health()
        run = [l for l in self.calls("java") if l.endswith("Main health")][0]
        self.assertIn(f"-Djava.library.path={self.rt.engine_dir / 'lib'}", run)
        for jar in ("sdk-classes.jar", "patch-sdk.jar", "kotlin-stdlib.jar"):
            self.assertIn(jar, run)
        self.assertIn("app.enhancipy.launcher.Main health", run)


class TestRepoPinAndLauncher(unittest.TestCase):
    def test_shipped_pin_urls_point_at_the_registries_and_carry_hashes(self):
        pin = reseam.load_pin()
        urls = {k: reseam_runtime.artifact_url(a) for k, a in pin["artifacts"].items()}
        self.assertTrue(urls["sdk"].endswith("/app/reseam/reseam-sdk-android/1.4.1/reseam-sdk-android-1.4.1.aar"))
        self.assertTrue(urls["kotlin_stdlib"].startswith("https://repo1.maven.org/maven2/org/jetbrains/kotlin/"))
        self.assertTrue(all(len(a["sha256"]) == 64 for a in pin["artifacts"].values()))

    def test_launcher_ships_licence_notice_and_no_binaries(self):
        launcher = Path(reseam_runtime.LAUNCHER_SRC).parent
        self.assertIn("GNU AFFERO GENERAL PUBLIC LICENSE", (launcher / "LICENSE").read_text())
        notice = (launcher / "NOTICE").read_text()
        self.assertIn("Copyright (C) 2026 Reseam contributors", notice)
        self.assertIn("NOT Reseam", notice)
        binaries = [p for p in launcher.rglob("*") if p.is_file() and p.suffix in {".jar", ".so", ".aar", ".class", ".dex"}]
        self.assertEqual(binaries, [])
        for src in reseam_runtime.LAUNCHER_SRC.rglob("*.java"):
            self.assertIn("GNU Affero General Public License", src.read_text())

    def test_launcher_exit_codes_match_the_python_enum(self):
        import re

        main = (reseam_runtime.LAUNCHER_SRC / "app/enhancipy/launcher/Main.java").read_text()
        java = {k: int(v) for k, v in re.findall(r"static final int (\w+)\s*=\s*(\d+);", main)}
        py = {("OK" if c.name == "SUCCESS" else c.name): int(c) for c in LauncherExit}
        self.assertEqual(java, py)


if __name__ == "__main__":
    unittest.main()
