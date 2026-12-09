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
    options: Dict[str, Dict[str, str]] = field(default_factory=dict)  # patch id -> option key -> value text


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
    for patch_id, values in job.options.items():
        for key, text in values.items():
            args += ["--option", patch_id, key, text]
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
    skipped_ids: List[str] = field(default_factory=list)
    applied_ids: List[str] = field(default_factory=list)
    unsupported_option_ids: List[str] = field(default_factory=list)  # applied, but warned an option needs another version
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
            state.skipped_ids.append(patch_id)
            shown = f"Skipped: {patch_id}" + (f" ({reason})" if reason else "")
        else:
            state.applied += 1
            state.applied_ids.append(patch_id)
            shown = f"Applied: {patch_id}"
        # The number of patches is not known up front, so the bar creeps from
        # 0.5 towards 0.8 instead of dividing by a total.
        progress = (0.5 + 0.3 * state.done / (state.done + 10), f"Patched {state.done}: {patch_id}")
    elif kind == "log":
        shown = f"{data.get('level', 'WARN')}: {patch_id}: {data.get('message', '')}"
        if "not supported in this version" in str(data.get("message", "")) and patch_id not in state.unsupported_option_ids:
            state.unsupported_option_ids.append(patch_id)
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
    if (state.result or {}).get("invalid_option") and detail:
        return detail  # the launcher already named the patch and option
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


def _id_list(ids: Sequence[str], limit: int = 4) -> str:
    shown = ", ".join(ids[:limit])
    return shown + (f" and {len(ids) - limit} more" if len(ids) > limit else "")


def _success_message(job: PatchJob, state: _Run) -> str:
    note = f" ({state.applied} applied, {len(state.skipped)} skipped)" if state.skipped else ""
    message = f"Patching completed successfully!{note} Output: {job.output.name}"
    selected = set(job.enabled_ids)
    ran = len(selected & set(state.applied_ids))
    if ran < len(selected):
        message += f"\n{ran} of the {len(selected)} patches you selected were applied."
        if ran * 2 < len(selected):
            message += " Most of your selection did not run, so this build is missing features. Do not rely on it."
    left_out = list(state.failed) or [str(i) for i in (state.result or {}).get("failed") or []]
    if left_out:
        message += f"\nLeft out because they failed: {_id_list(left_out)}"
        message += "\nPatches that depend on a failed patch, or come after it, may not have run either."
    if state.skipped_ids:
        message += f"\nSkipped: {_id_list(state.skipped_ids)}"
    if state.unsupported_option_ids:
        message += (
            f"\n{len(state.unsupported_option_ids)} applied patches have an option this app version does not "
            f"support: {_id_list(state.unsupported_option_ids)}"
        )
    return message


@dataclass
class PatchOutcome:
    ok: bool
    message: str
    engine_failed: bool = False  # the engine itself failed to start or crashed, as opposed to a patch or the bundle failing


def _engine_failed(code: int, state: _Run) -> bool:
    """An engine start-up failure, or an exit code the launcher never uses (a JVM crash or a signal)."""
    if state.saw_out_of_memory or code == LauncherExit.SUCCESS:
        return False
    if code == LauncherExit.ENGINE_INIT_FAILED:
        return True
    return code not in {int(c) for c in LauncherExit}


def run_patch(
    runtime: ReseamRuntime,
    job: PatchJob,
    jvm_args: Sequence[str],
    log_file: Path,
    on_log: Optional[Callable[[str], None]] = None,
    on_progress: Optional[Callable[[float, str], None]] = None,
) -> Tuple[bool, str]:
    """Run the launcher's patch command. Never raises; returns (ok, message)."""
    outcome = run_patch_ex(runtime, job, jvm_args, log_file, on_log, on_progress)
    return outcome.ok, outcome.message


def run_patch_ex(
    runtime: ReseamRuntime,
    job: PatchJob,
    jvm_args: Sequence[str],
    log_file: Path,
    on_log: Optional[Callable[[str], None]] = None,
    on_progress: Optional[Callable[[float, str], None]] = None,
) -> PatchOutcome:
    """Run the launcher's patch command. Never raises."""
    if not job.enabled_ids:
        return PatchOutcome(False, "No patches are enabled for this app, so there is nothing to patch.")
    try:
        java, engine_dir, launcher = runtime.prepare(
            progress=lambda m: on_progress(0.05, m) if on_progress else None
        )
    except ReseamRuntimeError as e:
        return PatchOutcome(False, str(e))
    except OSError as e:
        return PatchOutcome(False, f"The Reseam engine could not be set up: {e}")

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
        return PatchOutcome(False, f"Could not run the patch launcher: {e}")

    heap = _heap_mb(jvm_args)
    if code != 0 or state.saw_out_of_memory:
        return PatchOutcome(False, _failure_message(code, state, heap), _engine_failed(code, state))
    if not job.output.exists():
        return PatchOutcome(False, "The launcher reported success but wrote no patched APK. Check the logs for details.")
    if state.skipped and not state.applied:
        job.output.unlink(missing_ok=True)  # an unpatched copy must never be offered for install
        return PatchOutcome(False, f"No patch could be applied to this APK. {state.skipped[0]}")
    return PatchOutcome(True, _success_message(job, state))


# ------------------------------------------------------------------ inspect

OPTION_TYPES = ("string", "bool", "int", "float", "string_list", "path")


@dataclass
class PatchOption:
    key: str
    title: str
    description: str
    type: str  # one of OPTION_TYPES
    default: Optional[str]  # the bundle's default as the text the launcher accepts
    required: bool = False
    values: List[str] = field(default_factory=list)  # the allowed values; empty = unrestricted
    allows_custom: bool = True


@dataclass
class InspectedPatch:
    id: str
    name: str
    description: str
    default: bool
    hidden: bool
    incompatible: str  # "" = fits the app, "version" = other versions only, "package" = another app
    supported_versions: List[str]
    dependencies: List[str]  # ids of the patches this one pulls in
    options: List[PatchOption]


@dataclass
class Inspection:
    package: str
    version: str
    patches: List[InspectedPatch]

    def by_id(self) -> Dict[str, InspectedPatch]:
        return {p.id: p for p in self.patches}

    def selectable(self) -> List[InspectedPatch]:
        """What the user can choose from: visible patches that are not for another app.

        Hidden patches are dependencies, which the engine pulls in by itself.
        """
        return [p for p in self.patches if not p.hidden and p.incompatible != "package"]

    def default_ids(self, ignore_versions: bool = False) -> List[str]:
        """The patches preselected for this app; version-mismatched ones only when versions are ignored."""
        return [
            p.id for p in self.selectable()
            if p.default and (not p.incompatible or (ignore_versions and p.incompatible == "version"))
        ]

    def pulled_in(self, selected: Sequence[str]) -> List[InspectedPatch]:
        """Patches the engine adds for ``selected``, directly or through other dependencies."""
        index = self.by_id()
        chosen = set(selected)
        found: Dict[str, InspectedPatch] = {}
        pending = [i for i in selected if i in index]
        while pending:
            for dep_id in index[pending.pop()].dependencies:
                dep = index.get(dep_id)
                if dep is not None and dep_id not in chosen and dep_id not in found:
                    found[dep_id] = dep
                    pending.append(dep_id)
        return sorted(found.values(), key=lambda p: p.name.lower())


def _parse_option(raw: dict) -> PatchOption:
    kind = str(raw.get("type", "string"))
    default = raw.get("default")
    return PatchOption(
        key=str(raw["key"]),
        title=str(raw.get("title") or raw["key"]),
        description=str(raw.get("description") or ""),
        type=kind if kind in OPTION_TYPES else "string",
        default=None if default is None else str(default),
        required=bool(raw.get("required")),
        values=[str(v) for v in raw.get("values") or []],
        allows_custom=bool(raw.get("allows_custom", True)),
    )


def parse_inspection(data: dict) -> Inspection:
    patches = [
        InspectedPatch(
            id=str(p["id"]),
            name=str(p.get("name") or p["id"]),
            description=str(p.get("description") or ""),
            default=bool(p.get("default")),
            hidden=bool(p.get("hidden")),
            incompatible=str(p.get("incompatible") or ""),
            supported_versions=[str(v) for v in p.get("supported_versions") or []],
            dependencies=[str(d) for d in p.get("dependencies") or []],
            options=[_parse_option(o) for o in p.get("options") or []],
        )
        for p in data.get("patches") or []
    ]
    return Inspection(str(data.get("package") or ""), str(data.get("version") or ""), patches)


def inspect_bundle(
    runtime: ReseamRuntime,
    apk: Path,
    bundle: Path,
    trusted_key: str,
    abi: str,
    jvm_args: Sequence[str] = ("-Xmx768m",),
    progress: Optional[Callable[[str], None]] = None,
) -> Inspection:
    """The bundle's patches as they apply to ``apk``. Raises ReseamRuntimeError with a user-facing message."""
    java, engine_dir, launcher = runtime.prepare(progress=progress)
    cmd = runtime.launcher_command(
        java, engine_dir, launcher,
        "inspect", "--apk", str(apk), "--bundle", str(bundle), "--trust", trusted_key, "--abi", abi,
        jvm_args=list(jvm_args),
    )
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise ReseamRuntimeError(f"Could not run the patch launcher: {e}")

    answer: Optional[dict] = None
    for line in proc.stdout.splitlines():
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("event") in ("inspect", "result"):
            answer = data
    if proc.returncode == 0 and answer and answer.get("event") == "inspect":
        try:
            return parse_inspection(answer)
        except (KeyError, TypeError, ValueError) as e:
            raise ReseamRuntimeError(f"The launcher's patch list could not be read ({e}).")

    state = _Run(result=answer if answer and answer.get("event") == "result" else None)
    state.saw_out_of_memory = "OutOfMemoryError" in proc.stdout + proc.stderr
    raise ReseamRuntimeError(_failure_message(proc.returncode, state, _heap_mb(jvm_args)))


# ------------------------------------------------------------ option values


def option_text(opt_type: str, value) -> str:
    """A saved option value as the text the launcher parses."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if opt_type == "string_list":
        return ",".join(t.strip() for t in str(value).split(",") if t.strip())
    return str(value)


def typed_default(opt: PatchOption):
    """The bundle default as the Python value the options screen edits."""
    text = opt.default
    if text is None:
        return None
    try:
        if opt.type == "bool":
            return text.strip().lower() == "true"
        if opt.type == "int":
            return int(text)
        if opt.type == "float":
            return float(text)
    except ValueError:
        return None
    return text


# Launcher option type -> the type name the options screen uses (text types default to "String").
_UI_TYPES = {"bool": "Boolean", "int": "Number", "float": "Float", "string_list": "List"}
_LAUNCHER_TYPES = {ui: launcher for launcher, ui in _UI_TYPES.items()}


def option_entries(patch: InspectedPatch) -> List[Dict]:
    """The options of one patch in the shape the options screen edits.

    ``patchName`` carries the patch id (the key selections are stored by) and ``patchLabel`` its name.
    """
    entries = []
    for opt in patch.options:
        default = typed_default(opt)
        entries.append({
            "patchName": patch.id,
            "patchLabel": patch.name,
            "key": opt.key,
            "title": opt.title,
            "description": opt.description,
            "type": _UI_TYPES.get(opt.type, "String"),
            "required": opt.required,
            "default": default,
            "value": default,
            # A fixed set of text values is a menu; a list option's fixed set is a checklist.
            # A bundle that allows custom values gets free text instead.
            "values": {v: v for v in opt.values} if opt.type != "string_list" and opt.values and not opt.allows_custom else {},
            "choices": opt.values if opt.type == "string_list" and not opt.allows_custom else [],
        })
    return entries


def job_options(entries: Sequence[Dict], enabled: Sequence[str]) -> Dict[str, Dict[str, str]]:
    """Option values to send for the enabled patches: only those the user changed from the default."""
    out: Dict[str, Dict[str, str]] = {}
    chosen = set(enabled)
    for entry in entries:
        value = entry.get("value")
        if entry.get("patchName") not in chosen or value is None or value == entry.get("default"):
            continue
        text = option_text(_LAUNCHER_TYPES.get(entry.get("type"), "string"), value)
        out.setdefault(entry["patchName"], {})[entry["key"]] = text
    return out
