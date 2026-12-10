"""
Whose signature a Reseam build carries (ticket 05).

Rule under test: with "Use Custom Keystore" off the engine always signs with its
own persistent EC key and nothing re-signs (as CLI builds keep revancify.keystore).
With it on, the user's keystore wins: a single-entry EC P-256 PKCS#12 with
matching passwords is given to the engine directly and the final re-sign is
skipped; every other custom keystore is re-signed by the installer.

Keystores are real, made with keytool, because the EC/RSA detection reads
keytool's own output.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from src.config import config
from src.features import KeystoreManager
from src.installer import AppInstaller
from src.patcher import PatchExecutionConfig, PatcherEngine, engine_can_use
from src.reseam_patch import ENGINE_KEY_FILE, PatchOutcome

NEED_KEYTOOL = unittest.skipUnless(shutil.which("keytool"), "keytool required")

PASSWORD = "secret123"


def _make_p12(path: Path, alias: str, keyalg: str, *, key_password: str = PASSWORD) -> None:
    cmd = [
        "keytool", "-genkeypair", "-keystore", str(path), "-storetype", "PKCS12", "-alias", alias,
        "-keyalg", keyalg, "-validity", "1", "-storepass", PASSWORD, "-keypass", key_password,
        "-dname", "CN=test", "-keysize", "256" if keyalg == "EC" else "2048",
    ]
    subprocess.run(cmd, check=True, capture_output=True, timeout=60)


class _Base(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.ws = Path(self._tmp.name)
        (self.ws / "storage").mkdir()
        (self.ws / "keystore").mkdir()
        self.addCleanup(config.set, "Use_CUSTOM_KEYSTORE", "off")

    def make_p12(self, name: str, alias: str, keyalg: str, **kw) -> Path:
        p = self.ws / name
        _make_p12(p, alias, keyalg, **kw)
        return p

    def use_custom(self, p12: Path, alias: str, *, key_password: str = PASSWORD) -> None:
        shutil.copy(p12, self.ws / "keystore" / p12.name)
        (self.ws / "keystore" / "keystore.json").write_text(json.dumps({
            p12.name: {
                "alias": alias, "keystore_password": PASSWORD,
                "private_key_password": key_password, "keystore_type": "PKCS12",
            }
        }))
        config.set("Use_CUSTOM_KEYSTORE", "on")


@NEED_KEYTOOL
class TestEngineCanUse(_Base):
    def active(self, p12: Path, alias: str, *, key_password: str = PASSWORD):
        self.use_custom(p12, alias, key_password=key_password)
        active, reason = KeystoreManager(self.ws).resolve_active_keystore()
        self.assertIsNotNone(active, reason)
        return active

    def test_ec_p256_single_entry_qualifies(self):
        self.assertTrue(engine_can_use(self.active(self.make_p12("ec.p12", "mine", "EC"), "mine")))

    def test_rsa_does_not(self):
        self.assertFalse(engine_can_use(self.active(self.make_p12("rsa.p12", "mine", "RSA"), "mine")))

    def test_separate_key_password_does_not(self):
        # The engine takes one password for store and key.
        p12 = self.make_p12("ec2.p12", "mine", "EC", key_password="other123")
        self.assertFalse(engine_can_use(self.active(p12, "mine", key_password="other123")))

    def test_two_entries_do_not(self):
        p12 = self.make_p12("ec3.p12", "first", "EC")
        subprocess.run(
            ["keytool", "-genkeypair", "-keystore", str(p12), "-storetype", "PKCS12", "-alias", "second",
             "-keyalg", "EC", "-keysize", "256", "-validity", "1", "-storepass", PASSWORD,
             "-keypass", PASSWORD, "-dname", "CN=two"],
            check=True, capture_output=True, timeout=60,
        )
        self.assertFalse(engine_can_use(self.active(p12, "first")))


@NEED_KEYTOOL
class TestKeyTheEngineReceives(_Base):
    def run_reseam_job(self):
        """Run the Reseam branch with the launcher stubbed out; return the job the launcher was given."""
        engine = PatcherEngine(workspace_dir=self.ws)
        cfg = PatchExecutionConfig(
            source_name="Anddea", app_name="A", app_version="1.0", pkg_name="com.test.app",
            input_apk_path=self.ws / "in.apk", output_apk_path=self.ws / "out.apk", cli_jar=None,
            patches_file=self.ws / "b.reseam", enabled_patches={"x"}, patch_options=[],
        )
        with mock.patch("src.patcher.assets_mgr.trust.pinned", return_value="aa" * 32), \
             mock.patch("src.patcher.get_runtime"), \
             mock.patch.object(PatcherEngine, "_calculate_heap_and_gc", return_value=(1024, "G1", [])), \
             mock.patch("src.patcher.run_reseam_patch_ex", return_value=PatchOutcome(True, "ok")) as run:
            ok, _ = engine.run_patch(cfg)
        self.assertTrue(ok)
        return run.call_args[0][1]

    def run_reseam(self) -> Path:
        """Return the p12 the engine was given."""
        return self.run_reseam_job().signing_p12

    def test_version_and_failure_opt_ins_follow_their_own_settings(self):
        for key in ("IGNORE_APP_VERSIONS", "LEAVE_OUT_FAILED_PATCHES"):
            self.addCleanup(config.set, key, "off")
        job = self.run_reseam_job()
        self.assertEqual((job.ignore_versions, job.leave_out_failed), (False, False))
        config.set("IGNORE_APP_VERSIONS", "on")
        job = self.run_reseam_job()
        self.assertEqual((job.ignore_versions, job.leave_out_failed), (True, False))
        config.set("IGNORE_APP_VERSIONS", "off")
        config.set("LEAVE_OUT_FAILED_PATCHES", "on")
        job = self.run_reseam_job()
        self.assertEqual((job.ignore_versions, job.leave_out_failed), (False, True))

    def run_previous(self, pin, bundle_engine, use_previous=True):
        """Retry with the previous engine: returns (ok, message, get_runtime mock)."""
        engine = PatcherEngine(workspace_dir=self.ws)
        cfg = PatchExecutionConfig(
            source_name="Anddea", app_name="A", app_version="1.0", pkg_name="com.test.app",
            input_apk_path=self.ws / "in.apk", output_apk_path=self.ws / "out.apk", cli_jar=None,
            patches_file=self.ws / "b.reseam", enabled_patches={"x"}, patch_options=[],
            use_previous_engine=use_previous,
        )
        with mock.patch("src.patcher.assets_mgr.trust.pinned", return_value="aa" * 32), \
             mock.patch("src.patcher.get_runtime") as runtime, \
             mock.patch("src.patcher.reseam.load_pin", return_value=pin), \
             mock.patch("src.patcher.reseam.read_manifest", return_value=mock.Mock(engine=bundle_engine)), \
             mock.patch.object(PatcherEngine, "_calculate_heap_and_gc", return_value=(1024, "G1", [])), \
             mock.patch("src.patcher.run_reseam_patch_ex", return_value=PatchOutcome(True, "ok")) as run:
            ok, message = engine.run_patch(cfg)
        return ok, message, runtime, run

    PIN = {"engine": "1.5.0", "min_java": 17, "artifacts": {},
           "previous": {"engine": "1.4.1", "artifacts": {"sdk": {}}}}

    def test_retry_runs_on_the_previous_engine_runtime(self):
        ok, _, runtime, run = self.run_previous(self.PIN, "1.4.0")
        self.assertTrue(ok)
        runtime.assert_called_once_with(previous=True)
        self.assertIs(run.call_args[0][0], runtime.return_value)

    def test_normal_run_uses_the_newest_engine_and_never_reads_the_previous_one(self):
        ok, _, runtime, _ = self.run_previous(self.PIN, "1.5.0", use_previous=False)
        self.assertTrue(ok)
        runtime.assert_called_once_with(previous=False)

    def test_retry_refuses_a_bundle_that_needs_a_newer_engine_than_the_previous_one(self):
        ok, message, runtime, run = self.run_previous(self.PIN, "1.5.0")
        self.assertFalse(ok)
        self.assertIn("1.5.0", message)
        self.assertIn("1.4.1", message)
        run.assert_not_called()

    def test_retry_without_a_previous_engine_says_so(self):
        ok, message, _, run = self.run_previous({"engine": "1.5.0", "min_java": 17, "artifacts": {}}, "1.4.0")
        self.assertFalse(ok)
        self.assertIn("no previous", message)
        run.assert_not_called()

    def test_custom_off_uses_the_persistent_engine_key_and_reuses_it(self):
        config.set("Use_CUSTOM_KEYSTORE", "off")
        first = self.run_reseam()
        self.assertEqual(first, self.ws / ENGINE_KEY_FILE)
        before = first.read_bytes()
        self.assertEqual(self.run_reseam(), first)
        self.assertEqual(first.read_bytes(), before)

    def test_custom_ec_goes_to_the_engine_directly(self):
        self.use_custom(self.make_p12("ec.p12", "mine", "EC"), "mine")
        self.assertEqual(self.run_reseam(), self.ws / "keystore" / "ec.p12")

    def test_custom_rsa_leaves_the_engine_on_its_own_key(self):
        self.use_custom(self.make_p12("rsa.p12", "mine", "RSA"), "mine")
        self.assertEqual(self.run_reseam(), self.ws / ENGINE_KEY_FILE)


@NEED_KEYTOOL
class TestInstallerFinalSigner(_Base):
    def setUp(self):
        super().setUp()
        self.installer = AppInstaller(workspace_dir=self.ws)
        self.apk = self.ws / "patched.apk"
        self.apk.write_bytes(b"fake-apk")

    def install(self, *, reseam: bool, has_root: bool = False):
        with mock.patch.object(AppInstaller, "sign_with_keystore", return_value=(True, "ok")) as sign, \
             mock.patch.object(AppInstaller, "realign_apk") as realign, \
             mock.patch.object(AppInstaller, "_patched_pkg_name", return_value=""), \
             mock.patch("src.installer.run_command", return_value=(0, "Install succeeded.", "")), \
             mock.patch("src.installer.run_rish"), \
             mock.patch.object(AppInstaller, "run_dex_optimization", return_value=(True, "ok")):
            self.last = self.installer.install_or_export(
                self.apk, "A", "com.test.app", "1.0", "S",
                has_root=has_root, has_rish=not has_root, reseam=reseam)
        return sign, realign

    def test_custom_off_never_resigns_reseam_or_classic(self):
        config.set("Use_CUSTOM_KEYSTORE", "off")
        for reseam in (True, False):
            with self.subTest(reseam=reseam):
                sign, realign = self.install(reseam=reseam)
                sign.assert_not_called()
                realign.assert_not_called()

    def test_custom_rsa_resigns_reseam_and_classic(self):
        self.use_custom(self.make_p12("rsa.p12", "mine", "RSA"), "mine")
        for reseam in (True, False):
            with self.subTest(reseam=reseam):
                sign, _ = self.install(reseam=reseam)
                self.assertEqual(sign.call_args[0][1].path, self.ws / "keystore" / "rsa.p12")

    def test_custom_ec_skips_resign_for_reseam_only(self):
        self.use_custom(self.make_p12("ec.p12", "mine", "EC"), "mine")
        sign, _ = self.install(reseam=True)
        sign.assert_not_called()
        # A CLI build is never signed by the engine, so it still needs the re-sign.
        sign, _ = self.install(reseam=False)
        sign.assert_called_once()

    def test_unusable_custom_keystore_fails_the_install(self):
        config.set("Use_CUSTOM_KEYSTORE", "on")
        sign, _ = self.install(reseam=True)
        sign.assert_not_called()
        self.assertFalse(self.last.ok)
        self.assertIn("Signing failed", self.last.message)

    def test_root_mode_never_resigns(self):
        self.use_custom(self.make_p12("rsa.p12", "mine", "RSA"), "mine")
        (self.ws / "system").mkdir()
        (self.ws / "system" / "mount.sh").write_text(f"#!{shutil.which('bash')}\nexit 0\n")
        sign, _ = self.install(reseam=True, has_root=True)
        sign.assert_not_called()


if __name__ == "__main__":
    unittest.main()
