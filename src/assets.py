"""
Enhancify Assets Management Module
Handles CLI and Patches download, version resolution, CLI argument detection,
Patches JSON parsing (via API or CLI list-patches/list-versions), and CLI caching.
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

from src.config import config
from src.environment import env
from src.sources import (
    SourceInfo,
    has_patch_bundle,
    is_prerelease,
    pick_newest_release,
    pick_stable_release,
    sources_mgr,
    url_on_host,
)
from src import reseam
from src.utils import (
    DownloadResult,
    download_file,
    download_file_ex,
    download_files_parallel,
    format_size,
    run_command,
)
import threading


USER_AGENT = "APKUpdater-3.0.3"
USER_AGENT_GITHUB = "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0.0.0 Mobile Safari/537.36 EdgA/142.0.0.0"


@dataclass
class AssetReleaseInfo:
    source_name: str
    patches_version: str
    patches_ext: str
    patches_url: str
    patches_size: int
    cli_version: str
    cli_url: str
    cli_size: int
    json_url: str = ""
    changelog: str = ""
    extra_assets: Dict[str, Tuple[str, int]] = field(default_factory=dict)
    engine: str = ""  # "reseam" for a Reseam bundle (no CLI jar); "" for the jar engines


@dataclass
class BundleManifest:
    name: str
    version: str
    patcher_version: str
    engine: str = ""  # "reseam" for a Reseam bundle
    signer_key: str = ""


@dataclass
class PatchRelease:
    tag: str
    published: str  # "YYYY-MM-DD", "" if missing
    prerelease: bool
    asset_name: str
    url: str
    size: int


def _version_triple(v: str) -> Optional[Tuple[int, int, int]]:
    """Parse leading major.minor[.patch]; prerelease suffixes are ignored."""
    m = re.match(r"^v?(\d+)\.(\d+)(?:\.(\d+))?", v or "")
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)


def cli_compatible(cli_pv: str, bundle_pv: str) -> bool:
    """Same major patcher version and CLI >= bundle."""
    cli = _version_triple(cli_pv)
    bundle = _version_triple(bundle_pv)
    return cli is not None and bundle is not None and cli[0] == bundle[0] and cli >= bundle


# ---------------------------------------------------------------------------
# CLI `list-patches --with-options` text parsing (source-agnostic).
#
# The CLI indents each option's fields with one tab under "Options:", and
# (only for options with presets) indents each "Possible values:" choice
# with a second tab, formatted as "<value> (<Label>)". Both the official
# ReVanced CLI ("Name:"/no "Key:" line) and other CLI forks used by
# aggregated sources ("Title:"+"Key:") are handled by the same parser below
# since it looks for whichever recognized field labels are actually
# present per option rather than branching on source name -- so any
# current or future source that funnels through this CLI text pipeline
# picks up option presets automatically instead of needing its own fix.
# ---------------------------------------------------------------------------

_CLI_OPTION_FIELD_NAMES = (
    "Title", "Name", "Description", "Required", "Key", "Default",
    "Possible values", "Type",
)

_LIST_VERSIONS_ROW = re.compile(r"^(\S+)(?:\s+\[versionCodes:\s*([^\]]*)\])?\s*\(\d+ patch")


def parse_list_versions(output: str, pkg_name: str, arch: str) -> Dict[str, str]:
    """Parse CLI `list-versions` output for one package.

    Rows look like `452.1.0.53.64 [versionCodes: ARM64_V8A=385811006] (117 patches)`
    under an `INFO: Package name: <pkg>` header. Returns {version: build code
    for `arch` ("" when the row lists none for it)}. "Any" rows are skipped.
    """
    abi_key = arch.upper().replace("-", "_")
    result: Dict[str, str] = {}
    in_pkg = False
    for raw in output.splitlines():
        line = raw.strip()
        header = re.search(r"Package name:\s*(\S+)", line)
        if header:
            in_pkg = header.group(1) == pkg_name
            continue
        if not in_pkg:
            continue
        m = _LIST_VERSIONS_ROW.match(line)
        if not m or m.group(1).lower() == "any":
            continue
        codes = {}
        for part in (m.group(2) or "").split(","):
            k, _, v = part.strip().partition("=")
            if k and v:
                codes[k] = v
        result[m.group(1)] = codes.get(abi_key, "")
    return result


def _normalize_cli_option_type(raw_type: str) -> str:
    t = str(raw_type or "")
    if "List" in t:
        return "StringArray"
    if "Boolean" in t:
        return "Boolean"
    if any(x in t for x in ("Long", "Int", "Float", "Number")):
        return "Number"
    return "String"


def _coerce_cli_default(clean_type: str, default_raw: Optional[str]) -> Any:
    if default_raw is None or default_raw == "":
        return None
    if clean_type == "Boolean":
        return default_raw.strip().lower() == "true"
    if clean_type == "Number":
        try:
            return float(default_raw) if "." in default_raw else int(default_raw)
        except ValueError:
            return default_raw
    if clean_type == "StringArray":
        inner = default_raw.strip().strip("[]")
        return [x.strip().strip('"') for x in inner.split(",") if x.strip()]
    return default_raw


def _extract_cli_options_section(block: str) -> str:
    """Slice out the "Options:" sub-section from a raw patch block, keeping
    original tab indentation (needed to tell option fields apart from
    "Possible values" choices, which are indented one level deeper)."""
    lines = block.split("\n")
    start = None
    for i, l in enumerate(lines):
        if l.rstrip("\r") == "Options:":
            start = i + 1
            break
    if start is None:
        return ""
    section: List[str] = []
    for l in lines[start:]:
        l = l.rstrip("\r")
        if l == "" or l.startswith("\t"):
            section.append(l)
        else:
            break
    return "\n".join(section)


def _split_cli_option_chunks(options_text: str) -> List[str]:
    """Split an options section into per-option chunks, each starting at
    its "\tTitle:" (aggregated-source CLIs) or "\tName:" (official ReVanced
    CLI) line."""
    if not options_text:
        return []
    indices = [m.start() for m in re.finditer(r"^\t(?:Title|Name):", options_text, re.MULTILINE)]
    if not indices:
        return []
    indices.append(len(options_text))
    return [options_text[indices[i]:indices[i + 1]] for i in range(len(indices) - 1)]


def _parse_cli_option_chunk(chunk: str, patch_name: str) -> Dict[str, Any]:
    """Parse one option's raw text chunk into the same option schema used
    by the direct-JSON-API pipeline (title/key/description/required/
    default/type/values), so both pipelines feed identical downstream
    code (patches.py, options_edit.py, SelectDialog)."""
    fields: Dict[str, List[str]] = {}
    current: Optional[str] = None
    for line in chunk.split("\n"):
        matched = False
        if line.startswith("\t"):
            rest = line[1:]
            for fname in _CLI_OPTION_FIELD_NAMES:
                prefix = fname + ":"
                if rest.startswith(prefix):
                    value = rest[len(prefix):]
                    if value.startswith(" "):
                        value = value[1:]
                    fields[fname] = [value]
                    current = fname
                    matched = True
                    break
        if not matched and current is not None:
            fields[current].append(line[1:] if line.startswith("\t") else line)

    def joined(name: str) -> str:
        return "\n".join(fields.get(name, [])).strip("\n")

    title = joined("Title") or joined("Name")
    key = joined("Key") or title.replace(" ", "")
    description = joined("Description").strip() or "No description available"
    required = joined("Required").strip().lower() == "true"
    default_raw = fields.get("Default", [None])[0]
    clean_type = _normalize_cli_option_type(joined("Type"))
    default_val = _coerce_cli_default(clean_type, default_raw)

    values: Dict[str, str] = {}
    for raw_line in fields.get("Possible values", [])[1:]:
        choice = raw_line.strip()
        if not choice:
            continue
        # Split on the FIRST "(" (value) / LAST ")" (label) so labels that
        # themselves contain parens -- e.g. "@color/x (Material You (Neutral))"
        # -- still parse correctly instead of falling through to the
        # raw-line fallback below.
        m = re.match(r"^(.*?)\((.*)\)$", choice)
        if m:
            values[m.group(2)] = m.group(1).strip()
        else:
            values[choice] = choice

    return {
        "patchName": patch_name,
        "key": key,
        "title": title or key,
        "description": description,
        "required": required,
        "default": default_val,
        "type": clean_type,
        "values": values,
    }


def parse_cli_options_block(block: str, patch_name: str) -> List[Dict[str, Any]]:
    """Parse all of a patch's options from its raw `list-patches` text
    block. Returns [] if the patch declares no options."""
    section = _extract_cli_options_section(block)
    return [
        _parse_cli_option_chunk(chunk, patch_name)
        for chunk in _split_cli_option_chunks(section)
    ]


class AssetsManager:
    """Manages CLI jars, Patches bundles, and patches metadata."""

    def __init__(self, workspace_dir: Optional[Path] = None):
        self.workspace_dir = workspace_dir or Path(__file__).resolve().parent.parent
        self.assets_dir = self.workspace_dir / "assets"
        self.cli_cache_dir = self.workspace_dir / "cli_cache"
        self.storage_dir = env.storage_dir
        self._ensure_dirs()
        self._patcher_version_cache: Dict[Tuple[str, int, float], str] = {}
        self.trust = reseam.TrustStore(self.workspace_dir / "reseam_trust.json")
        self.reseam_engine_pin = reseam.load_engine_pin()

    def _ensure_dirs(self) -> None:
        self.assets_dir.mkdir(parents=True, exist_ok=True)
        self.cli_cache_dir.mkdir(parents=True, exist_ok=True)
        self.storage_dir.mkdir(parents=True, exist_ok=True)

    def _get_github_headers(self) -> Dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": USER_AGENT_GITHUB,
        }
        tok = config.get_github_token()
        if tok:
            headers["Authorization"] = f"Bearer {tok}"
        return headers

    def get_patches_extension(self, source_name: str) -> str:
        """Determine file extension (.jar, .rvp, or .mpp)."""
        if source_name == "ReVanced":
            return "rvp"
        if source_name in ("hoo-dles", "MorpheApp", "brossh", "Doom-Patches"):
            return "mpp"
        return "jar"

    def resolve_cli_repo(self, patches_ext: str, source_name: str) -> str:
        """Determine which CLI repo to use based on patch extension and source."""
        if source_name == "ReVanced":
            return "ReVanced/revanced-cli"
        if patches_ext == "rvp":
            return "inotia00/revanced-cli"
        return "MorpheApp/morphe-cli"

    # --- CLI Caching ---

    def get_cached_cli(self, source_name: str, expected_version: str, target_file: Path) -> bool:
        """Check if CLI is in cache when CACHE_CLI is enabled."""
        if not config.is_on("CACHE_CLI"):
            return False

        cache_dir = self.cli_cache_dir / source_name
        cache_json = cache_dir / "cache.json"
        if not cache_json.exists():
            return False

        try:
            data = json.loads(cache_json.read_text(encoding="utf-8"))
            cached_ver = data.get("version")
            cached_file = cache_dir / data.get("filename", "")
            if cached_ver == expected_version and cached_file.exists() and cached_file.stat().st_size > 0:
                target_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(cached_file, target_file)
                return True
        except Exception:
            pass
        return False

    def save_cli_to_cache(self, source_name: str, version: str, downloaded_file: Path) -> None:
        """Save CLI to cache."""
        if not config.is_on("CACHE_CLI"):
            return

        cache_dir = self.cli_cache_dir / source_name
        cache_dir.mkdir(parents=True, exist_ok=True)
        filename = downloaded_file.name

        # Clean old CLI jars
        for old_jar in cache_dir.glob("CLI-*.jar"):
            if old_jar.name != filename:
                old_jar.unlink(missing_ok=True)

        cached_target = cache_dir / filename
        shutil.copy2(downloaded_file, cached_target)

        cache_json = cache_dir / "cache.json"
        cache_json.write_text(
            json.dumps({"version": version, "filename": filename}, indent=2),
            encoding="utf-8",
        )

    # --- Fetch Release Info ---

    @staticmethod
    def _select_github_release(
        data: Any, want_prerelease: bool, require_bundle: bool = False, engine: str = ""
    ) -> Optional[Dict[str, Any]]:
        """Pick the correct release object from a GitHub API payload.

        * Stable mode: ``/releases/latest`` returns a dict — use it directly.
          If a list is given, prefer the first NON-prerelease entry.
        * Pre-release mode: the newest release of ANY channel (see
          ``pick_newest_release``), since a stable cut after the last dev
          build is newer than it.
        * ``require_bundle``: only releases that ship a patches file the source's
          engine (``engine``, "" = auto) can run count, so a release in a format
          we cannot run never shadows an older usable one. A dict without a
          bundle yields None (caller falls back to the list).
        """
        if isinstance(data, dict):
            if require_bundle and not has_patch_bundle(data, engine):
                return None
            if not want_prerelease and is_prerelease(data):
                return None
            return data
        if not isinstance(data, list) or not data:
            return None
        if require_bundle:
            data = [
                r for r in data
                if isinstance(r, dict) and r.get("draft") is not True and has_patch_bundle(r, engine)
            ]
            if not data:
                return None
        if want_prerelease:
            return pick_newest_release(data)
        # Stable: first non-prerelease, else first entry.
        for rel in data:
            if isinstance(rel, dict) and not is_prerelease(rel) and rel.get("draft") is not True:
                return rel
        return data[0] if isinstance(data[0], dict) else None

    def fetch_revanced_custom_api_release(
        self, use_prerelease: bool
    ) -> Optional[Dict[str, Any]]:
        """Fetch ReVanced patches metadata from the official custom API.

        Bash parity with fetch_revanced_custom_api(): returns dict with
        version/download_url/description, or None on failure.
        """
        url = (
            "https://api.revanced.app/v5/patches/prerelease"
            if use_prerelease
            else "https://api.revanced.app/v5/patches"
        )
        try:
            headers: Dict[str, str] = {
                "Accept": "application/json",
                "User-Agent": USER_AGENT_GITHUB,
            }
            tok = config.get_github_token()
            if tok:
                headers["Authorization"] = f"Bearer {tok}"
            r = requests.get(url, headers=headers, timeout=8)
            if r.status_code == 200:
                data = r.json()
                version = (data.get("version") or "").strip()
                download_url = (data.get("download_url") or "").strip()
                if version and download_url:
                    version = version[1:] if version.startswith("v") else version
                    return {
                        "version": version,
                        "download_url": download_url,
                        "description": data.get("description", "") or "",
                    }
        except Exception:
            pass
        return None

    def fetch_latest_cli_release(
        self, cli_repo: str, use_prerelease: bool
    ) -> Optional[Tuple[str, str, int]]:
        """Fetch the latest CLI release as (tag, jar_url, jar_size).

        ``jar_url`` is "" when the release has no jar. Returns None when the
        request fails or no release is found.
        """
        if use_prerelease:
            cli_api_url = f"https://api.github.com/repos/{cli_repo}/releases?per_page=30"
        else:
            cli_api_url = f"https://api.github.com/repos/{cli_repo}/releases/latest"

        try:
            r_cli = requests.get(cli_api_url, headers=self._get_github_headers(), timeout=8)
            if r_cli.status_code != 200:
                return None
            cli_obj = self._select_github_release(r_cli.json(), use_prerelease)
            if not cli_obj:
                return None
            tag = cli_obj.get("tag_name", "") or ""
            if not tag:
                return None
            url = ""
            size = 0
            for asset in cli_obj.get("assets", []):
                name = asset.get("name", "")
                if name.endswith(".jar") and not name.endswith(".asc") and not name.endswith("-sources.jar"):
                    url = asset.get("browser_download_url", "")
                    size = int(asset.get("size", 0))
                    break
            return tag, url, size
        except Exception:
            return None

    # --- Older patch releases (pinned local import) ---

    def fetch_recent_patch_releases(
        self, repo: str, want_prerelease: bool, limit: int = 5, host: str = ""
    ) -> Optional[List[PatchRelease]]:
        """Return the newest ``limit`` releases of ``repo`` shipping a .mpp file.

        Only releases whose prerelease flag matches ``want_prerelease`` are kept.
        Returns None when the request fails; an empty list means no match.
        A Forgejo ``host`` is asked instead of GitHub, with no token, and also
        offers ``.reseam`` bundles; a file served from any other site is skipped.
        """
        if host:
            url = f"{host}/api/v1/repos/{repo}/releases?limit=50"
            headers = {"Accept": "application/json", "User-Agent": USER_AGENT_GITHUB}
            exts: Tuple[str, ...] = (".mpp", reseam.BUNDLE_EXT)
        else:
            url = f"https://api.github.com/repos/{repo}/releases?per_page=100"
            headers = self._get_github_headers()
            exts = (".mpp",)
        try:
            r = requests.get(url, headers=headers, timeout=8)
            if r.status_code != 200:
                return None
            payload = r.json()
        except Exception:
            return None
        if not isinstance(payload, list):
            return None

        found: List[PatchRelease] = []
        for rel in payload:
            if not isinstance(rel, dict) or rel.get("draft") is True:
                continue
            if is_prerelease(rel) != want_prerelease:
                continue
            asset = next(
                (
                    a for a in (rel.get("assets") or [])
                    if isinstance(a, dict)
                    and str(a.get("name", "")).endswith(exts)
                    and (not host or url_on_host(a.get("browser_download_url", ""), host))
                ),
                None,
            )
            if asset is None:
                continue
            found.append(
                PatchRelease(
                    tag=rel.get("tag_name", "") or "",
                    published=(rel.get("published_at") or "")[:10],
                    prerelease=is_prerelease(rel),
                    asset_name=asset["name"],
                    url=asset.get("browser_download_url", "") or "",
                    size=int(asset.get("size") or 0),
                )
            )
            if len(found) >= limit:
                break
        return found

    def download_patch_release(
        self,
        rel: PatchRelease,
        progress_callback: Optional[Callable[[int, int, str], None]] = None,
    ) -> Optional[Path]:
        """Download ``rel``'s .mpp into a single scratch dir outside assets/.

        The dir is wiped first, so at most one download lingers.
        """
        target_dir = Path(tempfile.gettempdir()) / "enhancipy-releases"
        shutil.rmtree(target_dir, ignore_errors=True)
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / rel.asset_name
        result = download_file_ex(rel.url, target, rel.size, progress_callback)
        return target if result == DownloadResult.OK else None

    # --- Local (imported) patch bundles ---

    def read_bundle_manifest(self, path: Path) -> BundleManifest:
        """Read Name/Version/Patcher-Version from a bundle's JAR manifest."""
        if reseam.is_reseam_bundle(path):
            rm = reseam.read_manifest(path)
            reseam.check_engine(rm.engine, self.reseam_engine_pin)
            return BundleManifest(
                name=rm.name,
                version=rm.version,
                patcher_version=rm.engine,
                engine=reseam.ENGINE_RESEAM,
                signer_key=rm.public_key,
            )
        try:
            with zipfile.ZipFile(path) as zf:
                try:
                    raw = zf.read("META-INF/MANIFEST.MF")
                except KeyError:
                    raise ValueError("Patch file has no manifest (META-INF/MANIFEST.MF).")
        except (zipfile.BadZipFile, OSError):
            raise ValueError("Not a valid patch file (not a zip archive).")

        attrs: Dict[str, str] = {}
        last = ""
        for line in raw.decode("utf-8", errors="replace").splitlines():
            if line.startswith(" "):
                if last:
                    attrs[last] += line[1:]
                continue
            key, sep, value = line.partition(": ")
            if sep:
                attrs[key] = value
                last = key
            else:
                last = ""
        version = attrs.get("Version", "").strip()
        if not version:
            raise ValueError("Patch file manifest has no Version.")
        return BundleManifest(
            name=attrs.get("Name", "").strip() or path.stem,
            version=version,
            patcher_version=attrs.get("Patcher-Version", "").strip(),
        )

    def cli_patcher_version(self, jar: Path) -> str:
        """Patcher version embedded in a Morphe CLI jar ("" if unreadable). Cached."""
        try:
            st = jar.stat()
            key = (str(jar), st.st_size, st.st_mtime)
        except OSError:
            return ""
        cached = self._patcher_version_cache.get(key)
        if cached is not None:
            return cached
        result = ""
        try:
            with zipfile.ZipFile(jar) as zf:
                text = zf.read("app/morphe/patcher/version.properties").decode("utf-8", errors="replace")
            for line in text.splitlines():
                if line.startswith("version="):
                    result = line[len("version="):].strip()
                    break
        except Exception:
            result = ""
        self._patcher_version_cache[key] = result
        return result

    def select_cli_for_bundle(self, bundle_patcher_version: str) -> Tuple[Optional[Path], bool]:
        """Pick the CLI jar for a bundle: (jar, compatible). (None, False) if no usable CLI."""
        cands: List[Tuple[Path, str, Tuple[int, int, int], float]] = []
        for jar in self.assets_dir.glob("CLI-*.jar"):
            pv = self.cli_patcher_version(jar)
            triple = _version_triple(pv)
            if triple is None:
                continue
            try:
                mtime = jar.stat().st_mtime
            except OSError:
                continue
            cands.append((jar, pv, triple, mtime))
        if not cands:
            return None, False
        if not bundle_patcher_version:
            return max(cands, key=lambda c: c[3])[0], True
        compatible = [c for c in cands if cli_compatible(c[1], bundle_patcher_version)]
        if compatible:
            return max(compatible, key=lambda c: (c[2], c[3]))[0], True
        return max(cands, key=lambda c: (c[2], c[3]))[0], False

    def adopt_cached_cli_for_bundle(self, bundle_patcher_version: str) -> Optional[Path]:
        """Copy a compatible CLI from cli_cache/ into assets/. Returns its assets path."""
        best: Optional[Tuple[Tuple[int, int, int], Path]] = None
        for jar in self.cli_cache_dir.glob("*/CLI-*.jar"):
            pv = self.cli_patcher_version(jar)
            if not cli_compatible(pv, bundle_patcher_version):
                continue
            triple = _version_triple(pv)
            if triple is not None and (best is None or triple > best[0]):
                best = (triple, jar)
        if best is None:
            return None
        target = self.assets_dir / best[1].name
        if not target.exists():
            shutil.copy2(best[1], target)
        return target

    def stage_local_bundle(self, src: Path, source_name: str, manifest: BundleManifest) -> Path:
        """Copy an imported bundle to assets/<source>/Patches-<tag>.mpp, dropping old bundles."""
        dest_dir = self.assets_dir / source_name
        if src.resolve().parent == dest_dir.resolve():
            raise ValueError("Pick a patch file outside the EnhanciPy assets folder.")
        is_reseam = manifest.engine == reseam.ENGINE_RESEAM
        if is_reseam:
            # Before the old bundle is dropped: a different key than the one
            # pinned for this name must leave the current bundle intact.
            self.trust.verify(source_name, manifest.signer_key)
        dest_dir.mkdir(parents=True, exist_ok=True)
        for old in dest_dir.glob("Patches-*"):
            old.unlink(missing_ok=True)
        tag = manifest.version if manifest.version.startswith("v") else f"v{manifest.version}"
        dest = dest_dir / f"Patches-{tag}.{'reseam' if is_reseam else 'mpp'}"
        # copyfile (not copy2): fresh mtime keeps newest-mtime selection correct.
        shutil.copyfile(src, dest)
        return dest

    def remove_local_bundle(self, source_name: str) -> None:
        """Delete assets/<source>/ of an imported source."""
        if not source_name or "/" in source_name:
            return
        self.trust.forget(source_name)
        shutil.rmtree(self.assets_dir / source_name, ignore_errors=True)

    def local_release_info(self, source_name: str) -> Optional[AssetReleaseInfo]:
        """Offline release info for an imported source (no network, no downloads)."""
        local = sources_mgr.get_local_source(source_name)
        if not local:
            return None
        is_reseam = local.engine == reseam.ENGINE_RESEAM
        ext = "reseam" if is_reseam else "mpp"
        bundles = sorted(
            (self.assets_dir / source_name).glob(f"Patches-*.{ext}"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if not bundles:
            return None
        cli_version = ""
        if not is_reseam:
            cli, _ = self.select_cli_for_bundle(local.patcher_version)
            if cli is None:
                return None
            cli_version = cli.stem.removeprefix("CLI-")
        return AssetReleaseInfo(
            source_name=source_name,
            patches_version=bundles[0].stem.removeprefix("Patches-"),
            patches_ext=ext,
            patches_url="",
            patches_size=0,
            cli_version=cli_version,
            cli_url="",
            cli_size=0,
            engine=reseam.ENGINE_RESEAM if is_reseam else "",
        )

    def fetch_source_release_info(self, source_name: str) -> Optional[AssetReleaseInfo]:
        """Fetch patch and CLI release metadata from GitHub or custom API."""
        if sources_mgr.get_local_source(source_name):
            return self.local_release_info(source_name)

        src_info = sources_mgr.get_source(source_name)
        if not src_info:
            return None

        headers = self._get_github_headers()
        use_prerelease = config.is_on("USE_PRE_RELEASE")
        # Channel of the patches release actually chosen; defaults to the toggle
        # (custom API / GitLab paths) and is refined from the GitHub release below.
        chosen_prerelease = use_prerelease

        # 1. Fetch Patches info
        repo = src_info.repository

        changelog = ""
        patches_ver = ""
        patches_url = ""
        patches_size = 0
        patches_ext = self.get_patches_extension(source_name)
        extra_assets = {}
        engine = ""
        index_urls: List[str] = []

        patches_resolved_via_custom_api = False

        # ReVanced: prefer the official custom API (GitHub repo may 404 and
        # the custom API is the source of truth for stable/prerelease).
        if source_name == "ReVanced":
            custom = self.fetch_revanced_custom_api_release(use_prerelease)
            if custom:
                patches_ver = custom["version"]
                patches_url = custom["download_url"]
                changelog = custom["description"]
                patches_size = 0  # custom API gives no size; verified post-download
                patches_ext = "mpp" if patches_url.endswith(".mpp") else "rvp"
                patches_resolved_via_custom_api = True

        if not patches_resolved_via_custom_api:
            headers = {"Accept": "application/json", "User-Agent": USER_AGENT_GITHUB} if src_info.host else headers
            if src_info.host:
                patches_api_url = f"{src_info.host}/api/v1/repos/{repo}/releases?limit=30"
            elif use_prerelease:
                patches_api_url = f"https://api.github.com/repos/{repo}/releases?per_page=30"
            else:
                patches_api_url = f"https://api.github.com/repos/{repo}/releases/latest"

            try:
                r = requests.get(patches_api_url, headers=headers, timeout=8)
                if r.status_code == 200:
                    data = r.json()
                    if src_info.host:
                        # Forgejo flags dev builds by tag only: pick like the tag list does.
                        release_obj = (
                            pick_newest_release(data, require_bundle=True, engine=src_info.engine)
                            if use_prerelease
                            else pick_stable_release(data, src_info.engine)
                        )
                    else:
                        release_obj = self._select_github_release(
                            data, use_prerelease, require_bundle=True, engine=src_info.engine
                        )
                    if release_obj is None and not use_prerelease and not src_info.host:
                        # /releases/latest has no bundle we can run (e.g. a source
                        # that moved to a newer format): walk the release list.
                        r_list = requests.get(
                            f"https://api.github.com/repos/{repo}/releases?per_page=30",
                            headers=headers,
                            timeout=8,
                        )
                        if r_list.status_code == 200:
                            release_obj = self._select_github_release(
                                r_list.json(), False, require_bundle=True, engine=src_info.engine
                            )
                    if release_obj:
                        chosen_prerelease = is_prerelease(release_obj)
                        patches_ver = release_obj.get("tag_name", "") or ""
                        changelog = release_obj.get("body", "") or ""
                        engine = reseam.detect_engine(src_info.engine, release_obj)

                        if engine == reseam.ENGINE_RESEAM:
                            bundle = reseam.bundle_asset(release_obj)
                            if bundle and (
                                not src_info.host
                                or url_on_host(bundle.get("browser_download_url", ""), src_info.host)
                            ):
                                patches_ext = "reseam"
                                patches_url = bundle.get("browser_download_url", "") or ""
                                patches_size = int(bundle.get("size", 0))
                                idx_asset = reseam.index_asset(release_obj) or {}
                                idx_url = idx_asset.get("browser_download_url") or ""
                                if src_info.host and not url_on_host(idx_url, src_info.host):
                                    idx_url = ""
                                index_urls = [idx_url or src_info.json_url]
                        else:
                            for asset in release_obj.get("assets", []):
                                name = asset.get("name", "")
                                dl_url = asset.get("browser_download_url", "")
                                sz = int(asset.get("size", 0))

                                if name.endswith(".asc") or name.endswith(".json") or any(x in name.lower() for x in ["sha256", "sha1", "md5", "checksum"]):
                                    continue

                                # Detect actual extension if different
                                for ext_candidate in ["mpp", "rvp", "jar"]:
                                    if name.endswith(f".{ext_candidate}"):
                                        if src_info.host and not url_on_host(dl_url, src_info.host):
                                            break
                                        patches_ext = ext_candidate
                                        patches_url = dl_url
                                        patches_size = sz
                                        break
                                else:
                                    extra_assets[name] = (dl_url, sz)

                        if not patches_url:
                            # The release has no file for the engine this source uses
                            # (e.g. an explicit engine override): it is not usable.
                            patches_ver = ""
                            changelog = ""
                elif r.status_code == 404 and not src_info.host:
                    # GitLab fallback (explicit id or repo path as project id)
                    gl_id = src_info.gitlab_id or repo.replace("/", "%2F")
                    gl_url = f"https://gitlab.com/api/v4/projects/{gl_id}/releases"
                    try:
                        gl_r = requests.get(gl_url, headers={"Accept": "application/json"}, timeout=8)
                        if gl_r.status_code == 200:
                            gl_data = gl_r.json()
                            if gl_data and isinstance(gl_data, list):
                                patches_ver = gl_data[0].get("tag_name", "") or ""
                                changelog = gl_data[0].get("description", "") or ""
                    except Exception:
                        pass
            except Exception:
                pass

            # Last resort for ReVanced: custom API fallback (bash parity).
            if not patches_ver and source_name == "ReVanced":
                custom = self.fetch_revanced_custom_api_release(use_prerelease)
                if custom:
                    patches_ver = custom["version"]
                    patches_url = custom["download_url"]
                    changelog = custom["description"]
                    patches_size = 0
                    patches_ext = "mpp" if patches_url.endswith(".mpp") else "rvp"
        index = None
        if not patches_ver and src_info.engine in ("", reseam.ENGINE_RESEAM) and src_info.json_url:
            # No GitHub release: the source's index link may itself be a Reseam index.
            index = self._fetch_reseam_index([src_info.json_url])
            entry = reseam.pick_index_release(index, use_prerelease) if index else None
            if entry and (not src_info.host or url_on_host(entry.url, src_info.host)):
                engine = reseam.ENGINE_RESEAM
                patches_ver = entry.version
                patches_url = entry.url
                patches_ext = "reseam"
                changelog = entry.description

        if engine == reseam.ENGINE_RESEAM:
            if not patches_ver or not patches_url:
                return None
            return self._reseam_release_info(
                src_info, patches_ver, patches_url, patches_size, changelog, index_urls, index
            )

        # Effective JSON URL follows the chosen release's channel (main <-> dev).
        effective_json_url = sources_mgr.get_effective_json_url(
            source_name, src_info.json_url or "", chosen_prerelease
        )

        if not patches_ver:
            return None

        # 2. Fetch CLI info (channel-aware: filter prereleases when enabled)
        cli_repo = self.resolve_cli_repo(patches_ext, source_name)
        cli_ver = ""
        cli_url = ""
        cli_size = 0
        cli_rel = self.fetch_latest_cli_release(cli_repo, use_prerelease)
        if cli_rel:
            cli_ver, cli_url, cli_size = cli_rel

        if not patches_ver or not cli_ver:
            return None

        # Write bash compatible .data files
        src_dir = self.assets_dir / source_name
        src_dir.mkdir(parents=True, exist_ok=True)
        data_lines = [
            f"PATCHES_VERSION='{patches_ver}'",
            f"PATCHES_EXT='{patches_ext}'",
            f"PATCHES_URL='{patches_url}'",
            f"PATCHES_SIZE='{patches_size}'",
        ]
        if effective_json_url:
            data_lines.append(f"JSON_URL='{effective_json_url}'")
        (src_dir / ".data").write_text("\n".join(data_lines) + "\n", encoding="utf-8")

        cli_data_lines = [
            f"CLI_VERSION='{cli_ver}'",
            f"CLI_URL='{cli_url}'",
            f"CLI_SIZE='{cli_size}'",
        ]
        (self.assets_dir / ".data").write_text("\n".join(cli_data_lines) + "\n", encoding="utf-8")

        return AssetReleaseInfo(
            source_name=source_name,
            patches_version=patches_ver,
            patches_ext=patches_ext,
            patches_url=patches_url,
            patches_size=patches_size,
            cli_version=cli_ver,
            cli_url=cli_url,
            cli_size=cli_size,
            json_url=effective_json_url,
            changelog=changelog,
            extra_assets=extra_assets,
        )

    # --- Reseam sources ---

    def reseam_bundle_path(self, info: AssetReleaseInfo) -> Path:
        return self.assets_dir / info.source_name / f"Patches-{info.patches_version}.{info.patches_ext}"

    @staticmethod
    def _fetch_reseam_index(urls: List[str]) -> Optional[reseam.ReseamIndex]:
        """First of ``urls`` serving a Reseam index. No GitHub token goes out: these hosts need not be GitHub."""
        for url in urls:
            if not url:
                continue
            try:
                r = requests.get(url, headers={"User-Agent": USER_AGENT_GITHUB}, timeout=15)
                if r.status_code == 200:
                    index = reseam.parse_index(r.json())
                    if index:
                        return index
            except (requests.RequestException, ValueError):
                continue
        return None

    def _reseam_release_info(
        self,
        src_info: SourceInfo,
        version: str,
        url: str,
        size: int,
        changelog: str,
        index_urls: List[str],
        index: Optional[reseam.ReseamIndex] = None,
    ) -> AssetReleaseInfo:
        """Release info for a Reseam bundle. The index's signer key is checked now,
        before any download; the bundle's own key is checked after it (``verify_reseam_bundle``)."""
        index = index or self._fetch_reseam_index(index_urls)
        if index:
            self.trust.verify(src_info.source, index.public_key, src_info.public_key)
        return AssetReleaseInfo(
            source_name=src_info.source,
            patches_version=version,
            patches_ext="reseam",
            patches_url=url,
            patches_size=size,
            cli_version="",
            cli_url="",
            cli_size=0,
            changelog=changelog,
            engine=reseam.ENGINE_RESEAM,
        )

    def _download_reseam(
        self,
        info: AssetReleaseInfo,
        progress_callback: Optional[Callable[[str, int, int, str], None]],
        cancel_event: Optional[threading.Event],
        file_start_callback: Optional[Callable[[str, int], None]],
    ) -> DownloadResult:
        """Download the one bundle file; a Reseam source has no CLI jar."""
        target = self.reseam_bundle_path(info)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and (info.patches_size <= 0 or target.stat().st_size == info.patches_size):
            return DownloadResult.OK
        if cancel_event is not None and cancel_event.is_set():
            return DownloadResult.CANCELLED
        label = target.name
        if file_start_callback:
            file_start_callback(label, info.patches_size)

        def prog(cur, tot, pct):
            if progress_callback:
                progress_callback(label, cur, tot, pct)

        return download_file_ex(info.patches_url, target, info.patches_size, prog, cancel_event=cancel_event)

    def verify_reseam_bundle(self, info: AssetReleaseInfo) -> reseam.ReseamManifest:
        """Check a downloaded bundle before anything runs it: signer key, then engine.

        A refused bundle is deleted. Raises ``ReseamRefusal`` with a user-facing message.
        """
        path = self.reseam_bundle_path(info)
        src = sources_mgr.get_source(info.source_name)
        shipped = src.public_key if src else ""
        try:
            manifest = reseam.read_manifest(path)
            self.trust.verify(info.source_name, manifest.public_key, shipped)
            reseam.check_engine(
                manifest.engine, self.reseam_engine_pin, what=f"The '{info.source_name}' patch bundle"
            )
        except reseam.ReseamRefusal:
            path.unlink(missing_ok=True)
            raise
        except ValueError as e:
            path.unlink(missing_ok=True)
            raise reseam.ReseamRefusal(f"The '{info.source_name}' patch bundle is not usable: {e}") from e
        return manifest

    def download_assets(
        self,
        info: AssetReleaseInfo,
        progress_callback: Optional[Callable[[str, int, int, str], None]] = None,
        cancel_event: Optional[threading.Event] = None,
        file_start_callback: Optional[Callable[[str, int], None]] = None,
        use_parallel: bool = True,
    ) -> DownloadResult:
        """Download CLI and Patches binaries with progress tracking.

        progress_callback(label, current, total, pct)
        file_start_callback(label, size) — fired when a new file begins downloading

        When aria2c is available and network acceleration is enabled, BOTH
        files are downloaded at the same time (classic downloadBatchAria2c
        parity) so the UI can show both gauges simultaneously.
        """
        if info.engine == reseam.ENGINE_RESEAM:
            return self._download_reseam(info, progress_callback, cancel_event, file_start_callback)

        src_dir = self.assets_dir / info.source_name
        src_dir.mkdir(parents=True, exist_ok=True)

        target_patches = src_dir / f"Patches-{info.patches_version}.{info.patches_ext}"
        target_cli = self.assets_dir / f"CLI-{info.cli_version}.jar"

        # -------------------------------------------------- pending detection
        def _cli_ready() -> bool:
            if target_cli.exists() and (
                info.cli_size <= 0 or target_cli.stat().st_size == info.cli_size
            ):
                return True
            if self.get_cached_cli(info.source_name, info.cli_version, target_cli):
                return target_cli.exists()
            return False

        def _patches_ready() -> bool:
            return target_patches.exists() and (
                info.patches_size <= 0
                or target_patches.stat().st_size == info.patches_size
            )

        pending: List[Tuple[str, str, Path, int]] = []  # (label, url, path, size)
        if not _cli_ready():
            pending.append(
                (f"CLI-{info.cli_version}.jar", info.cli_url, target_cli, info.cli_size)
            )
        if not _patches_ready():
            pending.append(
                (
                    f"Patches-{info.patches_version}.{info.patches_ext}",
                    info.patches_url,
                    target_patches,
                    info.patches_size,
                )
            )

        if not pending:
            return DownloadResult.OK

        aria2_parallel = (
            use_parallel
            and not config.is_on("DISABLE_NETWORK_ACCELERATION")
            and shutil.which("aria2c") is not None
            and len(pending) >= 2
        )

        if aria2_parallel:
            # ---------------- simultaneous aria2c batch (classic parity) ----
            if cancel_event is not None and cancel_event.is_set():
                return DownloadResult.CANCELLED
            labels = [p[0] for p in pending]
            if file_start_callback:
                for label, _url, _path, size in pending:
                    file_start_callback(label, size)

            results = download_files_parallel(
                [(url, path, size) for _label, url, path, size in pending],
                labels,
                progress_callback=progress_callback,
                cancel_event=cancel_event,
            )
            if any(r == DownloadResult.CANCELLED for r in results.values()):
                return DownloadResult.CANCELLED

            cli_label = f"CLI-{info.cli_version}.jar"
            patches_label = f"Patches-{info.patches_version}.{info.patches_ext}"
            cli_ok = results.get(cli_label) == DownloadResult.OK
            patches_ok = results.get(patches_label) == DownloadResult.OK
            if cli_ok:
                self.save_cli_to_cache(info.source_name, info.cli_version, target_cli)
            return DownloadResult.OK if (cli_ok and patches_ok) else DownloadResult.ERROR

        # --------------------------------------- sequential (CLI then Patches)
        # 1. Check or download CLI
        cli_label = f"CLI-{info.cli_version}.jar"
        cli_ok = False
        if target_cli.exists() and (info.cli_size <= 0 or target_cli.stat().st_size == info.cli_size):
            cli_ok = True
        elif self.get_cached_cli(info.source_name, info.cli_version, target_cli):
            cli_ok = True
        else:
            if cancel_event is not None and cancel_event.is_set():
                return DownloadResult.CANCELLED
            if file_start_callback:
                file_start_callback(cli_label, info.cli_size)

            def cli_prog(cur, tot, pct):
                if progress_callback:
                    progress_callback(cli_label, cur, tot, pct)

            result = download_file_ex(
                info.cli_url, target_cli, info.cli_size, cli_prog, cancel_event=cancel_event
            )
            if result == DownloadResult.CANCELLED:
                return DownloadResult.CANCELLED
            if result == DownloadResult.OK:
                self.save_cli_to_cache(info.source_name, info.cli_version, target_cli)
                cli_ok = True

        if not cli_ok:
            return DownloadResult.ERROR

        # 2. Check or download Patches
        patches_label = f"Patches-{info.patches_version}.{info.patches_ext}"
        patches_ok = False
        if target_patches.exists() and (
            info.patches_size <= 0 or target_patches.stat().st_size == info.patches_size
        ):
            patches_ok = True
        else:
            if cancel_event is not None and cancel_event.is_set():
                return DownloadResult.CANCELLED
            if file_start_callback:
                file_start_callback(patches_label, info.patches_size)

            def patch_prog(cur, tot, pct):
                if progress_callback:
                    progress_callback(patches_label, cur, tot, pct)

            result = download_file_ex(
                info.patches_url,
                target_patches,
                info.patches_size,
                patch_prog,
                cancel_event=cancel_event,
            )
            if result == DownloadResult.CANCELLED:
                return DownloadResult.CANCELLED
            if result == DownloadResult.OK:
                patches_ok = True

        return DownloadResult.OK if patches_ok else DownloadResult.ERROR

    # --- CLI Capability Detection ---

    def detect_cli_capabilities(self, cli_jar: Path) -> Dict[str, Any]:
        """Detect supported arguments by invoking `java -jar <cli> patch --help`."""
        unsigned = False
        riplib = False
        striplibs = False
        bytecode_mode = False

        if cli_jar.exists() and shutil.which("java"):
            code, out, err = run_command(["java", "-jar", str(cli_jar), "patch", "--help"], timeout=20)
            full_out = (out + "\n" + err).lower()
            if "--unsigned" in full_out:
                unsigned = True
            if "--rip-lib" in full_out:
                riplib = True
            if "--striplibs" in full_out:
                striplibs = True
            if "--bytecode-mode" in full_out:
                bytecode_mode = True

        config.save_cli_capabilities(cli_jar.name, unsigned, riplib, striplibs, bytecode_mode)
        return {
            "cli_jar": cli_jar.name,
            "unsigned": unsigned,
            "riplib": riplib,
            "striplibs": striplibs,
            "bytecode_mode": bytecode_mode,
        }

    # --- Patches JSON Parsing ---

    def parse_patches_json_from_api(self, json_url: str, target_file: Path) -> Optional[List[Dict[str, Any]]]:
        """Fetch and parse patches metadata from direct JSON URL."""
        try:
            r = requests.get(json_url, headers={"User-Agent": USER_AGENT_GITHUB}, timeout=10)
            if r.status_code != 200:
                return None
            data = r.json()
            patches_list = data if isinstance(data, list) else data.get("patches", [])
            if not patches_list:
                return None

            packages_map: Dict[Optional[str], Dict[str, Any]] = {}

            for p in patches_list:
                name = p.get("name", "")
                desc = (p.get("description") or "No description available").replace("\n", " ").strip()
                use = bool(p.get("use", p.get("default", True)))
                comp_pkgs = p.get("compatiblePackages", [])

                # Options parsing
                raw_options = p.get("options", [])
                parsed_options = []
                if raw_options:
                    for opt in raw_options:
                        opt_type = opt.get("type", "String")
                        if "List" in str(opt_type):
                            clean_type = "StringArray"
                        elif "Boolean" in str(opt_type):
                            clean_type = "Boolean"
                        elif any(x in str(opt_type) for x in ["Long", "Int", "Float", "Number"]):
                            clean_type = "Number"
                        else:
                            clean_type = "String"

                        parsed_options.append({
                            "patchName": name,
                            "key": opt.get("key", ""),
                            "title": opt.get("title", opt.get("name", opt.get("key", ""))),
                            "description": opt.get("description", ""),
                            "required": bool(opt.get("required", False)),
                            "default": opt.get("default"),
                            "type": clean_type,
                            "values": opt.get("values", []) or [],
                        })

                # Packages mapping
                targets: List[Tuple[Optional[str], List[str]]] = []
                if isinstance(comp_pkgs, dict):
                    for pkg_k, ver_v in comp_pkgs.items():
                        targets.append((pkg_k, ver_v if isinstance(ver_v, list) else []))
                elif isinstance(comp_pkgs, list):
                    for entry in comp_pkgs:
                        if isinstance(entry, dict):
                            pname = entry.get("packageName") or entry.get("name")
                            t_vers = entry.get("targets") or entry.get("versions") or []
                            v_clean = [v.get("version", v) if isinstance(v, dict) else v for v in t_vers if v]
                            targets.append((pname, v_clean))
                        elif isinstance(entry, str):
                            targets.append((entry, []))

                if not targets:
                    targets = [(None, [])]

                for pkg_name, versions in targets:
                    if pkg_name not in packages_map:
                        packages_map[pkg_name] = {
                            "pkgName": pkg_name,
                            "versions": [],
                            "patches": {"recommended": [], "optional": []},
                            "options": [],
                            "descriptions": {},
                        }

                    entry = packages_map[pkg_name]
                    # Merge versions
                    for v in versions:
                        if v and v not in entry["versions"] and v.lower() != "any":
                            entry["versions"].append(v)

                    # Add patch
                    if use:
                        if name not in entry["patches"]["recommended"]:
                            entry["patches"]["recommended"].append(name)
                    else:
                        if name not in entry["patches"]["optional"]:
                            entry["patches"]["optional"].append(name)

                    entry["descriptions"][name] = desc
                    entry["options"].extend(parsed_options)

                    real_versions = [v for v in versions if v and v.lower() != "any"]
                    if real_versions:
                        pv = entry.setdefault("patchVersions", {})
                        pv[name] = sorted(set(pv.get(name, [])) | set(real_versions))

            result_list = list(packages_map.values())
            target_file.parent.mkdir(parents=True, exist_ok=True)
            target_file.write_text(json.dumps(result_list, indent=2), encoding="utf-8")
            return result_list
        except Exception:
            return None

    def parse_patches_json_from_cli(
        self,
        cli_jar: Path,
        patches_file: Path,
        source_name: str,
        target_file: Path,
        progress_callback: Optional[Callable[[int, int], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Optional[List[Dict[str, Any]]]:
        """Parse patches metadata by running CLI list-patches & list-versions."""
        if not cli_jar.exists() or not patches_file.exists() or not shutil.which("java"):
            return None

        if cancel_event is not None and cancel_event.is_set():
            return None

        # Build list-versions command
        ver_cmd = ["java", "-jar", str(cli_jar), "list-versions", f"--patches={patches_file}", "-u"]
        if source_name == "ReVanced":
            ver_cmd.append("--bypass-verification")

        patch_cmd = [
            "java",
            "-jar",
            str(cli_jar),
            "list-patches",
            f"--patches={patches_file}",
            "--with-descriptions",
            "--with-options",
            "--with-packages",
            "--with-versions",
            "--with-universal-patches",
        ]
        if source_name == "ReVanced":
            patch_cmd = [
                "java",
                "-jar",
                str(cli_jar),
                "list-patches",
                f"--patches={patches_file}",
                "--descriptions",
                "--options",
                "--packages",
                "--versions",
                "--universal-patches",
                "--bypass-verification",
            ]

        # Longer timeout — list-patches can be slow on large bundles
        code_v, out_v, _ = run_command(ver_cmd, timeout=120)
        if cancel_event is not None and cancel_event.is_set():
            return None
        code_p, out_p, _ = run_command(patch_cmd, timeout=180)

        if code_p != 0:
            return None
        if cancel_event is not None and cancel_event.is_set():
            return None

        packages_map: Dict[Optional[str], Dict[str, Any]] = {}

        # Parse packages from list-versions output
        current_pkg = None
        for line in out_v.splitlines():
            line = line.strip()
            if line.startswith("Package name:") or line.startswith("Package:"):
                current_pkg = line.split(":", 1)[1].strip()
                if current_pkg not in packages_map:
                    packages_map[current_pkg] = {
                        "pkgName": current_pkg,
                        "versions": [],
                        "patches": {"recommended": [], "optional": []},
                        "options": [],
                        "descriptions": {},
                    }
            elif current_pkg and line and not line.startswith("INFO:") and "Any" not in line:
                v = line.split()[0].strip()
                if v and v not in packages_map[current_pkg]["versions"]:
                    packages_map[current_pkg]["versions"].append(v)

        # Parse patches from list-patches output
        blocks = re.split(r"\n(?=Name:|\nName:)", out_p)
        total_blocks = len(blocks)

        for idx, block in enumerate(blocks):
            if cancel_event is not None and cancel_event.is_set():
                return None
            if progress_callback:
                progress_callback(idx + 1, total_blocks)

            lines = [l.strip() for l in block.splitlines() if l.strip()]
            if not lines:
                continue

            patch_name = ""
            desc = "No description available"
            enabled = True
            comp_pkgs = []
            pkg_versions: Dict[str, List[str]] = {}
            cur_pkg: Optional[str] = None
            in_versions = False

            for line in lines:
                if line.startswith("Name:"):
                    patch_name = line.split(":", 1)[1].strip()
                elif line.startswith("Description:"):
                    desc = line.split(":", 1)[1].strip()
                elif line.startswith("Enabled:"):
                    enabled = (line.split(":", 1)[1].strip().lower() == "true")
                elif line.startswith("Package name:"):
                    p = line.split(":", 1)[1].strip()
                    cur_pkg, in_versions = (p or None), False
                    if p:
                        comp_pkgs.append(p)
                elif line.startswith("Compatible versions:"):
                    in_versions = True
                elif line.startswith("Version codes:"):
                    in_versions = False
                elif in_versions and cur_pkg and ":" not in line and line.lower() != "any":
                    pkg_versions.setdefault(cur_pkg, []).append(line)

            if not patch_name:
                continue

            options = parse_cli_options_block(block, patch_name)

            if not comp_pkgs:
                comp_pkgs = [None]

            for pkg_name in comp_pkgs:
                if pkg_name not in packages_map:
                    packages_map[pkg_name] = {
                        "pkgName": pkg_name,
                        "versions": [],
                        "patches": {"recommended": [], "optional": []},
                        "options": [],
                        "descriptions": {},
                    }
                entry = packages_map[pkg_name]
                if enabled:
                    if patch_name not in entry["patches"]["recommended"]:
                        entry["patches"]["recommended"].append(patch_name)
                else:
                    if patch_name not in entry["patches"]["optional"]:
                        entry["patches"]["optional"].append(patch_name)
                entry["descriptions"][patch_name] = desc
                if options:
                    entry["options"].extend(options)
                if pkg_versions.get(pkg_name):
                    pv = entry.setdefault("patchVersions", {})
                    pv[patch_name] = sorted(set(pv.get(patch_name, [])) | set(pkg_versions[pkg_name]))

        result_list = list(packages_map.values())
        target_file.parent.mkdir(parents=True, exist_ok=True)
        target_file.write_text(json.dumps(result_list, indent=2), encoding="utf-8")
        return result_list

    # --- Which CLI runs a source's bundle ---

    def _newest_bundle_version(self, source_name: str) -> str:
        """Version of the newest downloaded bundle of a source ("" when it has none)."""
        bundles = [
            p for p in (self.assets_dir / source_name).glob("Patches-*.*")
            if p.suffix.lower() in (".jar", ".rvp", ".mpp")
        ]
        if not bundles:
            return ""
        return max(bundles, key=lambda p: p.stat().st_mtime).stem.removeprefix("Patches-")

    def remember_cli(self, source_name: str, cli_jar: Path, patches_version: str) -> None:
        """Record the CLI that listed this source's bundle, for the patch step and version lookups.

        A file of its own: the source's .data is rewritten on every release fetch.
        """
        memory = self.assets_dir / source_name / ".cli"
        memory.parent.mkdir(parents=True, exist_ok=True)
        memory.write_text(json.dumps({"cli": cli_jar.name, "patches": patches_version}), encoding="utf-8")

    def cli_for_source(self, source_name: str) -> Optional[Path]:
        """The CLI jar to run a non-Reseam, non-imported source's bundle with.

        The CLI that listed the current bundle, else the CLI the last release fetch resolved,
        else the newest CLI file. File age alone picks a stale dev CLI after Use Pre-release is
        turned off, or one that cannot load the bundle.
        """
        try:
            memory = json.loads((self.assets_dir / source_name / ".cli").read_text(encoding="utf-8"))
            remembered = self.assets_dir / str(memory["cli"])
            if memory["patches"] == self._newest_bundle_version(source_name) and remembered.exists():
                return remembered
        except (OSError, ValueError, KeyError, TypeError):
            pass

        try:
            for line in (self.assets_dir / ".data").read_text(encoding="utf-8").splitlines():
                key, _, value = line.partition("=")
                if key == "CLI_VERSION":
                    version = value.strip().strip("'")
                    resolved = self.assets_dir / f"CLI-{version}.jar"
                    if resolved.exists():
                        return resolved
        except OSError:
            pass

        jars = list(self.assets_dir.glob("CLI-*.jar"))
        return max(jars, key=lambda p: p.stat().st_mtime) if jars else None

    def target_versions(self, source_name: str, pkg_name: str) -> Dict[str, str]:
        """Versions the installed patches bundle targets for pkg_name, via CLI
        list-versions: {version: build code for this device's ABI ("" if unknown)}.

        Some sources' patches JSON lists no versions for an app although the
        bundle targets one, so the JSON can't be trusted to say which version
        to download. Empty dict when no CLI/bundle/java is available.
        """
        local_src = sources_mgr.get_local_source(source_name)
        if local_src:
            pinned, _ = self.select_cli_for_bundle(local_src.patcher_version)
            cli_jar = pinned
        else:
            cli_jar = self.cli_for_source(source_name)
        src_dir = self.assets_dir / source_name
        bundles = [p for p in src_dir.glob("Patches-*.*") if p.suffix.lower() in (".jar", ".rvp", ".mpp")]
        if not cli_jar or not bundles or not shutil.which("java"):
            return {}
        bundle = max(bundles, key=lambda p: p.stat().st_mtime)
        cmd = ["java", "-jar", str(cli_jar), "list-versions", f"--patches={bundle}", "-u"]
        if source_name == "ReVanced":
            cmd.append("--bypass-verification")
        code, out, _ = run_command(cmd, timeout=120)
        if code != 0:
            return {}
        return parse_list_versions(out, pkg_name, env.get_arch())

    def load_or_fetch_patches_json(
        self,
        source_name: str,
        release_info: AssetReleaseInfo,
        progress_callback: Optional[Callable[[str], None]] = None,
        parse_progress_callback: Optional[Callable[[int, int], None]] = None,
        cancel_event: Optional[threading.Event] = None,
        phase_callback: Optional[Callable[[str], None]] = None,
    ) -> Optional[List[Dict[str, Any]]]:
        """Ensure Patches-<version>.json is generated and loaded.

        phase_callback: "api" | "cli" when switching parse source
        parse_progress_callback(current, total) while walking CLI blocks
        """
        src_dir = self.assets_dir / source_name
        json_target = src_dir / f"Patches-{release_info.patches_version}.json"

        if json_target.exists():
            try:
                data = json.loads(json_target.read_text(encoding="utf-8"))
                if isinstance(data, list) and data:
                    return data
            except Exception:
                pass

        if cancel_event is not None and cancel_event.is_set():
            return None

        # Try parsing from API
        if release_info.json_url:
            if phase_callback:
                phase_callback("api")
            if progress_callback:
                progress_callback(
                    f"Please Wait!!\nParsing JSON file for {source_name} patches from API."
                )
            res = self.parse_patches_json_from_api(release_info.json_url, json_target)
            if res:
                return res

        if cancel_event is not None and cancel_event.is_set():
            return None

        # Fallback to CLI parsing
        if phase_callback:
            phase_callback("cli")
        if progress_callback:
            progress_callback(
                f"Please Wait!!\n"
                f"Parsing JSON file for {source_name} patches from CLI Output.\n"
                f"This might take some time."
            )
        patches_file = (
            src_dir / f"Patches-{release_info.patches_version}.{release_info.patches_ext}"
        )

        # The resolved CLI first, then the other installed ones newest first: the newest
        # CLI can fail to load a bundle (missing class in its patcher) that an older one lists.
        resolved = self.assets_dir / f"CLI-{release_info.cli_version}.jar"
        others = sorted(
            (p for p in self.assets_dir.glob("CLI-*.jar") if p != resolved),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for cli_jar in [resolved, *others]:
            result = self.parse_patches_json_from_cli(
                cli_jar,
                patches_file,
                source_name,
                json_target,
                progress_callback=parse_progress_callback,
                cancel_event=cancel_event,
            )
            if result:
                self.remember_cli(source_name, cli_jar, release_info.patches_version)
                return result
            if cancel_event is not None and cancel_event.is_set():
                return None
        return None

    # --- Delete Assets ---

    def delete_assets(self) -> None:
        """Clear the assets directory."""
        if self.assets_dir.exists():
            shutil.rmtree(self.assets_dir, ignore_errors=True)
        self.assets_dir.mkdir(parents=True, exist_ok=True)


# Global assets manager instance
assets_mgr = AssetsManager()
