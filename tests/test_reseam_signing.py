"""
Whose signature a Reseam build carries (ticket 05).

Rule under test: the signing identity is the user's keystore (custom, else
revancify.keystore). A single-entry EC P-256 PKCS#12 with matching passwords is
handed to the engine and no final re-sign happens; every other keystore leaves
the engine on its own key and the installer re-signs with the user's keystore.
Classic (CLI) builds keep their old behavior.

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
from src.installer import AppInstaller
from src.patcher import KeystoreSetupError, REVANCIFY_KEYSTORE, resolve_reseam_identity

REPO = Path(__file__).resolve().parent.parent
BC_JAR = next((REPO / "utils").glob("bcprov*.jar"))
NEED_KEYTOOL = unittest.skipUnless(shutil.which("keytool"), "keytool required")

PASSWORD = "secret123"


def _make_p12(path: Path, alias: str, keyalg: str, *, key_password: str = PASSWORD) -> None:
    cmd = [
        "keytool", "-genkeypair", "-keystore", str(path), "-storetype", "PKCS12", "-alias", alias,
        "-keyalg", keyalg, "-validity", "1", "-storepass", PASSWORD, "-keypass", key_password,
        "-dname", "CN=test",
    ]
    cmd += ["-keysize", "256"] if keyalg == "EC" else ["-keysize", "2048"]
    subprocess.run(cmd, check=True, capture_output=True, timeout=60)


class _Base(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.ws = Path(self._tmp.name)
        self.storage = self.ws / "storage"
        self.storage.mkdir()
        (self.ws / "utils").mkdir()
        shutil.copy(BC_JAR, self.ws / "utils" / BC_JAR.name)
        (self.ws / "keystore").mkdir()
        self.addCleanup(config.set, "Use_CUSTOM_KEYSTORE", "off")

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
class TestResolveReseamIdentity(_Base):
    def make(self, name: str, alias: str, keyalg: str, **kw) -> Path:
        p = self.ws / name
        _make_p12(p, alias, keyalg, **kw)
        return p

    def test_default_keystore_is_revancify_and_engine_does_not_sign_with_it(self):
        config.set("Use_CUSTOM_KEYSTORE", "off")
        ident = resolve_reseam_identity(self.ws, self.storage)
        self.assertEqual(ident.keystore.path, self.storage / REVANCIFY_KEYSTORE)
        self.assertEqual(ident.keystore.keystore_type, "BKS")
        self.assertFalse(ident.engine_signs_directly)

    def test_custom_ec_p256_is_given_to_the_engine(self):
        self.use_custom(self.make("ec.p12", "mine", "EC"), "mine")
        ident = resolve_reseam_identity(self.ws, self.storage)
        self.assertTrue(ident.engine_signs_directly)
        self.assertEqual(ident.keystore.path, self.ws / "keystore" / "ec.p12")

    def test_custom_rsa_is_resigned_not_given_to_the_engine(self):
        self.use_custom(self.make("rsa.p12", "mine", "RSA"), "mine")
        self.assertFalse(resolve_reseam_identity(self.ws, self.storage).engine_signs_directly)

    def test_custom_ec_with_separate_key_password_is_resigned(self):
        # The engine takes one password for store and key.
        p12 = self.make("ec2.p12", "mine", "EC", key_password="other123")
        self.use_custom(p12, "mine", key_password="other123")
        self.assertFalse(resolve_reseam_identity(self.ws, self.storage).engine_signs_directly)

    def test_custom_ec_with_two_entries_is_resigned(self):
        p12 = self.make("ec3.p12", "first", "EC")
        subprocess.run(
            ["keytool", "-genkeypair", "-keystore", str(p12), "-storetype", "PKCS12", "-alias", "second",
             "-keyalg", "EC", "-keysize", "256", "-validity", "1", "-storepass", PASSWORD,
             "-keypass", PASSWORD, "-dname", "CN=two"],
            check=True, capture_output=True, timeout=60,
        )
        self.use_custom(p12, "first")
        self.assertFalse(resolve_reseam_identity(self.ws, self.storage).engine_signs_directly)

    def test_custom_on_without_a_usable_keystore_is_refused(self):
        config.set("Use_CUSTOM_KEYSTORE", "on")
        with self.assertRaises(KeystoreSetupError):
            resolve_reseam_identity(self.ws, self.storage)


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
            self.installer.install_or_export(
                self.apk, "A", "com.test.app", "1.0", "S",
                has_root=has_root, has_rish=not has_root, reseam=reseam)
        return sign, realign

    def test_reseam_with_default_keystore_resigns_with_revancify(self):
        config.set("Use_CUSTOM_KEYSTORE", "off")
        sign, realign = self.install(reseam=True)
        sign.assert_called_once()
        self.assertEqual(sign.call_args[0][1].path, self.storage / REVANCIFY_KEYSTORE)
        realign.assert_called_once()

    def test_reseam_with_custom_rsa_resigns_with_it(self):
        p12 = self.ws / "rsa.p12"
        _make_p12(p12, "mine", "RSA")
        self.use_custom(p12, "mine")
        sign, _ = self.install(reseam=True)
        self.assertEqual(sign.call_args[0][1].path, self.ws / "keystore" / "rsa.p12")

    def test_reseam_with_custom_ec_skips_the_final_signing_step(self):
        p12 = self.ws / "ec.p12"
        _make_p12(p12, "mine", "EC")
        self.use_custom(p12, "mine")
        sign, realign = self.install(reseam=True)
        sign.assert_not_called()
        realign.assert_not_called()

    def test_classic_default_keystore_is_not_resigned(self):
        config.set("Use_CUSTOM_KEYSTORE", "off")
        sign, _ = self.install(reseam=False)
        sign.assert_not_called()

    def test_classic_custom_keystore_is_resigned(self):
        p12 = self.ws / "ec.p12"
        _make_p12(p12, "mine", "EC")
        self.use_custom(p12, "mine")
        sign, _ = self.install(reseam=False)
        sign.assert_called_once()

    def test_root_mode_never_resigns_a_reseam_build(self):
        config.set("Use_CUSTOM_KEYSTORE", "off")
        (self.ws / "system").mkdir()
        (self.ws / "system" / "mount.sh").write_text("#!/bin/sh\nexit 0\n")
        sign, _ = self.install(reseam=True, has_root=True)
        sign.assert_not_called()


if __name__ == "__main__":
    unittest.main()
