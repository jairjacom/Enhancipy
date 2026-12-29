"""Reseam engine runtime: pinned artifacts, our launcher, and a health check.

EnhanciPy never ships the Reseam engine. On first use it fetches the pinned
artifacts (src/reseam_engine_pin.json) from the upstream Maven registries,
checks their SHA-256, unpacks them into ``reseam_runtime/<engine>/`` and
compiles the small launcher in ``src/launcher/`` against them with the
device's own ``javac``. Everything is cached per engine version.
"""

from __future__ import annotations

import enum
import contextlib
import fcntl
import functools
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from src import reseam
from src.utils import DownloadResult, download_file_ex

LAUNCHER_SRC = Path(__file__).resolve().parent / "launcher" / "java"
LAUNCHER_CLASS = "app.enhancipy.launcher.Main"
LIB_NAMES = ("libreseam-sdk-native.so", "libreseam_sdk_native_jni.so")  # the engine looks for both
INSTALL_HINT = "pkg install openjdk-17"

_ABIS = {
    "aarch64": "arm64-v8a",
    "arm64": "arm64-v8a",
    "armv7l": "armeabi-v7a",
    "armv8l": "armeabi-v7a",
    "x86_64": "x86_64",
    "i686": "x86",
    "i386": "x86",
}


class LauncherExit(enum.IntEnum):
    """Exit codes of the launcher. Keep in step with Main.java."""

    SUCCESS = 0
    PATCH_FAILED = 1
    USAGE = 2
    UNTRUSTED_OR_ENGINE_MISMATCH = 3
    ENGINE_INIT_FAILED = 4
    DOWNLOAD_OR_IO_FAILED = 5


_EXIT_TEXT = {
    LauncherExit.PATCH_FAILED: "a patch failed",
    LauncherExit.USAGE: "the launcher was called wrongly (a bug in EnhanciPy)",
    LauncherExit.UNTRUSTED_OR_ENGINE_MISMATCH: "an untrusted bundle or an engine mismatch",
    LauncherExit.ENGINE_INIT_FAILED: "the engine failed to start",
    LauncherExit.DOWNLOAD_OR_IO_FAILED: "a download or file error",
}


class ReseamRuntimeError(Exception):
    """Setup or health problem; the message names the tool or file and is shown to the user.

    ``tool`` is set when a Java tool is the culprit ("java", "javac")."""

    def __init__(self, message: str, tool: str = ""):
        super().__init__(message)
        self.tool = tool


@dataclass
class Check:
    name: str
    ok: bool
    detail: str


@dataclass
class HealthReport:
    checks: List[Check] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return bool(self.checks) and all(c.ok for c in self.checks)

    def summary(self) -> str:
        return "\n".join(f"{'✓' if c.ok else '✗'} {c.name}: {c.detail}" for c in self.checks)


def artifact_url(artifact: Dict) -> str:
    group, name, version = artifact["coordinates"].split(":")
    return (
        f"{artifact['repository'].rstrip('/')}/{group.replace('.', '/')}/{name}/{version}/"
        f"{name}-{version}.{artifact['type']}"
    )


def parse_java_version(text: str) -> Optional[Tuple[int, str]]:
    """(major, version) from `java -version` / `javac -version` output ("1.8.0_302" counts as 8)."""
    m = re.search(r'(?:version\s+"|javac\s+)((\d+)(?:\.(\d+))?[^"\s]*)', text)
    if not m:
        return None
    major = int(m.group(2))
    return (int(m.group(3) or 0) if major == 1 else major), m.group(1)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _default_fetch(url: str, dest: Path, progress: Optional[Callable[[str], None]]) -> bool:
    def on_progress(cur: int, total: int, pct: str) -> None:
        if progress:
            progress(f"Downloading {dest.name}... {pct}")

    return download_file_ex(url, dest, 0, on_progress) == DownloadResult.OK


def _run(cmd: List[str], timeout: int) -> Tuple[int, str, str]:
    try:
        r = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL
        )
    except subprocess.TimeoutExpired:
        return 124, "", f"timed out after {timeout}s"
    except OSError as e:
        return 127, "", str(e)
    return r.returncode, r.stdout, r.stderr


class ReseamRuntime:
    def __init__(
        self,
        workspace_dir: Optional[Path] = None,
        pin: Optional[Dict] = None,
        fetch: Optional[Callable[[str, Path, Optional[Callable[[str], None]]], bool]] = None,
        machine: Optional[str] = None,
        previous: bool = False,
    ):
        self.workspace_dir = workspace_dir or Path(__file__).resolve().parent.parent
        self.root = self.workspace_dir / "reseam_runtime"
        self.full_pin = pin or reseam.load_pin()
        self.pin = self.full_pin
        if previous:
            older = reseam.previous_pin(self.full_pin)
            if older is None:
                raise ReseamRuntimeError("This EnhanciPy has no previous Reseam engine.")
            self.pin = older
        self._fetch = fetch or _default_fetch
        self.machine = machine or platform.machine()
        self.abi = _ABIS.get(self.machine)

    @property
    def engine_dir(self) -> Path:
        return self.root / self.pin["engine"]

    # ------------------------------------------------------------- Java tools

    def _tool_major(self, exe: str, package_hint: str) -> Tuple[str, int, str]:
        path = shutil.which(exe)
        if not path:
            raise ReseamRuntimeError(f"{exe} was not found. Install it with: {package_hint}", tool=exe)
        code, out, err = _run([path, "-version"], 20)
        text = (out + "\n" + err).strip()
        parsed = parse_java_version(text)
        if parsed is None:
            first = text.splitlines()[0] if text else "no output"
            raise ReseamRuntimeError(f"Could not read the version of {exe} ({first}).", tool=exe)
        major, version = parsed
        need = int(self.pin["min_java"])
        if major < need:
            raise ReseamRuntimeError(
                f"{exe} {major} is too old: the Reseam engine needs Java {need} or newer. "
                f"Install it with: {INSTALL_HINT}",
                tool=exe,
            )
        return path, major, version

    def tools(self) -> Tuple[Tuple[str, str], Tuple[str, str]]:
        """((java path, version line), (javac path, version line)), or ReseamRuntimeError naming the missing/old tool."""
        java = self._tool_major("java", INSTALL_HINT)
        javac = self._tool_major("javac", f"{INSTALL_HINT} (the full JDK, not only the runtime)")
        return (java[0], java[2]), (javac[0], javac[2])

    # -------------------------------------------------------------- artifacts

    def _expected_marker(self) -> Dict:
        return {
            "engine": self.pin["engine"],
            "abi": self.abi,
            "sha256": {k: a["sha256"] for k, a in self.pin["artifacts"].items()},
        }

    def _artifacts_ready(self, d: Path) -> bool:
        try:
            marker = json.loads((d / ".verified").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return marker == self._expected_marker() and all(
            (d / f).exists() for f in ("sdk-classes.jar", "patch-sdk.jar", "kotlin-stdlib.jar", f"lib/{LIB_NAMES[0]}", f"lib/{LIB_NAMES[1]}")
        )

    @contextlib.contextmanager
    def _lock(self):
        """One installer at a time across EnhanciPy processes."""
        self.root.mkdir(parents=True, exist_ok=True)
        with open(self.root / ".lock", "a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def ensure_artifacts(self, progress: Optional[Callable[[str], None]] = None) -> Tuple[Path, bool]:
        """(engine dir, downloaded_now). A failure leaves no half-installed cache behind."""
        d = self.engine_dir
        if self._artifacts_ready(d):
            return d, False
        if self.abi is None:
            raise ReseamRuntimeError(f"This device's CPU ({self.machine}) has no Reseam engine library.")
        with self._lock():
            if self._artifacts_ready(d):  # another process finished while we waited
                return d, False
            for leftover in self.root.glob(".tmp-*"):  # a killed run's scratch; engines are pruned after the install
                shutil.rmtree(leftover, ignore_errors=True)
            tmp = Path(tempfile.mkdtemp(prefix=f".tmp-{self.pin['engine']}-", dir=self.root))
            try:
                downloaded: Dict[str, Path] = {}
                for key, art in self.pin["artifacts"].items():
                    url = artifact_url(art)
                    dest = tmp / "dl" / Path(url).name
                    if progress:
                        progress(f"Downloading {dest.name}...")
                    if not self._fetch(url, dest, progress) or not dest.exists():
                        raise ReseamRuntimeError(
                            f"Could not download {dest.name}. Check your network and try again."
                        )
                    got = _sha256(dest)
                    if got != art["sha256"]:
                        raise ReseamRuntimeError(
                            f"{dest.name} does not match its pinned checksum "
                            f"(expected {art['sha256'][:12]}…, got {got[:12]}…). Nothing was installed."
                        )
                    downloaded[key] = dest
                self._unpack(tmp, downloaded)
                (tmp / ".verified").write_text(json.dumps(self._expected_marker()), encoding="utf-8")
                if d.exists():
                    shutil.rmtree(d)
                os.rename(tmp, d)
                self._prune()
            except BaseException:
                shutil.rmtree(tmp, ignore_errors=True)
                raise
        return d, True

    def _prune(self) -> None:
        """Keep the current and the previous engine; remove every other folder."""
        older = reseam.previous_pin(self.full_pin)
        keep = {self.full_pin["engine"], self.pin["engine"], ".lock"} | ({older["engine"]} if older else set())
        for entry in self.root.iterdir():
            if entry.name not in keep:
                shutil.rmtree(entry, ignore_errors=True)

    def _unpack(self, tmp: Path, downloaded: Dict[str, Path]) -> None:
        lib = tmp / "lib"
        lib.mkdir()
        try:
            with zipfile.ZipFile(downloaded["sdk"]) as z:
                with z.open("classes.jar") as src, (tmp / "sdk-classes.jar").open("wb") as out:
                    shutil.copyfileobj(src, out)
                with z.open(f"jni/{self.abi}/{LIB_NAMES[0]}") as src, (lib / LIB_NAMES[0]).open("wb") as out:
                    shutil.copyfileobj(src, out)
        except (KeyError, zipfile.BadZipFile) as e:
            raise ReseamRuntimeError(f"The engine package has an unexpected layout ({e}).")
        os.symlink(LIB_NAMES[0], lib / LIB_NAMES[1])  # both names, one file on disk
        shutil.move(str(downloaded["patch_sdk"]), tmp / "patch-sdk.jar")
        shutil.move(str(downloaded["kotlin_stdlib"]), tmp / "kotlin-stdlib.jar")
        shutil.rmtree(tmp / "dl")

    def classpath(self, d: Path) -> List[Path]:
        return [d / "sdk-classes.jar", d / "patch-sdk.jar", d / "kotlin-stdlib.jar"]

    # --------------------------------------------------------------- launcher

    def _launcher_sources(self) -> List[Path]:
        """The shared sources plus the one directory that matches this engine's SDK signatures."""
        engine = tuple(int(part) for part in self.pin["engine"].split("."))
        api = LAUNCHER_SRC.parent / ("api-1.8" if engine >= (1, 8, 0) else "api-1.0")
        return sorted(LAUNCHER_SRC.rglob("*.java")) + sorted(api.rglob("*.java"))

    def _launcher_id(self) -> str:
        digest = hashlib.sha256()
        for src in self._launcher_sources():
            digest.update(str(src.relative_to(LAUNCHER_SRC.parent)).encode() + b"\0" + src.read_bytes())
        return digest.hexdigest()[:12]

    def ensure_launcher(
        self, d: Path, javac: str, progress: Optional[Callable[[str], None]] = None
    ) -> Tuple[Path, bool]:
        """(launcher dir, compiled_now). Recompiles only when the launcher source changed."""
        out = d / f"launcher-{self._launcher_id()}"
        if (out / ".compiled").exists():
            return out, False
        with self._lock():
            if (out / ".compiled").exists():  # another process compiled it while we waited
                return out, False
            for old in d.glob(".tmp-launcher-*"):
                shutil.rmtree(old, ignore_errors=True)
            if progress:
                progress("Compiling the launcher...")
            tmp = Path(tempfile.mkdtemp(prefix=".tmp-launcher-", dir=d))
            try:
                classes = tmp / "classes"
                classes.mkdir()
                cmd = [
                    javac, "--release", str(self.pin["min_java"]), "-d", str(classes),
                    "-cp", os.pathsep.join(map(str, self.classpath(d))),
                    *map(str, self._launcher_sources()),
                ]
                code, out_text, err_text = _run(cmd, 180)
                if code != 0:
                    tail = "\n".join((out_text + err_text).strip().splitlines()[-8:])
                    raise ReseamRuntimeError(f"Compiling the launcher with javac failed:\n{tail}", tool="javac")
                (tmp / ".compiled").write_text("ok", encoding="utf-8")
                os.rename(tmp, out)
            except BaseException:
                shutil.rmtree(tmp, ignore_errors=True)
                raise
            for old in d.glob("launcher-*"):
                if old != out:
                    shutil.rmtree(old, ignore_errors=True)
        return out, True

    def launcher_command(
        self, java: str, d: Path, launcher: Path, *args: str, jvm_args: Optional[List[str]] = None
    ) -> List[str]:
        cp = [*self.classpath(d), launcher / "classes"]
        return [
            java, "--enable-native-access=ALL-UNNAMED", *(jvm_args or ["-Xmx256m"]),
            f"-Djava.library.path={d / 'lib'}",
            "-cp", os.pathsep.join(map(str, cp)),
            LAUNCHER_CLASS, *args,
        ]

    def prepare(self, progress: Optional[Callable[[str], None]] = None) -> Tuple[str, Path, Path]:
        """(java, engine dir, launcher dir), fetching and compiling whatever is missing.

        Raises ReseamRuntimeError (message names the tool or file) or OSError.
        """
        (java, _), (javac, _) = self.tools()
        d, _ = self.ensure_artifacts(progress)
        launcher, _ = self.ensure_launcher(d, javac, progress)
        return java, d, launcher

    # ----------------------------------------------------------------- health

    def health(self, progress: Optional[Callable[[str], None]] = None, native: bool = True) -> HealthReport:
        """Java, javac, engine files and, unless ``native`` is False, a native self-test. Never raises.

        ``native=False`` is for a host that cannot load the engine's Android library (the CI tracker).
        """
        report = HealthReport()
        engine = self.pin["engine"]
        step = "Java"
        try:
            (java, java_line), (javac, javac_line) = self.tools()
            report.checks.append(Check("Java", True, java_line))
            report.checks.append(Check("javac", True, javac_line))
            step = f"Engine {engine}"
            d, downloaded = self.ensure_artifacts(progress)
            report.checks.append(
                Check(step, True, f"{'downloaded and ' if downloaded else ''}verified, library {self.abi}")
            )
            step = "Launcher"
            launcher, compiled = self.ensure_launcher(d, javac, progress)
            report.checks.append(Check(step, True, "compiled" if compiled else "ready (cached)"))
            if not native:
                return report
            step = "Self-test"
            if progress:
                progress("Running the engine self-test...")
            report.checks.append(self._self_test(java, d, launcher))
        except (ReseamRuntimeError, OSError) as e:
            # A culprit Java tool is reported under its own name, not under the step.
            name = getattr(e, "tool", "") or step
            detail = str(e) if isinstance(e, ReseamRuntimeError) else f"File error: {e}"
            report.checks.append(Check(name, False, detail))
        return report

    def _self_test(self, java: str, d: Path, launcher: Path) -> Check:
        code, out, err = _run(self.launcher_command(java, d, launcher, "health"), 60)
        message = ""
        try:
            message = str(json.loads(out.strip().splitlines()[-1]).get("message", ""))
        except (IndexError, ValueError, AttributeError):
            message = (err.strip().splitlines() or [""])[-1]
        if code == LauncherExit.SUCCESS:
            return Check("Self-test", True, message or "passed")
        try:
            meaning = _EXIT_TEXT.get(LauncherExit(code), f"exit code {code}")
        except ValueError:
            meaning = f"exit code {code}"
        return Check("Self-test", False, f"{meaning}: {message}" if message else meaning)


@functools.lru_cache(maxsize=2)
def get_runtime(previous: bool = False) -> ReseamRuntime:
    """Process-wide runtime, built on first use so importing this module touches nothing."""
    return ReseamRuntime(previous=previous)
