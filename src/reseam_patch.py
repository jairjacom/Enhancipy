"""Patching one app with a Reseam bundle, through the enhancipy-reseam launcher.

Python and the launcher meet only at command-line arguments, JSON lines on
stdout and exit codes (see ``src/launcher``). This module builds the arguments,
reads the typed events into progress and log lines, and turns each exit code
into a message the user can act on.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from src.reseam_runtime import LauncherExit, ReseamRuntime, ReseamRuntimeError

# Where the phases sit on the shared 0..1 patch progress bar (the other engines
# use 0.2 resources, 0.5 patching, 0.8 writing, 0.9 signing).
_PHASE_PROGRESS: Dict[str, Tuple[float, str]] = {
    "OPEN_APK": (0.1, "Opening the APK..."),
    "LOAD_BUNDLES": (0.2, "Loading the patch bundle..."),
    "VALIDATE_PATCHES": (0.3, "Checking patches..."),
    "APPLY_PATCHES": (0.5, "Executing patches..."),
    "WRITE_UNSIGNED_ARTIFACTS": (0.8, "Writing modified files..."),
    "LOAD_SIGNING_KEY": (0.85, "Loading the signing key..."),
    "REWRITE_OUTPUT": (0.88, "Finishing the APK..."),
    "SIGN_ARTIFACTS": (0.9, "Signing APK..."),
}

ENGINE_KEY_FILE = "reseam_engine_key.p12"
ENGINE_KEY_ALIAS = "enhancipy-engine"
# The key never leaves this device and the file is private (0600, in the Termux workspace);
# the password only satisfies PKCS#12. Re-signing builds with the user's keystore is a separate step.
ENGINE_KEY_PASSWORD = "enhancipy-engine"


def ensure_engine_key(key_dir: Path) -> Tuple[Path, str]:
    """The persistent EC P-256 PKCS#12 key the engine signs with, created on first use.

    Raises ReseamRuntimeError (naming keytool) when it cannot be created.
    """
    final = key_dir / ENGINE_KEY_FILE
    if final.exists():
        return final, ENGINE_KEY_PASSWORD
    keytool = shutil.which("keytool")
    if not keytool:
        raise ReseamRuntimeError("keytool was not found. Install it with: pkg install openjdk-17", tool="keytool")
    key_dir.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".engine-key-", dir=key_dir))
    try:
        tmp = work / "key.p12"
        proc = subprocess.run(
            [
                keytool, "-genkeypair", "-alias", ENGINE_KEY_ALIAS, "-keyalg", "EC", "-keysize", "256",
                "-sigalg", "SHA256withECDSA", "-validity", "36500", "-dname", "CN=EnhanciPy engine key",
                "-storetype", "PKCS12", "-keystore", str(tmp),
                "-storepass", ENGINE_KEY_PASSWORD, "-keypass", ENGINE_KEY_PASSWORD,
            ],
            capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
        )
        if proc.returncode != 0 or not tmp.exists():
            tail = (proc.stderr or proc.stdout).strip().splitlines()[-1:] or ["no output"]
            raise ReseamRuntimeError(f"Could not create the engine signing key with keytool: {tail[0]}", tool="keytool")
        os.chmod(tmp, 0o600)
        os.replace(tmp, final)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return final, ENGINE_KEY_PASSWORD


_EXIT_MESSAGE = {
    LauncherExit.PATCH_FAILED: "Patching failed.",
    LauncherExit.USAGE: "EnhanciPy called the patch launcher with arguments it rejected (a bug: share the log).",
    LauncherExit.UNTRUSTED_OR_ENGINE_MISMATCH: "The engine refused this patch bundle (untrusted signer or engine mismatch).",
    LauncherExit.ENGINE_INIT_FAILED: (
        "The Reseam engine could not start. Check it under Configure > Runtime Dependencies."
    ),
    LauncherExit.DOWNLOAD_OR_IO_FAILED: "The patcher hit a download or file error.",
}


@dataclass
class PatchJob:
    apk: Path  # the merged single APK
    bundle: Path
    trusted_key: str
    abi: str
    output: Path
    signing_p12: Path
    signing_password: str
    enabled_ids: Sequence[str] = ()  # patch ids to apply; the caller resolves the bundle's defaults
    disabled_ids: Sequence[str] = ()
    ignore_versions: bool = False
    leave_out_failed: bool = False


def build_patch_args(job: PatchJob) -> List[str]:
    args = [
        "patch",
        "--apk", str(job.apk),
        "--bundle", str(job.bundle),
        "--trust", job.trusted_key,
        "--abi", job.abi,
        "--out", str(job.output),
        "--signing-p12", str(job.signing_p12),
        "--signing-password", job.signing_password,
    ]
    for patch_id in job.enabled_ids:
        args += ["--enable", patch_id]
    for patch_id in job.disabled_ids:
        args += ["--disable", patch_id]
    if job.ignore_versions:
        args.append("--ignore-versions")
    if job.leave_out_failed:
        args.append("--leave-out-failed")
    return args


@dataclass
class _Run:
    """What the event stream said so far."""

    done: int = 0
    applied: int = 0
    skipped: List[str] = field(default_factory=list)  # reason (or id) per skipped patch
    failed: Dict[str, str] = field(default_factory=dict)  # patch id -> reason
    result: Optional[dict] = None
    saw_out_of_memory: bool = False


def _heap_mb(jvm_args: Sequence[str]) -> str:
    for arg in jvm_args:
        m = re.fullmatch(r"-Xmx(\d+)m", arg)
        if m:
            return m.group(1)
    return "?"


def _handle(
    line: str,
    state: _Run,
    on_progress: Optional[Callable[[float, str], None]],
) -> str:
    """Interpret one launcher line; returns the line to show and keep in the log."""
    try:
        data = json.loads(line)
    except ValueError:
        data = None
    if not isinstance(data, dict) or "event" not in data:
        state.saw_out_of_memory |= "OutOfMemoryError" in line
        return line

    kind = data["event"]
    patch_id = str(data.get("id", ""))
    shown = ""
    progress: Optional[Tuple[float, str]] = None
    if kind == "phase":
        progress = _PHASE_PROGRESS.get(str(data.get("phase")))
        shown = f"Phase: {data.get('phase')}"
    elif kind == "patch_started":
        progress = (0.5 + 0.3 * state.done / (state.done + 10), f"Patching {state.done + 1}: {patch_id}")
        shown = ""
    elif kind == "patch_finished":
        status = data.get("status")
        reason = str(data.get("reason") or "")
        state.done += 1
        if status == "failed":
            state.failed[patch_id] = reason
            shown = f"Failed: {patch_id}" + (f" ({reason})" if reason else "")
        elif status == "skipped":
            state.skipped.append(reason or patch_id)
            shown = f"Skipped: {patch_id}" + (f" ({reason})" if reason else "")
        else:
            state.applied += 1
            shown = f"Applied: {patch_id}"
        # The number of patches is not known up front, so the bar creeps from
        # 0.5 towards 0.8 instead of dividing by a total.
        progress = (0.5 + 0.3 * state.done / (state.done + 10), f"Patched {state.done}: {patch_id}")
    elif kind == "log":
        shown = f"{data.get('level', 'WARN')}: {patch_id}: {data.get('message', '')}"
    elif kind == "info":
        shown = str(data.get("message", ""))
    elif kind == "result":
        state.result = data
        shown = f"Result: {data.get('message', '')}"
    if progress and on_progress:
        on_progress(*progress)
    return shown


def _failure_message(code: int, state: _Run, heap_mb: str) -> str:
    detail = str((state.result or {}).get("message") or "")
    failed = dict(state.failed)
    for patch_id in (state.result or {}).get("failed") or []:
        failed.setdefault(str(patch_id), "")

    if state.saw_out_of_memory or "OutOfMemoryError" in detail:
        return f"Patching failed due to Java Out Of Memory Error! (Allocated: {heap_mb}MB)"
    try:
        head = _EXIT_MESSAGE[LauncherExit(code)]
    except (ValueError, KeyError):
        return f"The patcher stopped unexpectedly (exit code {code}). Check the logs for details."
    parts = [head]
    if failed:
        names = ", ".join(f"{pid} ({why})" if why else pid for pid, why in failed.items())
        parts.append(f"Failed patch: {names}")
    if detail:
        parts.append(detail)
    return "\n".join(parts)


def run_patch(
    runtime: ReseamRuntime,
    job: PatchJob,
    jvm_args: Sequence[str],
    log_file: Path,
    on_log: Optional[Callable[[str], None]] = None,
    on_progress: Optional[Callable[[float, str], None]] = None,
) -> Tuple[bool, str]:
    """Run the launcher's patch command. Never raises; returns (ok, message)."""
    if not job.enabled_ids:
        return False, "No patches are enabled for this app, so there is nothing to patch."
    try:
        java, engine_dir, launcher = runtime.prepare(
            progress=lambda m: on_progress(0.05, m) if on_progress else None
        )
    except ReseamRuntimeError as e:
        return False, str(e)
    except OSError as e:
        return False, f"The Reseam engine could not be set up: {e}"

    cmd = runtime.launcher_command(
        java, engine_dir, launcher, *build_patch_args(job), jvm_args=list(jvm_args)
    )
    state = _Run()
    try:
        job.output.parent.mkdir(parents=True, exist_ok=True)
        job.output.unlink(missing_ok=True)  # a stale file must not pass for this run's output
        log_file.parent.mkdir(parents=True, exist_ok=True)
        with open(log_file, "a", encoding="utf-8") as log:
            log.write(f"Executing: {' '.join(cmd)}\n\n")
            proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                text=True, bufsize=1,
            )
            try:
                assert proc.stdout is not None
                for raw in proc.stdout:
                    line = raw.rstrip("\n")
                    if not line.strip():
                        continue
                    shown = _handle(line, state, on_progress)
                    if shown:
                        log.write(shown + "\n")
                        log.flush()
                        if on_log:
                            on_log(shown)
                code = proc.wait()
            finally:
                if proc.poll() is None:  # a callback raised: do not leave the JVM running
                    proc.kill()
                    proc.wait()
    except Exception as e:
        return False, f"Could not run the patch launcher: {e}"

    heap = _heap_mb(jvm_args)
    if code != 0 or state.saw_out_of_memory:
        return False, _failure_message(code, state, heap)
    if not job.output.exists():
        return False, "The launcher reported success but wrote no patched APK. Check the logs for details."
    if state.skipped and not state.applied:
        job.output.unlink(missing_ok=True)  # an unpatched copy must never be offered for install
        return False, f"No patch could be applied to this APK. {state.skipped[0]}"
    note = f" ({state.applied} applied, {len(state.skipped)} skipped)" if state.skipped else ""
    return True, f"Patching completed successfully!{note} Output: {job.output.name}"
