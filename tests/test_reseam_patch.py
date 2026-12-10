"""Patching with a Reseam bundle through the launcher.

Seam 2: the real Python flow against a stub ``java`` that replays scripted
launcher output, so the arguments Python sends and the way it reads events and
exit codes are checked without an engine.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import List, Tuple

from src import reseam_patch
from src.reseam_patch import PatchJob
from src.reseam_runtime import LauncherExit

from test_reseam_runtime import RuntimeCase

KEY = "ab" * 32


def event(**kw) -> str:
    return json.dumps(kw)


def result(ok: bool, message: str = "", failed=()) -> str:
    return event(event="result", ok=ok, message=message, failed=list(failed))


class PatchCase(RuntimeCase):
    def setUp(self):
        super().setUp()
        self.out = self.td / "out" / "yt-patched.apk"
        self.apk = self.td / "yt.apk"
        self.apk.write_bytes(b"apk")
        self.log_file = self.td / "patch_log.txt"
        self.logs: List[str] = []
        self.progress: List[Tuple[float, str]] = []

    def job(self, **kw) -> PatchJob:
        defaults = dict(
            apk=self.apk, bundle=self.td / "Patches-v5.reseam", trusted_key=KEY, abi="arm64-v8a",
            output=self.out, signing_p12=self.td / "engine.p12", signing_password="secret",
            enabled_ids=("a.one",),
        )
        defaults.update(kw)
        return PatchJob(**defaults)

    def script(self, *lines: str, exit_code: int = 0, writes_output: bool = False):
        path = self.td / "launcher-output.txt"
        path.write_text("\n".join(lines) + "\n")
        os.environ["STUB_LAUNCHER_FILE"] = str(path)
        os.environ["STUB_LAUNCHER_EXIT"] = str(exit_code)
        if writes_output:
            os.environ["STUB_WRITE_OUT"] = str(self.out)

    def run_patch(self, job=None, jvm_args=("-Xmx1024m",)):
        return reseam_patch.run_patch(
            self.rt, job or self.job(), list(jvm_args), self.log_file,
            on_log=self.logs.append, on_progress=lambda f, m: self.progress.append((f, m)),
        )

    def launcher_args(self) -> List[str]:
        line = [l for l in self.calls("java") if ".Main patch" in l][-1]
        return line.split("app.enhancipy.launcher.Main ", 1)[1].split()


class TestArguments(PatchCase):
    def test_the_merged_apk_bundle_key_abi_output_signing_and_enabled_ids_are_passed(self):
        self.script(result(True, "5 patches applied"), writes_output=True)
        ok, _ = self.run_patch()
        self.assertTrue(ok)
        args = self.launcher_args()
        self.assertEqual(args[0], "patch")
        pairs = {args[i]: args[i + 1] for i in range(1, len(args) - 1, 2) if args[i].startswith("--")}
        self.assertEqual(pairs["--apk"], str(self.apk))
        self.assertEqual(pairs["--bundle"], str(self.td / "Patches-v5.reseam"))
        self.assertEqual(pairs["--trust"], KEY)
        self.assertEqual(pairs["--abi"], "arm64-v8a")
        self.assertEqual(pairs["--out"], str(self.out))
        self.assertEqual(pairs["--signing-p12"], str(self.td / "engine.p12"))
        self.assertEqual(pairs["--signing-password"], "secret")
        self.assertEqual(args[args.index("--enable") + 1], "a.one")
        self.assertNotIn("--preset", args)  # only explicit ids: the bundle's own presets are not used

    def test_every_enabled_and_disabled_id_is_passed(self):
        self.script(result(True), writes_output=True)
        self.run_patch(self.job(enabled_ids=("a.one", "b.two"), disabled_ids=("c.three",)))
        args = self.launcher_args()
        self.assertEqual([args[i + 1] for i, a in enumerate(args) if a == "--enable"], ["a.one", "b.two"])
        self.assertEqual([args[i + 1] for i, a in enumerate(args) if a == "--disable"], ["c.three"])

    def test_nothing_enabled_is_refused_before_anything_runs(self):
        ok, message = self.run_patch(self.job(enabled_ids=()))
        self.assertFalse(ok)
        self.assertIn("nothing to patch", message)
        self.assertEqual([l for l in self.calls("java") if ".Main patch" in l], [])

    def test_opt_in_flags_are_off_unless_asked_for(self):
        self.script(result(True), writes_output=True)
        self.run_patch()
        self.assertNotIn("--ignore-versions", self.launcher_args())
        self.assertNotIn("--leave-out-failed", self.launcher_args())
        self.run_patch(self.job(ignore_versions=True, leave_out_failed=True))
        self.assertIn("--ignore-versions", self.launcher_args())
        self.assertIn("--leave-out-failed", self.launcher_args())

    def test_heap_comes_from_the_caller_not_the_health_check_default(self):
        self.script(result(True), writes_output=True)
        self.run_patch(jvm_args=["-Xms256m", "-Xmx1536m"])
        java_line = [l for l in self.calls("java") if ".Main patch" in l][-1]
        self.assertIn("-Xmx1536m", java_line)
        self.assertNotIn("-Xmx256m", java_line)

    def test_missing_javac_is_named_and_the_launcher_never_runs(self):
        (self.bin / "javac").unlink()
        ok, message = self.run_patch()
        self.assertFalse(ok)
        self.assertIn("javac", message)
        self.assertEqual([l for l in self.calls("java") if ".Main patch" in l], [])


class TestExitCodes(PatchCase):
    def test_each_failure_code_gets_its_own_message_that_carries_the_launcher_text(self):
        messages = {}
        for code in (c for c in LauncherExit if c != LauncherExit.SUCCESS):
            self.script(result(False, f"detail-{code.name}"), exit_code=int(code))
            ok, message = self.run_patch()
            self.assertFalse(ok, code.name)
            self.assertIn(f"detail-{code.name}", message)
            messages[code.name] = message.replace(f"detail-{code.name}", "")
        self.assertEqual(len(set(messages.values())), 5, messages)

    def test_failed_patch_is_named_from_the_result(self):
        self.script(result(False, "1 patch failed", failed=["app.x.hide.AdsPatch"]), exit_code=1)
        ok, message = self.run_patch()
        self.assertFalse(ok)
        self.assertIn("app.x.hide.AdsPatch", message)

    def test_failed_patch_is_named_from_events_when_the_result_line_is_missing(self):
        self.script(
            event(event="patch_started", id="app.x.Good"),
            event(event="patch_finished", id="app.x.Good", status="applied", reason=""),
            event(event="patch_started", id="app.x.Broken"),
            event(event="patch_finished", id="app.x.Broken", status="failed", reason="no match"),
            exit_code=1,
        )
        ok, message = self.run_patch()
        self.assertFalse(ok)
        self.assertIn("app.x.Broken", message)
        self.assertNotIn("app.x.Good", message)

    def test_out_of_memory_says_so_and_names_the_heap(self):
        self.script(result(False, "OutOfMemoryError: the patcher ran out of memory"), exit_code=1)
        _, message = self.run_patch(jvm_args=["-Xmx768m"])
        self.assertIn("Out Of Memory", message)
        self.assertIn("768", message)

    def test_success_without_an_output_file_is_a_failure(self):
        self.script(result(True, "5 patches applied"))  # launcher says fine, writes nothing
        ok, message = self.run_patch()
        self.assertFalse(ok)
        self.assertIn("no patched APK", message)

    def test_stray_jvm_output_is_logged_not_fatal(self):
        self.script("WARNING: something from the JVM", result(True), writes_output=True)
        ok, _ = self.run_patch()
        self.assertTrue(ok)
        self.assertIn("WARNING: something from the JVM", self.logs)


class TestEngineFailure(PatchCase):
    """Only an engine that fails to start or crashes may offer the previous engine; a failed patch or bundle must not."""

    def outcome(self, exit_code, *lines):
        self.script(*(lines or (result(False, "boom"),)), exit_code=exit_code)
        return reseam_patch.run_patch_ex(self.rt, self.job(), ["-Xmx1024m"], self.log_file)

    def test_engine_start_up_failure_and_a_crash_are_the_engine(self):
        self.assertTrue(self.outcome(int(LauncherExit.ENGINE_INIT_FAILED)).engine_failed)
        self.assertTrue(self.outcome(134, "A fatal error has been detected by the Java Runtime").engine_failed)
        self.assertTrue(self.outcome(247).engine_failed)  # killed by a signal (bash reports 128+n)

    def test_patch_bundle_usage_and_io_failures_are_not(self):
        for code in (LauncherExit.PATCH_FAILED, LauncherExit.USAGE,
                     LauncherExit.UNTRUSTED_OR_ENGINE_MISMATCH, LauncherExit.DOWNLOAD_OR_IO_FAILED):
            with self.subTest(code=code.name):
                out = self.outcome(int(code))
                self.assertFalse(out.ok)
                self.assertFalse(out.engine_failed)

    def test_out_of_memory_is_not_the_engine_even_with_an_odd_exit_code(self):
        out = self.outcome(137, "java.lang.OutOfMemoryError: Java heap space")
        self.assertFalse(out.engine_failed)

    def test_success_is_not_a_failure(self):
        self.script(result(True, "1 patches applied"), writes_output=True)
        out = reseam_patch.run_patch_ex(self.rt, self.job(), ["-Xmx1024m"], self.log_file)
        self.assertEqual((out.ok, out.engine_failed), (True, False))


class TestEvents(PatchCase):
    def test_events_drive_progress_and_log_lines(self):
        self.script(
            event(event="phase", phase="OPEN_APK"),
            event(event="phase", phase="APPLY_PATCHES"),
            event(event="patch_started", id="app.x.One"),
            event(event="patch_finished", id="app.x.One", status="applied", reason=""),
            event(event="patch_started", id="app.x.Two"),
            event(event="log", level="WARN", id="app.x.Two", message="odd manifest"),
            event(event="patch_finished", id="app.x.Two", status="skipped", reason="not compatible"),
            event(event="phase", phase="SIGN_ARTIFACTS"),
            result(True, "1 patches applied"),
            writes_output=True,
        )
        ok, _ = self.run_patch()
        self.assertTrue(ok)
        fractions = [f for f, _ in self.progress]
        self.assertEqual(fractions, sorted(fractions))
        self.assertTrue(all(0 <= f <= 0.95 for f in fractions))
        self.assertGreater(fractions[-1], 0.85)  # reached the signing phase
        joined = "\n".join(self.logs)
        self.assertIn("Applied: app.x.One", joined)
        self.assertIn("Skipped: app.x.Two", joined)
        self.assertIn("odd manifest", joined)
        self.assertTrue(any("app.x.One" in m for _, m in self.progress))

    def test_a_started_patch_is_shown_while_it_runs(self):
        self.script(event(event="patch_started", id="app.x.Slow"), writes_output=True)
        self.run_patch()
        self.assertTrue(any("app.x.Slow" in m for _, m in self.progress))

    def test_patch_log_file_keeps_the_run_for_sharing(self):
        self.script(event(event="patch_finished", id="app.x.One", status="applied", reason=""),
                    result(True), writes_output=True)
        self.run_patch()
        text = self.log_file.read_text()
        self.assertIn("Applied: app.x.One", text)
        self.assertIn("Main patch", text)  # the command that ran


KEYTOOL_STUB = """#!{bash}
echo "stub-keytool $*" >> "$STUB_LOG"
while [ $# -gt 0 ]; do [ "$1" = "-keystore" ] && ks="$2"; shift; done
[ -n "$STUB_KEYTOOL_FAIL" ] && {{ echo "keytool error: boom" >&2; exit 1; }}
echo p12 > "$ks"
"""


class TestEngineKey(PatchCase):
    """One persistent EC key the engine signs with (the user's keystore re-signs afterwards)."""

    def setUp(self):
        super().setUp()
        self.install_tool("keytool", KEYTOOL_STUB)
        os.environ.pop("STUB_KEYTOOL_FAIL", None)
        self.storage = self.td / "storage"

    def keytool_calls(self):
        return [l for l in self.log.read_text().splitlines() if l.startswith("stub-keytool")]

    def test_created_once_with_private_permissions_and_reused(self):
        first, password = reseam_patch.ensure_engine_key(self.storage)
        again, same_password = reseam_patch.ensure_engine_key(self.storage)
        self.assertEqual((first, password), (again, same_password))
        self.assertEqual(len(self.keytool_calls()), 1)
        self.assertEqual(first.stat().st_mode & 0o777, 0o600)

    def test_key_is_ec_p256_in_pkcs12(self):
        reseam_patch.ensure_engine_key(self.storage)
        call = self.keytool_calls()[0]
        for part in ("-genkeypair", "-keyalg EC", "-keysize 256", "-storetype PKCS12"):
            self.assertIn(part, call)

    def test_keytool_failure_leaves_no_key_file_and_says_why(self):
        os.environ["STUB_KEYTOOL_FAIL"] = "1"
        with self.assertRaises(reseam_patch.ReseamRuntimeError) as ctx:
            reseam_patch.ensure_engine_key(self.storage)
        self.assertIn("boom", str(ctx.exception))
        self.assertEqual(list(self.storage.glob("*.p12*")), [])

    def test_missing_keytool_is_named(self):
        (self.bin / "keytool").unlink()
        with self.assertRaises(reseam_patch.ReseamRuntimeError) as ctx:
            reseam_patch.ensure_engine_key(self.storage)
        self.assertIn("keytool", str(ctx.exception))


class TestSkippedPatches(PatchCase):
    """The engine skips a patch the app version does not support instead of failing; a build with nothing applied is not a success."""

    def skipped(self, patch_id, reason="expected version name [21.45.90], got 21.47.484"):
        return event(event="patch_finished", id=patch_id, status="skipped", reason=reason)

    def applied(self, patch_id):
        return event(event="patch_finished", id=patch_id, status="applied", reason="")

    def test_nothing_applied_because_everything_was_skipped_fails_and_says_why(self):
        self.script(self.skipped("a.one"), self.skipped("b.two"), result(True, "0 patches applied"), writes_output=True)
        ok, message = self.run_patch()
        self.assertFalse(ok)
        self.assertIn("No patch could be applied", message)
        self.assertIn("got 21.47.484", message)  # the engine's own reason, so the user sees the version problem

    def test_some_applied_and_some_skipped_succeeds_and_reports_both_counts(self):
        self.script(self.applied("a.one"), self.skipped("b.two"), result(True, "1 patches applied"), writes_output=True)
        ok, message = self.run_patch()
        self.assertTrue(ok)
        self.assertIn("1 applied", message)
        self.assertIn("1 skipped", message)

    def test_success_names_the_patches_that_were_skipped(self):
        self.script(self.applied("a.one"), self.skipped("b.two"), result(True, "1 patches applied"), writes_output=True)
        _, message = self.run_patch()
        self.assertIn("b.two", message)

    def test_left_out_failed_patches_are_named_on_a_successful_build(self):
        self.script(
            self.applied("a.one"),
            event(event="patch_finished", id="b.broken", status="failed", reason="no match"),
            result(True, "1 applied, 1 failed", failed=["b.broken"]), writes_output=True,
        )
        ok, message = self.run_patch(self.job(leave_out_failed=True))
        self.assertTrue(ok)
        self.assertIn("Left out because they failed: b.broken", message)

    def test_a_build_where_most_selected_patches_never_ran_says_so(self):
        self.script(
            self.applied("a.one"),
            event(event="patch_finished", id="b.broken", status="failed", reason="no match"),
            self.skipped("c.three", "dependency was not executed"), self.skipped("d.four", "dependency was not executed"),
            result(True, "1 applied"), writes_output=True,
        )
        ok, message = self.run_patch(self.job(enabled_ids=("a.one", "b.broken", "c.three", "d.four"), leave_out_failed=True))
        self.assertTrue(ok)
        self.assertIn("1 of the 4 patches you selected were applied", message)
        self.assertIn("Do not rely on it", message)

    def test_an_option_the_app_version_does_not_support_is_named_after_a_successful_build(self):
        self.script(
            event(event="log", id="a.one", level="WARN", message='"Disable PiP" is not supported in this version. Use up to 20.51.'),
            self.applied("a.one"), result(True, "1 applied"), writes_output=True,
        )
        ok, message = self.run_patch()
        self.assertTrue(ok)
        self.assertIn("1 applied patches have an option this app version does not support: a.one", message)


class TestPatcherEngineDispatch(PatchCase):
    """PatcherEngine.run_patch hands a .reseam bundle to the launcher instead of a CLI jar."""

    def setUp(self):
        super().setUp()
        from unittest import mock

        from src import patcher
        from test_reseam_bundle_apps import bundle

        self.patcher = patcher
        body = (
            '[[patches]]\nid = "yt.one"\nenabled_by_default = true\ncompatibility = {kind = "packages", packages = '
            '[{package = "com.yt", versions = ["1.0"]}]}\n'
            '[[patches]]\nid = "yt.off"\nenabled_by_default = false\ncompatibility = {kind = "packages", packages = '
            '[{package = "com.yt", versions = ["1.0"]}]}\n'
        )
        self.bundle_path = bundle(self.td, body)
        self.engine = patcher.PatcherEngine(self.td / "ws")
        self.trusted = KEY
        for target in (
            mock.patch.object(patcher, "get_runtime", return_value=self.rt),
            mock.patch.object(patcher.assets_mgr.trust, "pinned", side_effect=lambda source: self.trusted),
            mock.patch.object(patcher.env, "get_arch", return_value="arm64-v8a"),
            mock.patch.object(self.engine, "_calculate_heap_and_gc", return_value=(1024, "G1GC", ["-Xms256m", "-Xmx1024m"])),
        ):
            target.start()
            self.addCleanup(target.stop)
        self.install_tool("keytool", KEYTOOL_STUB)
        os.environ.pop("STUB_KEYTOOL_FAIL", None)
        self.options = []


    def cfg(self):
        return self.patcher.PatchExecutionConfig(
            source_name="Anddea", app_name="YouTube", app_version="21.45.90", pkg_name="com.yt",
            input_apk_path=self.apk, output_apk_path=self.out, cli_jar=None,
            patches_file=self.bundle_path, enabled_patches={"yt.one"}, patch_options=self.options,
        )

    def test_a_reseam_bundle_is_patched_with_the_selected_ids_and_the_trusted_key(self):
        self.script(result(True, "1 patches applied"), writes_output=True)
        ok, message = self.engine.run_patch(self.cfg(), self.logs.append, lambda f, m: self.progress.append((f, m)))
        self.assertTrue(ok, message)
        args = self.launcher_args()
        self.assertEqual([args[i + 1] for i, a in enumerate(args) if a == "--enable"], ["yt.one"])
        self.assertEqual(args[args.index("--trust") + 1], KEY)
        self.assertEqual(args[args.index("--abi") + 1], "arm64-v8a")
        self.assertEqual(args[args.index("--apk") + 1], str(self.apk))
        self.assertTrue((self.td / "ws" / "reseam_engine_key.p12").exists())
        self.assertNotIn("--option", args)  # nothing changed from the defaults: nothing is sent

    def test_changed_options_are_sent_per_patch_in_the_text_form_the_launcher_parses(self):
        self.script(result(True), writes_output=True)
        self.options = [
            {"patchName": "yt.one", "key": "flag", "type": "Boolean", "default": True, "value": False},
            {"patchName": "yt.one", "key": "size", "type": "Number", "default": 3, "value": 7},
            {"patchName": "yt.one", "key": "kept", "type": "String", "default": "a", "value": "a"},
            {"patchName": "yt.one", "key": "tags", "type": "List", "default": "x", "value": "x, y ,z"},
            {"patchName": "yt.off", "key": "other", "type": "String", "default": "", "value": "ignored"},
        ]
        ok, message = self.engine.run_patch(self.cfg())
        self.assertTrue(ok, message)
        args = self.launcher_args()
        sent = {(args[i + 1], args[i + 2]): args[i + 3] for i, a in enumerate(args) if a == "--option"}
        self.assertEqual(
            sent, {("yt.one", "flag"): "false", ("yt.one", "size"): "7", ("yt.one", "tags"): "x,y,z"}
        )

    def test_an_option_value_the_bundle_rejects_is_shown_as_the_launcher_said_it(self):
        self.script(
            event(event="result", ok=False, invalid_option=True, failed=[],
                  message="The option 'Size' of the patch 'One' does not accept \"x\" (NotAnInteger)."),
            exit_code=int(LauncherExit.USAGE),
        )
        ok, message = self.engine.run_patch(self.cfg())
        self.assertFalse(ok)
        self.assertEqual(message, "The option 'Size' of the patch 'One' does not accept \"x\" (NotAnInteger).")

    def test_heap_follows_the_existing_calculation(self):
        self.script(result(True), writes_output=True)
        self.engine.run_patch(self.cfg())
        line = [l for l in self.calls("java") if ".Main patch" in l][-1]
        self.assertIn("-Xmx1024m", line)

    def test_no_recorded_signer_key_refuses_before_running_anything(self):
        self.trusted = ""
        ok, message = self.engine.run_patch(self.cfg())
        self.assertFalse(ok)
        self.assertIn("trusted", message)
        self.assertEqual([l for l in self.calls("java") if ".Main patch" in l], [])

    def test_the_log_for_sharing_starts_with_a_header_and_keeps_the_run(self):
        self.script(event(event="patch_finished", id="yt.one", status="applied", reason=""),
                    result(True), writes_output=True)
        self.engine.run_patch(self.cfg())
        text = (self.td / "ws" / "storage" / "patch_log.txt").read_text()
        self.assertTrue(text.startswith("╔"))
        for section in ("DEVICE INFO", "APP INFO", "RESEAM ENGINE", "JVM ARGUMENTS", "PATCH ARGUMENTS"):
            self.assertIn(f"║ {section}\n", text)
        self.assertIn("Native libs       : ", text)
        self.assertIn("Engine            : ", text)
        self.assertIn("Total Patches Enabled   : 1", text)
        self.assertLess(text.index("PATCHING LOGS ==="), text.index("Executing:"))
        self.assertLess(text.index("Executing:"), text.index("Applied: yt.one"))

    def test_a_second_run_keeps_the_first_runs_log_as_prev(self):
        self.script(event(event="patch_finished", id="yt.one", status="applied", reason=""),
                    result(True), writes_output=True)
        self.engine.run_patch(self.cfg())
        self.script(event(event="patch_finished", id="yt.two", status="applied", reason=""),
                    result(True), writes_output=True)
        self.engine.run_patch(self.cfg())
        storage = self.td / "ws" / "storage"
        self.assertIn("Applied: yt.two", (storage / "patch_log.txt").read_text())
        self.assertNotIn("Applied: yt.one", (storage / "patch_log.txt").read_text())
        self.assertIn("Applied: yt.one", (storage / "patch_log.prev.txt").read_text())
