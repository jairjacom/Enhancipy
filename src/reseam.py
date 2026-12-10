"""Reseam sources: recognising them, trusting their signer, checking the engine.

A Reseam source publishes signed ``.reseam`` bundles plus an index
(``patches.json``) that carries the signer's public key. This module holds the
pure rules; ``src/assets.py`` applies them to releases and downloads.
"""

from __future__ import annotations

import json
import re
import tomllib
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ENGINE_RESEAM = "reseam"
BUNDLE_EXT = ".reseam"
BUNDLE_MIMETYPE = b"application/vnd.reseam.bundle"
PIN_FILE = Path(__file__).resolve().parent / "reseam_engine_pin.json"  # under src/: the self-updater ships it

_KEY_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_MAX_MANIFEST_BYTES = 32 * 1024 * 1024


class ReseamRefusal(ValueError):
    """A Reseam bundle or source was refused; the message is shown to the user."""


# --------------------------------------------------------------------- index


@dataclass
class IndexRelease:
    version: str
    prerelease: bool
    url: str
    created_at: str = ""
    description: str = ""


@dataclass
class ReseamIndex:
    name: str
    public_key: str
    releases: List[IndexRelease] = field(default_factory=list)


def parse_index(payload: Any) -> Optional[ReseamIndex]:
    """Parse a Reseam ``patches.json``; None when the payload is not one.

    An index has a bundle section with a 64-hex public key and releases that
    point at ``.reseam`` files. ReVanced and Morphe lists have neither.
    """
    if not isinstance(payload, dict):
        return None
    bundle = payload.get("bundle")
    if not isinstance(bundle, dict):
        return None
    key = bundle.get("public_key")
    if not isinstance(key, str) or not _KEY_RE.match(key):
        return None
    releases: List[IndexRelease] = []
    for item in payload.get("releases") or []:
        if not isinstance(item, dict):
            continue
        url = item.get("download_url")
        version = item.get("version")
        if not isinstance(url, str) or not isinstance(version, str) or not version:
            continue
        if not url.split("?", 1)[0].endswith(BUNDLE_EXT):
            continue
        releases.append(
            IndexRelease(
                version=version,
                prerelease=bool(item.get("prerelease")),
                url=url,
                created_at=str(item.get("created_at") or ""),
                description=str(item.get("description") or ""),
            )
        )
    if not releases:
        return None
    return ReseamIndex(name=str(bundle.get("name") or ""), public_key=key.lower(), releases=releases)


def pick_index_release(index: ReseamIndex, want_prerelease: bool) -> Optional[IndexRelease]:
    """Newest release of the channel: stable skips prereleases, dev takes any."""
    pool = [r for r in index.releases if want_prerelease or not r.prerelease]
    if not pool:
        return None
    return max(pool, key=lambda r: r.created_at)  # ISO timestamps sort as text


# ------------------------------------------------------------ release assets


def bundle_asset(release: Any) -> Optional[Dict[str, Any]]:
    """The ``.reseam`` asset of a GitHub release, if it has one."""
    if not isinstance(release, dict):
        return None
    for asset in release.get("assets") or []:
        if isinstance(asset, dict) and str(asset.get("name", "")).endswith(BUNDLE_EXT):
            return asset
    return None


def index_asset(release: Any) -> Optional[Dict[str, Any]]:
    """The ``patches.json`` index asset of a GitHub release, if it has one."""
    if not isinstance(release, dict):
        return None
    for asset in release.get("assets") or []:
        if isinstance(asset, dict) and asset.get("name") == "patches.json":
            return asset
    return None


def detect_engine(explicit: str, release: Any) -> str:
    """Engine for a release: an explicit source setting wins, then a ``.reseam`` asset.

    Returns "" when nothing says Reseam (existing engines handle the release).
    """
    explicit = (explicit or "").strip().lower()
    if explicit:
        return explicit
    return ENGINE_RESEAM if bundle_asset(release) else ""


# -------------------------------------------------------------- bundle file


@dataclass
class ReseamManifest:
    name: str
    version: str
    engine: str
    public_key: str


def _key_hex(raw: bytes) -> str:
    if len(raw) == 32:
        return raw.hex()
    text = raw.decode("ascii", errors="ignore").strip()
    if _KEY_RE.match(text):
        return text.lower()
    raise ValueError("Reseam bundle has an unreadable signer key.")


def is_reseam_bundle(path: Path) -> bool:
    """True when ``path`` is a ZIP whose first entry marks it as a Reseam bundle."""
    try:
        with zipfile.ZipFile(path) as zf:
            infos = zf.infolist()
            return bool(infos) and infos[0].filename == "mimetype" and zf.read("mimetype").strip() == BUNDLE_MIMETYPE
    except (zipfile.BadZipFile, OSError, KeyError):
        return False


def _read_bundle_files(path: Path) -> Tuple[Dict[str, Any], str]:
    """(manifest.toml as a dict, signer key hex) of a bundle, or ValueError with a user-facing message."""
    if not is_reseam_bundle(path):
        raise ValueError("Not a Reseam patch bundle.")
    try:
        with zipfile.ZipFile(path) as zf:
            info = zf.getinfo("manifest.toml")
            if info.file_size > _MAX_MANIFEST_BYTES:
                raise ValueError("Reseam bundle manifest is too large.")
            manifest = tomllib.loads(zf.read(info).decode("utf-8"))
            key = _key_hex(zf.read("manifest.pubkey"))
    except KeyError as e:
        raise ValueError(f"Reseam bundle is missing {e.args[0]}.")
    except (tomllib.TOMLDecodeError, UnicodeDecodeError):
        raise ValueError("Reseam bundle manifest is not valid.")
    except (zipfile.BadZipFile, OSError):
        raise ValueError("Not a valid Reseam bundle (not a zip archive).")
    return manifest, key


def read_manifest(path: Path) -> ReseamManifest:
    """Read name, version, engine and signer key from a ``.reseam`` bundle.

    Raises ValueError with a user-facing message when the file is not a usable bundle.
    """
    manifest, key = _read_bundle_files(path)
    section = manifest.get("bundle")
    section = section if isinstance(section, dict) else {}
    version = str(section.get("version") or "").strip()
    engine = str(section.get("engine") or "").strip()
    if not version:
        raise ValueError("Reseam bundle manifest has no version.")
    if not engine:
        raise ValueError("Reseam bundle manifest does not declare an engine.")
    return ReseamManifest(
        name=str(section.get("name") or "").strip() or path.stem,
        version=version,
        engine=engine,
        public_key=key,
    )


SUPPORTED_MANIFEST_FORMAT = 1


def _bundle_patches(path: Path) -> List[Dict[str, Any]]:
    """The patch entries of a bundle's manifest, refusing a manifest format this EnhanciPy does not know."""
    manifest, _ = _read_bundle_files(path)
    section = manifest.get("bundle")
    fmt = section.get("format_version") if isinstance(section, dict) else None
    if fmt != SUPPORTED_MANIFEST_FORMAT:
        raise ReseamRefusal(
            f"This patch bundle uses manifest format {fmt!r}, which this EnhanciPy cannot read.\n\n"
            "Update EnhanciPy, then try again."
        )
    return [p for p in manifest.get("patches") or [] if isinstance(p, dict)]


def _packages(patch: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
    """The apps a patch names, or None for a universal patch."""
    compat = patch.get("compatibility")
    if isinstance(compat, dict) and compat.get("kind") == "packages":
        return [e for e in compat.get("packages") or [] if isinstance(e, dict)]
    return None


def bundle_apps(path: Path) -> List[Dict[str, Any]]:
    """Apps a bundle patches, as ``[{"pkgName", "versions"}]`` (same shape as the other engines' lists).

    Versions are the union over the bundle's patches in first-seen order; universal patches
    name no app. Raises ReseamRefusal for a manifest format this EnhanciPy does not know.
    """
    versions: Dict[str, List[str]] = {}
    for patch in _bundle_patches(path):
        for entry in _packages(patch) or []:
            package = entry.get("package")
            if not isinstance(package, str) or not package:
                continue
            seen = versions.setdefault(package, [])
            listed = entry.get("versions")
            for version in listed if isinstance(listed, list) else []:
                if str(version) not in seen:
                    seen.append(str(version))
    return [{"pkgName": pkg, "versions": versions[pkg]} for pkg in sorted(versions)]


def latest_bundle(source_dir: Path) -> Optional[Path]:
    """The newest downloaded ``.reseam`` bundle of a source (several accumulate across updates)."""
    found = list(source_dir.glob(f"Patches-*{BUNDLE_EXT}"))
    return max(found, key=lambda p: p.stat().st_mtime) if found else None


# ------------------------------------------------------------------- engine


def load_pin(path: Path = PIN_FILE) -> dict:
    """The whole engine pin file (engine version, Java floor, pinned artifacts)."""
    return json.loads(path.read_text(encoding="utf-8"))


def load_engine_pin(path: Path = PIN_FILE) -> str:
    """The one tested engine version EnhanciPy uses for its Reseam major line."""
    return str(load_pin(path)["engine"])


def previous_pin(pin: dict) -> Optional[dict]:
    """The engine the last EnhanciPy release shipped, shaped like a whole pin, or None when there is none."""
    prev = pin.get("previous")
    if not isinstance(prev, dict) or not prev.get("engine") or not isinstance(prev.get("artifacts"), dict):
        return None
    return {
        "engine": str(prev["engine"]),
        "min_java": prev.get("min_java", pin["min_java"]),
        "artifacts": prev["artifacts"],
    }


def check_previous_engine(bundle_engine: str, previous: str, what: str = "This patch bundle") -> None:
    """Refuse a bundle the previous engine cannot run: another major line, or newer than the previous engine."""
    bundle, prev = _triple(bundle_engine), _triple(previous)
    if bundle is None or prev is None or bundle[0] != prev[0] or bundle > prev:
        raise ReseamRefusal(
            f"{what} needs Reseam engine {bundle_engine}, but the previous engine is {previous}.\n\n"
            "Use the newest engine for this bundle."
        )


def _triple(v: str) -> Optional[Tuple[int, int, int]]:
    m = re.match(r"^v?(\d+)\.(\d+)(?:\.(\d+))?", v or "")
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)) if m else None


def check_engine(bundle_engine: str, pin: str, what: str = "This patch bundle") -> None:
    """Refuse a bundle another engine major line built, or one newer than the pin.

    A bundle runs on any engine of its own major line, so older or equal
    versions inside the pinned major are fine.
    """
    bundle, tested = _triple(bundle_engine), _triple(pin)
    if tested is None:
        raise ReseamRefusal("EnhanciPy's Reseam engine pin is unreadable. Reinstall or update EnhanciPy.")
    if bundle is None:
        raise ReseamRefusal(f"{what} declares an engine version EnhanciPy cannot read ({bundle_engine!r}).")
    if bundle[0] > tested[0] or (bundle[0] == tested[0] and bundle > tested):
        raise ReseamRefusal(
            f"{what} needs Reseam engine {bundle_engine}, newer than the {pin} this EnhanciPy "
            "is tested with.\n\nUpdate EnhanciPy, then try again."
        )
    if bundle[0] < tested[0]:
        raise ReseamRefusal(
            f"{what} was built for Reseam engine {bundle_engine}, an unsupported engine: "
            f"EnhanciPy runs the {tested[0]}.x line ({pin}).\n\nAsk the source to publish a newer bundle."
        )


# -------------------------------------------------------------------- trust


def short_key(key: str) -> str:
    return f"{key[:8]}…{key[-4:]}" if len(key) > 14 else key


class TrustStore:
    """Signer keys pinned per source: trust on first use, then compared every time."""

    def __init__(self, path: Path):
        self.path = path

    def _load(self) -> Dict[str, str]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}

    def pinned(self, source: str) -> str:
        return self._load().get(source, "")

    def verify(self, source: str, key: str, shipped: str = "") -> None:
        """Pin ``key`` for ``source`` on first sight; refuse a different key later.

        A key shipped with the source's starter entry counts as already trusted,
        so even the first download is checked against it.
        """
        key = key.lower()
        pins = self._load()
        expected = (pins.get(source) or shipped or "").lower()
        if expected and key != expected:
            raise ReseamRefusal(
                f"Refusing the patch bundle from '{source}': it is signed by a different key "
                f"({short_key(key)}) than the one trusted for this source ({short_key(expected)}).\n\n"
                "If the source really changed its key, delete the source and add it again."
            )
        if pins.get(source) != key:
            pins[source] = key
            self.path.write_text(json.dumps(pins, indent=2), encoding="utf-8")

    def forget(self, source: str) -> None:
        pins = self._load()
        if pins.pop(source, None) is not None:
            self.path.write_text(json.dumps(pins, indent=2), encoding="utf-8")
