"""
Enhancify CLI Patcher Execution Engine
Builds Java JVM flags, GC arguments, CLI arguments, streams live logs,
and writes comprehensive patch logs to $STORAGE/patch_log.txt.
"""

import os
import re
import shutil
import struct
import subprocess
import tempfile
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from src import reseam
from src.antisplit import cli_strips_libs
from src.assets import MORPHE_CLI_REPO, assets_mgr
from src.config import config
from src.environment import env
from src.features import ActiveKeystore, KeystoreManager
from src.reseam_patch import PatchJob, ensure_engine_key, job_options
from src.reseam_patch import run_patch_ex as run_reseam_patch_ex
from src.reseam_runtime import ReseamRuntimeError, get_runtime
from src.utils import run_command

REVANCIFY_KEYSTORE = "revancify.keystore"

# Credentials of a keystore EnhanciPy creates. They match Morphe's defaults
# (alias and entry password "Morphe"); keytool needs >= 6 characters, so the
# store password can't be Morphe's empty default.
REVANCIFY_ALIAS = "Morphe"
REVANCIFY_PASSWORD = "Morphe"
_BC_PROVIDER = "org.bouncycastle.jce.provider.BouncyCastleProvider"

_BKS_KEY_ENTRY_TYPES = (2, 4)  # KEY, SEALED


class KeystoreSetupError(Exception):
    """revancify.keystore could not be created or opened."""


@dataclass(frozen=True)
class SigningCredentials:
    store_password: str
    alias: str
    entry_password: str



def read_bks_first_alias(path: Path) -> Optional[str]:
    """First entry alias of a BouncyCastle BKS keystore, or None if unparseable.

    Header (big-endian): int version(1|2), int saltLen, salt, int iterations,
    then entries: byte type, UTF alias (u16 length + bytes), ...
    """
    try:
        with open(path, "rb") as f:
            data = f.read(4096)
        version, salt_len = struct.unpack_from(">ii", data, 0)
        if version not in (1, 2) or not 0 < salt_len <= 1024:
            return None
        off = 8 + salt_len + 4  # skip salt and iteration count
        if data[off] not in _BKS_KEY_ENTRY_TYPES:
            return None
        (alias_len,) = struct.unpack_from(">H", data, off + 1)
        raw = data[off + 3 : off + 3 + alias_len]
        if len(raw) != alias_len:
            return None
        alias = raw.decode("utf-8")
    except (struct.error, IndexError, UnicodeDecodeError, OSError):
        return None
    return alias if alias and alias.isprintable() else None


def _keytool(args: List[str], bc_jar: Path) -> bool:
    code, _, _ = run_command(
        ["keytool", *args, "-storetype", "BKS",
         "-providerclass", _BC_PROVIDER, "-providerpath", str(bc_jar)],
        timeout=60,
    )
    return code == 0


def prepare_revancify_keystore(ks: Path, utils_dir: Path) -> SigningCredentials:
    """Create revancify.keystore if missing, and work out how to open it.

    CLIs can't be trusted to create it: Morphe CLI 1.18.2+ aborts on a missing
    keystore, and each CLI family writes its own alias and entry password. So
    EnhanciPy creates the file and always passes every credential explicitly.
    Existing files keep their key: the alias is read from the file, the entry
    password follows Morphe's convention for alias "Morphe" (ReVanced-style
    files use an empty one), and the store password is "Morphe" (created by
    EnhanciPy) or empty (created by Morphe CLI).
    """
    if not shutil.which("keytool"):
        raise KeystoreSetupError("Java 'keytool' not found; install a full JDK (e.g. `pkg install openjdk-21`).")
    bc_jar = next(utils_dir.glob("bcprov*.jar"), None)
    if bc_jar is None:
        raise KeystoreSetupError("Bouncy Castle provider JAR not found in utils directory!")

    if not ks.exists():
        ks.parent.mkdir(parents=True, exist_ok=True)
        ok = _keytool(
            ["-genkeypair", "-keystore", str(ks), "-alias", REVANCIFY_ALIAS,
             "-keyalg", "RSA", "-keysize", "2048", "-sigalg", "SHA512withRSA",
             "-validity", "10000", "-storepass", REVANCIFY_PASSWORD,
             "-keypass", REVANCIFY_PASSWORD, "-dname", "CN=Morphe"],
            bc_jar,
        )
        if not ok or not ks.exists():
            ks.unlink(missing_ok=True)
            raise KeystoreSetupError(f"Could not create {ks.name} with keytool.")
        return SigningCredentials(REVANCIFY_PASSWORD, REVANCIFY_ALIAS, REVANCIFY_PASSWORD)

    alias = read_bks_first_alias(ks)
    if alias is not None:
        entry_password = REVANCIFY_PASSWORD if alias == REVANCIFY_ALIAS else ""
        for store_password in (REVANCIFY_PASSWORD, ""):
            if _keytool(["-list", "-keystore", str(ks), "-storepass", store_password], bc_jar):
                return SigningCredentials(store_password, alias, entry_password)
    raise KeystoreSetupError(
        f"{ks.name} can't be opened with any known credentials (it was probably created by another tool).\n"
        f"Delete {ks} to let EnhanciPy create a new one (apps signed with the old key must be "
        "uninstalled before the new build can be installed), or turn on 'Use Custom Keystore'."
    )


def engine_can_use(ks: ActiveKeystore) -> bool:
    """True for a single-entry EC P-256 PKCS#12 whose key password equals its store password.

    The Reseam engine can only sign with such a keystore, so it signs with the
    user's custom keystore directly and no re-sign is needed.
    """
    if ks.keystore_type != "PKCS12" or ks.key_password != ks.keystore_password:
        return False
    keytool = shutil.which("keytool")
    if not keytool:
        return False
    code, out, _ = run_command(
        [keytool, "-list", "-v", "-keystore", str(ks.path), "-storetype", "PKCS12", "-storepass", ks.keystore_password],
        timeout=60,
    )
    return code == 0 and "contains 1 entry" in out and re.search(r"secp256r1|prime256v1", out) is not None




MIN_HEAP_MB = 1024

# Some CLI jars are compiled against a newer JDK than EnhanciPy's baseline
# (OpenJDK 17). Running them on an older JDK fails with a raw
# UnsupportedClassVersionError instead of a clear message, so gate known
# cases here before launching the JVM.
CLI_MIN_JAVA_VERSION: Dict[str, int] = {
    "MorpheApp/morphe-cli": 21,
}


def native_libs_line(apk: Path) -> str:
    """Log text: the native-lib ABIs inside the APK about to be patched, plus the Optimize Libs setting.

    The CLI's own "Stripping libs" lines list its default ABIs, so they say nothing
    about whether Optimize Libs or the bundle merge already trimmed the input.
    """
    setting = "on" if config.is_on("OPTIMIZE_LIBS") else "off"
    try:
        with zipfile.ZipFile(apk) as z:
            counts: Dict[str, int] = {}
            for name in z.namelist():
                parts = name.split("/")
                if len(parts) >= 3 and parts[0] == "lib":
                    counts[parts[1]] = counts.get(parts[1], 0) + 1
    except (OSError, zipfile.BadZipFile):
        return f"input APK unreadable; Optimize Libs: {setting}"
    abis = ", ".join(f"{abi} ({n} files)" for abi, n in sorted(counts.items())) or "none"
    return f"{abis} in input APK; Optimize Libs: {setting}"


def strip_libs_line(patches_file: Path) -> str:
    """Log text: whether the CLI is told to strip libs after patching (see the --striplibs arg)."""
    if patches_file.suffix != ".mpp":
        return "off (only applies to .mpp bundles)"
    if not cli_strips_libs():
        return "off"
    return f"on ({env.get_arch()})"


_BOX_WIDTH = 63
_BOX_RULE = "╠" + "═" * _BOX_WIDTH + "╣"


def _boxed_header(sections: List[Tuple[str, List[str]]]) -> str:
    """The patch_log.txt header: a title bar, titled sections of rows, then the PATCHING LOGS banner."""
    lines = ["╔" + "═" * _BOX_WIDTH + "╗", "║" + "ENHANCIPY PATCHING LOGS".center(_BOX_WIDTH) + "║"]
    for title, rows in sections:
        lines += [_BOX_RULE, f"║ {title}", _BOX_RULE]
        lines += [f"║ {row}" for row in rows]
    lines += ["╚" + "═" * _BOX_WIDTH + "╝", "", "========================= PATCHING LOGS =========================", ""]
    return "\n".join(lines) + "\n"


def _device_rows(heap_mb: int, gc_mode: str) -> List[str]:
    specs = env.get_device_specs()
    java_ver, _ = env.detect_java_version()
    return [
        f"Device Model      : {specs.device_brand} {specs.device_name}",
        f"Architecture      : {specs.arch}",
        f"Total RAM         : {specs.total_ram}",
        f"Available RAM     : {specs.available_ram_mb} MB",
        f"Heap Allocated    : {heap_mb} MB",
        f"Android Version   : {specs.android_version} (SDK {specs.sdk_version})",
        f"Java Version      : OpenJDK {java_ver}",
        f"GC Mode           : {gc_mode}",
    ]


def _bundle_label(bundle: Path) -> str:
    """File name plus the version and engine the bundle's manifest declares."""
    try:
        manifest = reseam.read_manifest(bundle)
    except ValueError:
        return f"{bundle.name} (manifest unreadable)"
    return f"{bundle.name} (v{manifest.version}, built for engine {manifest.engine})"


def input_apk_for(app_info: Dict[str, Any], workspace_dir: Path) -> Path:
    """The APK that gets patched: the one the app flow produced, else the workspace copy of this version."""
    chosen = app_info.get("apk_path") or app_info.get("imported_file")
    if chosen and Path(chosen).exists():
        return Path(chosen)
    return workspace_dir / "apps" / app_info.get("appName", "") / f"{app_info.get('version', '1.0')}.apk"


@dataclass
class PatchExecutionConfig:
    source_name: str
    app_name: str
    app_version: str
    pkg_name: str
    input_apk_path: Path
    output_apk_path: Path
    cli_jar: Optional[Path]  # None for a Reseam bundle: the launcher is the engine
    patches_file: Path
    enabled_patches: Set[str]
    patch_options: List[Dict[str, Any]]
    multi_sources: Optional[List[str]] = None
    multi_patches_files: Optional[List[Path]] = None
    use_previous_engine: bool = False  # Reseam only: run with the previous engine (the retry after an engine failure)


class PatcherEngine:
    """Executes the Morphe CLI patcher with JVM tuning."""

    def __init__(self, workspace_dir: Optional[Path] = None):
        self.workspace_dir = workspace_dir or Path(__file__).resolve().parent.parent
        self.storage_dir = (self.workspace_dir / "storage") if workspace_dir else env.storage_dir
        self.log_file = self.storage_dir / "patch_log.txt"
        self.last_engine_failed = False  # the last patch failed because the Reseam engine itself failed

    def _calculate_heap_and_gc(self) -> Tuple[int, str, List[str]]:
        """Calculate heap size in MB and choose GC engine."""
        _, avail_mb, _ = env.get_memory_info()
        heap_mb = max(MIN_HEAP_MB, int(avail_mb * 0.75))

        # Low memory override
        if avail_mb < MIN_HEAP_MB:
            gc_mode = "SerialGC (Low Memory Fallback)"
            jvm_args = [
                f"-Xms128m",
                f"-Xmx{heap_mb}m",
                "-XX:+UseSerialGC",
                "-XX:+OptimizeStringConcat",
            ]
            return heap_mb, gc_mode, jvm_args

        # Parallel GC
        if config.is_on("USE_PARALLEL_GC"):
            gc_mode = "ParallelGC (Enabled)"
            jvm_args = [
                f"-Xms256m",
                f"-Xmx{heap_mb}m",
                "-XX:+UseParallelGC",
                "-XX:ParallelGCThreads=4",
                "-XX:+OptimizeStringConcat",
            ]
            return heap_mb, gc_mode, jvm_args

        # Default G1GC
        gc_mode = "G1GC (Default)"
        jvm_args = [
            f"-Xms256m",
            f"-Xmx{heap_mb}m",
            "-XX:+UseG1GC",
            "-XX:+OptimizeStringConcat",
        ]
        return heap_mb, gc_mode, jvm_args

    def _signing_args(self, caps: Dict[str, Any]) -> Tuple[List[str], Optional[Path]]:
        """CLI signing flags plus a temp dir the caller must delete (or None).

        Raises KeystoreSetupError when revancify.keystore can't be prepared.
        """
        if config.is_on("Use_CUSTOM_KEYSTORE"):
            # The installer re-signs with the user's key; the CLI must never
            # touch revancify.keystore.
            if caps.get("unsigned"):
                return ["--unsigned"], None
            tmp = Path(tempfile.mkdtemp(prefix="enhancipy-signing-"))
            return [f"--keystore={tmp / 'transient.keystore'}"], tmp

        ks = self.storage_dir / REVANCIFY_KEYSTORE
        creds = prepare_revancify_keystore(ks, self.workspace_dir / "utils")
        return [
            f"--keystore={ks}",
            f"--keystore-password={creds.store_password}",
            f"--keystore-entry-alias={creds.alias}",
            f"--keystore-entry-password={creds.entry_password}",
        ], None

    def _begin_log(self, text: str) -> None:
        """Start a new patch_log.txt; the previous run's log is kept as patch_log.prev.txt.

        A log is the only evidence of a failed or odd run, and the next run
        (including a retry made while investigating) must not erase it.
        """
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        if self.log_file.exists():
            self.log_file.replace(self.log_file.with_name("patch_log.prev.txt"))
        self.log_file.write_text(text, encoding="utf-8")

    def write_log_header(
        self,
        cfg: PatchExecutionConfig,
        heap_mb: int,
        gc_mode: str,
        jvm_args: List[str],
        bytecode_args: List[str],
        signing_args: List[str],
        patch_args: List[str],
    ) -> None:
        """Write formatted header to patch_log.txt."""
        self._begin_log(_boxed_header([
            ("DEVICE INFO", _device_rows(heap_mb, gc_mode)),
            ("APP INFO", [
                f"App Name          : {cfg.app_name}",
                f"App Version       : {cfg.app_version}",
                f"Package           : {cfg.pkg_name}",
                f"CLI               : {cfg.cli_jar.name}",
                f"Patches           : {cfg.patches_file.name}",
                f"Source            : {cfg.source_name}",
                f"Native libs       : {native_libs_line(cfg.input_apk_path)}",
                f"Strip Libs After  : {strip_libs_line(cfg.patches_file)}",
            ]),
            ("JVM ARGUMENTS", list(jvm_args)),
            ("BYTECODE MODE ARGUMENTS", [" ".join(bytecode_args) if bytecode_args else "None"]),
            ("SIGNING ARGUMENTS", [" ".join(signing_args) if signing_args else "None"]),
            ("PATCH ARGUMENTS", [f"Total Patches Enabled: {len(cfg.enabled_patches)}"]),
        ]))

    def _run_reseam(
        self,
        cfg: PatchExecutionConfig,
        log_callback: Optional[Callable[[str], None]],
        progress_callback: Optional[Callable[[float, str], None]],
    ) -> Tuple[bool, str]:
        """Patch with a Reseam bundle through the launcher (see src/reseam_patch.py)."""
        trusted_key = assets_mgr.trust.pinned(cfg.source_name)
        if not trusted_key:
            return False, (
                f"No trusted signer key is on record for '{cfg.source_name}'.\n\n"
                "Fetch the source's patches again from Patch App, then retry."
            )
        # With "Use Custom Keystore" off the engine always signs with its own persistent key
        # (like the CLI patchers sign with revancify.keystore). With it on, the installer re-signs
        # with the user's keystore, unless the engine can use that keystore directly.
        direct = None
        if config.is_on("Use_CUSTOM_KEYSTORE"):
            active, _ = KeystoreManager(self.workspace_dir).resolve_active_keystore()
            if active is not None and engine_can_use(active):
                direct = active
        if direct is not None:
            key_file, key_password = direct.path, direct.keystore_password
        else:
            try:
                # The workspace is private to Termux; the shared storage folder is readable by other apps.
                key_file, key_password = ensure_engine_key(self.workspace_dir)
            except ReseamRuntimeError as e:
                return False, str(e)
        enabled_ids = sorted(cfg.enabled_patches)  # the ids chosen on the patch screen
        heap_mb, gc_mode, jvm_args = self._calculate_heap_and_gc()

        pin = reseam.load_pin()
        older = reseam.previous_pin(pin) if cfg.use_previous_engine else None
        if cfg.use_previous_engine:
            engine_label = f"{older['engine'] if older else 'none available'} (previous engine, retry)"
        else:
            engine_label = f"{pin['engine']} (newest)"
        if direct is not None:
            signing_label = f"Your custom keystore ({direct.path.name}), used by the engine"
        elif config.is_on("Use_CUSTOM_KEYSTORE"):
            signing_label = "Engine key, then re-signed with your custom keystore at install"
        else:
            signing_label = "Engine key (persistent)"
        self._begin_log(_boxed_header([
            ("DEVICE INFO", _device_rows(heap_mb, gc_mode)),
            ("APP INFO", [
                f"App Name          : {cfg.app_name}",
                f"App Version       : {cfg.app_version}",
                f"Package           : {cfg.pkg_name}",
                f"Source            : {cfg.source_name}",
                f"Bundle            : {_bundle_label(cfg.patches_file)}",
                f"Native libs       : {native_libs_line(cfg.input_apk_path)}",
            ]),
            ("RESEAM ENGINE", [
                f"Engine            : {engine_label}",
                f"Target ABI        : {env.get_arch()}",
                f"Signing           : {signing_label}",
            ]),
            ("JVM ARGUMENTS", list(jvm_args)),
            ("PATCH ARGUMENTS", [
                f"Total Patches Enabled   : {len(enabled_ids)}",
                f"Ignore App Versions     : {'on' if config.is_on('IGNORE_APP_VERSIONS') else 'off'}",
                f"Leave Out Failed Patches: {'on' if config.is_on('LEAVE_OUT_FAILED_PATCHES') else 'off'}",
            ]),
        ]))
        job = PatchJob(
            apk=cfg.input_apk_path,
            bundle=cfg.patches_file,
            trusted_key=trusted_key,
            abi=env.get_arch(),
            output=cfg.output_apk_path,
            signing_p12=key_file,
            signing_password=key_password,
            enabled_ids=enabled_ids,
            options=job_options(cfg.patch_options, enabled_ids),
            ignore_versions=config.is_on("IGNORE_APP_VERSIONS"),
            leave_out_failed=config.is_on("LEAVE_OUT_FAILED_PATCHES"),
        )
        if cfg.use_previous_engine:
            if older is None:
                return False, "This EnhanciPy has no previous Reseam engine."
            reseam.check_previous_engine(
                reseam.read_manifest(cfg.patches_file).engine, older["engine"],
                what=f"The '{cfg.source_name}' patch bundle",
            )
        runtime = get_runtime(previous=cfg.use_previous_engine)
        outcome = run_reseam_patch_ex(runtime, job, jvm_args, self.log_file, log_callback, progress_callback)
        self.last_engine_failed = outcome.engine_failed
        return outcome.ok, outcome.message

    def run_patch(
        self,
        cfg: PatchExecutionConfig,
        log_callback: Optional[Callable[[str], None]] = None,
        progress_callback: Optional[Callable[[float, str], None]] = None,
    ) -> Tuple[bool, str]:
        """Execute patching process and stream logs."""
        self.last_engine_failed = False
        if config.is_on("Use_CUSTOM_KEYSTORE"):
            active, reason = KeystoreManager(self.workspace_dir).resolve_active_keystore()
            if active is None:
                return False, (
                    f"Use Custom Keystore is on, but the keystore can't be used:\n{reason}\n\n"
                    "Fix it in Keystore Manager or turn off 'Use Custom Keystore'."
                )

        if cfg.patches_file.suffix == ".reseam":
            try:
                return self._run_reseam(cfg, log_callback, progress_callback)
            except reseam.ReseamRefusal as e:
                return False, str(e)
            except (OSError, ValueError, subprocess.SubprocessError) as e:
                return False, f"Reseam patching failed: {e}"

        if not shutil.which("java"):
            return False, "Java runtime (OpenJDK 17/21/25) not found in PATH!"
        java_ver_str, _ = env.detect_java_version(refresh=True)

        cli_repo = MORPHE_CLI_REPO
        min_java = CLI_MIN_JAVA_VERSION.get(cli_repo)
        if min_java is not None:
            if java_ver_str.isdigit() and int(java_ver_str) < min_java:
                return False, (
                    f"{cli_repo} requires OpenJDK {min_java}+ but found OpenJDK "
                    f"{java_ver_str}. Install a newer JDK (e.g. `pkg install "
                    f"openjdk-{min_java}`) and try again."
                )

        heap_mb, gc_mode, jvm_args = self._calculate_heap_and_gc()

        # Build CLI command arguments
        cmd = ["java"] + jvm_args + ["-jar", str(cfg.cli_jar), "patch", "--force", "--exclusive"]

        # Patches bundle arg
        if config.is_on("ENABLE_MULTIPATCHER") and cfg.multi_patches_files:
            for pf in cfg.multi_patches_files:
                cmd.append(f"--patches={pf}")
        else:
            cmd.append(f"--patches={cfg.patches_file}")

        cfg.output_apk_path.parent.mkdir(parents=True, exist_ok=True)
        cmd.append(f"--out={cfg.output_apk_path}")

        # Signing args
        caps = config.get_cli_capabilities()
        # A cache written before bytecode_mode was tracked is re-probed too.
        if caps.get("cli_jar") != cfg.cli_jar.name or "bytecode_mode" not in caps:
            caps = assets_mgr.detect_cli_capabilities(cfg.cli_jar)
        try:
            signing_args, signing_tmp = self._signing_args(caps)
        except KeystoreSetupError as e:
            return False, str(e)
        cmd.extend(signing_args)

        # Bytecode mode args (Morphe CLI before 2.5.0-dev.2 only; later CLIs
        # reject the option as unknown)
        bytecode_args = []
        if cfg.patches_file.suffix == ".mpp" and caps.get("bytecode_mode"):
            bytecode_args = ["--bytecode-mode=STRIP_FAST"]
            cmd.extend(bytecode_args)

        # Strip libs inside the CLI after patching (the early Optimize Libs
        # rewrite is skipped for these sources, see optimize_before_patching)
        if cfg.patches_file.suffix == ".mpp" and cli_strips_libs():
            cmd.append(f"--striplibs={env.get_arch()}")

        # Patch options map
        options_map: Dict[str, Dict[str, Any]] = {}
        for opt in cfg.patch_options:
            pn = opt.get("patchName")
            if pn in cfg.enabled_patches and opt.get("value") is not None:
                if pn not in options_map:
                    options_map[pn] = {}
                options_map[pn][opt.get("key")] = opt.get("value")

        # Enable patches and options
        patch_args = []
        for patch in sorted(list(cfg.enabled_patches)):
            cmd.append("--enable")
            cmd.append(patch)
            patch_args.append(f"--enable {patch}")

            if patch in options_map:
                for k, v in options_map[patch].items():
                    val_str = str(v)
                    cmd.append(f"--options={k}={val_str}")
                    patch_args.append(f"--options={k}={val_str}")

        cmd.append(str(cfg.input_apk_path))

        # Write log header
        self.write_log_header(
            cfg, heap_mb, gc_mode, jvm_args, bytecode_args, signing_args, patch_args
        )

        # Execute process and stream logs
        try:
            try:
                with open(self.log_file, "a", encoding="utf-8") as log_f:
                    log_f.write(f"Executing: {' '.join(cmd)}\n\n")

                    proc = subprocess.Popen(
                        cmd,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        bufsize=1,
                    )

                    patches_done = 0
                    total_patches = len(cfg.enabled_patches)
                    if proc.stdout:
                        for line in proc.stdout:
                            log_f.write(line)
                            log_f.flush()
                            clean_line = line.strip()
                            if log_callback:
                                log_callback(clean_line)

                            # Update progress hints
                            if progress_callback:
                                if "Applied:" in clean_line or "Failed:" in clean_line:
                                    # Advance 0.5 -> 0.8 as each patch is processed
                                    patches_done += 1
                                    frac = min(patches_done / max(total_patches, 1), 1.0)
                                    progress_callback(
                                        0.5 + 0.3 * frac,
                                        f"Patched {patches_done}/{total_patches}: "
                                        f"{clean_line.split(':', 1)[-1].strip()}",
                                    )
                                elif "Compiling resources" in clean_line:
                                    progress_callback(0.2, "Compiling resources...")
                                elif "Executing patches" in clean_line:
                                    progress_callback(0.5, "Executing patches...")
                                elif "Writing modified files" in clean_line:
                                    progress_callback(0.8, "Writing modified files...")
                                elif "Signing" in clean_line:
                                    progress_callback(0.9, "Signing APK...")

                    proc.wait()

                # Check for memory errors in log
                log_content = self.log_file.read_text(encoding="utf-8")
                if any(err in log_content for err in ["OutOfMemoryError", "Cannot allocate memory", "GC overhead limit exceeded", "Java heap space"]):
                    return False, f"Patching failed due to Java Out Of Memory Error! (Allocated: {heap_mb}MB)"

                if proc.returncode != 0 or not cfg.output_apk_path.exists():
                    return False, f"Patching failed with exit code {proc.returncode}. Check logs for details."

                return True, f"Patching completed successfully! Output: {cfg.output_apk_path.name}"
            except Exception as e:
                return False, f"Execution failed: {e}"
        finally:
            if signing_tmp is not None:
                shutil.rmtree(signing_tmp, ignore_errors=True)


# Global patcher engine instance
patcher_engine = PatcherEngine()
