"""
Enhancify Sources Management Module
sources.json is a starter pack seeded once per name into user_sources.json; user_sources.json (remote) and local_sources.json (imported .mpp) are the only listed sources.
"""

import datetime
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

import requests

from src.config import DEFAULT_CONFIG, config
from src.environment import env
from src.reseam import BUNDLE_EXT, ENGINE_RESEAM


USER_AGENT_GITHUB = "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0.0.0 Mobile Safari/537.36 EdgA/142.0.0.0"


LOCAL_SOURCE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,39}$")


def has_patch_bundle(release: Any, engine: str = "") -> bool:
    """True when a GitHub release ships a patches file the source's engine can run.

    ``engine`` is the source's explicit engine override: "reseam" wants only a
    Reseam bundle, any other value only the jar-based bundles, "" (auto) either.
    """
    if not isinstance(release, dict):
        return False
    reseam_ok = engine in ("", ENGINE_RESEAM)
    jar_ok = engine != ENGINE_RESEAM
    for asset in release.get("assets") or []:
        name = str(asset.get("name", ""))
        if name.endswith(".asc") or name.endswith("-sources.jar"):
            continue
        if name.endswith(BUNDLE_EXT):
            if reseam_ok:
                return True
        elif name.endswith((".mpp", ".rvp", ".jar")) and jar_ok:
            return True
    return False


def pick_newest_release(data: Any, require_bundle: bool = False, engine: str = "") -> Optional[Dict[str, Any]]:
    """Newest published release of ANY channel from a ``/releases`` list.

    GitHub returns the list newest first, so the first usable entry wins: a
    stable build cut after the last dev build must beat that dev build.
    Drafts and releases without assets are skipped. With ``require_bundle``
    releases without a runnable patches file are skipped too.
    """
    if not isinstance(data, list):
        return None
    for rel in data:
        if not isinstance(rel, dict) or rel.get("draft") is True:
            continue
        if rel.get("assets") == []:
            continue
        if require_bundle and not has_patch_bundle(rel, engine):
            continue
        return rel
    return None


_PRERELEASE_TAG_RE = re.compile(r"^v?\d+(\.\d+)*-[0-9A-Za-z]")


def is_prerelease(release: Any) -> bool:
    """True for a prerelease: GitHub's flag, or a semver suffix on the tag.

    Some sources publish ``v5.0.0-dev.2`` without ticking GitHub's pre-release box,
    so the flag alone would let a dev build pass as stable.
    """
    if not isinstance(release, dict):
        return False
    return bool(release.get("prerelease")) or bool(_PRERELEASE_TAG_RE.match(str(release.get("tag_name") or "")))


def pick_stable_release(data: Any, engine: str = "") -> Optional[Dict[str, Any]]:
    """Newest non-prerelease, non-draft release that ships a runnable bundle."""
    if not isinstance(data, list):
        return None
    for rel in data:
        if (
            isinstance(rel, dict)
            and not is_prerelease(rel)
            and rel.get("draft") is not True
            and has_patch_bundle(rel, engine)
        ):
            return rel
    return None


_REPO_PATH_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def parse_repo_input(raw: str) -> Tuple[str, str, str]:
    """Split what the user typed into ``(owner/repo, forgejo host, error)``.

    Accepts ``owner/repo`` or a pasted repo URL. A github.com URL becomes a plain GitHub
    source (host ""); any other https host is taken as a Forgejo instance.
    """
    text = (raw or "").strip()
    bad = "Invalid repository format! Must be: username/repo or a repository URL"
    if "://" not in text:
        return (text, "", "") if _REPO_PATH_RE.match(text) else ("", "", bad)
    parsed = urlsplit(text)
    if parsed.scheme != "https":
        return "", "", "Repository URLs must use https."
    parts = [p for p in parsed.path.split("/") if p]
    if not parsed.netloc or len(parts) < 2:
        return "", "", bad
    repo = f"{parts[0]}/{parts[1]}"
    if repo.endswith(".git"):
        repo = repo[:-4]
    if not _REPO_PATH_RE.match(repo):
        return "", "", bad
    if parsed.netloc.lower() in ("github.com", "www.github.com"):
        return repo, "", ""
    return repo, f"https://{parsed.netloc}", ""


def url_on_host(url: str, host: str) -> bool:
    """True when ``url`` is https and served by exactly the Forgejo ``host`` (no look-alike suffixes)."""
    try:
        u, h = urlsplit(url or ""), urlsplit(host or "")
    except ValueError:
        return False
    return u.scheme == "https" and bool(h.netloc) and u.netloc.lower() == h.netloc.lower()


RESERVED_SOURCE_NAMES = {"morphe-data"}  # the Morphe CLI creates assets/morphe-data


def sanitize_local_source_name(raw: str) -> str:
    """Turn a manifest name into a valid local source name."""
    cleaned = re.sub(r"[^A-Za-z0-9 ._-]", "-", raw).strip(" ._-")[:40]
    return cleaned or "Imported"


@dataclass
class SourceInfo:
    source: str
    repository: str
    json_url: str = ""
    version: Optional[str] = None
    gitlab_id: Optional[str] = None
    latest_tag: str = ""
    is_local: bool = False
    bundle_version: str = ""
    patcher_version: str = ""
    prerelease_tag: str = ""
    engine: str = ""  # explicit engine override ("reseam", ...); "" = auto-detect
    public_key: str = ""  # shipped signer key (64 hex) for Reseam sources
    host: str = ""  # Forgejo base URL (https://git.example.org); "" = GitHub

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {
            "source": self.source,
            "repository": self.repository,
            "api": {
                "json": self.json_url or "",
                "version": self.version,
            },
        }
        if self.gitlab_id:
            d["gitlab"] = self.gitlab_id
        if self.engine:
            d["engine"] = self.engine
        if self.public_key:
            d["public_key"] = self.public_key
        if self.host:
            d["host"] = self.host
        return d


class SourcesManager:
    """Manages remote and imported patch sources."""

    def __init__(self, workspace_dir: Optional[Path] = None):
        self.workspace_dir = workspace_dir or Path(__file__).resolve().parent.parent
        self.sources_file = self.workspace_dir / "sources.json"
        self.user_sources_file = self.workspace_dir / "user_sources.json"
        self.local_sources_file = self.workspace_dir / "local_sources.json"
        self.seeded_sources_file = self.workspace_dir / "seeded_sources.json"
        self.tag_file = self.workspace_dir / "tag.json"
        self._ensure_files()

    def _ensure_files(self) -> None:
        if not self.user_sources_file.exists():
            self.user_sources_file.write_text("[]\n", encoding="utf-8")
        self._seed_starter_sources()
        if not self.tag_file.exists():
            self._init_tag_file()

    def _init_tag_file(self) -> None:
        now_ts = int(time.time())
        now_dt = datetime.date.today().strftime("%Y-%m-%d")
        data = {
            "_meta": {
                "timestamp": now_ts,
                "date": now_dt,
                "has_token": "true" if config.get_github_token() else "false",
            },
            "sources": {},
        }
        self.tag_file.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def get_all_sources(self) -> List[SourceInfo]:
        """Load user_sources.json (remote) and local_sources.json (imported)."""
        sources: List[SourceInfo] = []

        # Load remote sources
        if self.user_sources_file.exists():
            try:
                user_src = json.loads(self.user_sources_file.read_text(encoding="utf-8"))
                for item in user_src:
                    api = item.get("api", {})
                    sources.append(
                        SourceInfo(
                            source=item.get("source", ""),
                            repository=item.get("repository", ""),
                            json_url=api.get("json", "") or "",
                            version=api.get("version"),
                            gitlab_id=item.get("gitlab"),
                            engine=str(item.get("engine") or "").strip().lower(),
                            public_key=str(item.get("public_key") or "").strip().lower(),
                            host=str(item.get("host") or "").strip().rstrip("/"),
                        )
                    )
            except Exception:
                pass

        # Load imported local sources
        if self.local_sources_file.exists():
            try:
                for item in json.loads(self.local_sources_file.read_text(encoding="utf-8")):
                    sources.append(
                        SourceInfo(
                            source=item["source"],
                            repository="",
                            is_local=True,
                            bundle_version=item["version"],
                            patcher_version=item.get("patcher_version", ""),
                            engine=str(item.get("engine") or "").strip().lower(),
                            public_key=str(item.get("public_key") or "").strip().lower(),
                        )
                    )
            except Exception:
                pass

        return sources

    def get_source(self, name: str) -> Optional[SourceInfo]:
        """Find a source by name."""
        for s in self.get_all_sources():
            if s.source == name:
                return s
        return None

    def add_custom_source(self, name: str, repo: str, json_url: str = "", version: Optional[str] = None) -> Tuple[bool, str]:
        """Add a new custom source."""
        name = name.strip()
        if not name:
            return False, "Source name cannot be empty."
        repo, host, err = parse_repo_input(repo)
        if err:
            return False, err

        # Check existing
        for s in self.get_all_sources():
            if s.source.lower() == name.lower():
                return False, f"Source '{name}' already exists!"

        try:
            custom_sources = []
            if self.user_sources_file.exists():
                custom_sources = json.loads(self.user_sources_file.read_text(encoding="utf-8"))
            new_entry = {
                "source": name,
                "repository": repo,
                "api": {
                    "json": json_url.strip() if json_url else "",
                    "version": version.strip() if version else None,
                },
            }
            if host:
                new_entry["host"] = host
            custom_sources.append(new_entry)
            self.user_sources_file.write_text(json.dumps(custom_sources, indent=2), encoding="utf-8")
            return True, f"Custom source '{name}' added successfully!"
        except Exception as e:
            return False, f"Failed to add source: {e}"

    def update_custom_source(self, old_name: str, new_name: str, new_repo: str, new_json: str = "", new_version: Optional[str] = None) -> Tuple[bool, str]:
        """Update an existing custom source."""
        new_name = new_name.strip()
        if not new_name:
            return False, "Source name cannot be empty."
        new_repo, new_host, err = parse_repo_input(new_repo)
        if err:
            return False, err

        try:
            custom_sources = []
            if self.user_sources_file.exists():
                custom_sources = json.loads(self.user_sources_file.read_text(encoding="utf-8"))
            
            found = False
            for entry in custom_sources:
                if entry.get("source") == old_name:
                    entry["source"] = new_name
                    entry["repository"] = new_repo
                    if new_host:
                        entry["host"] = new_host
                    else:
                        entry.pop("host", None)
                    entry["api"] = {
                        "json": new_json.strip() if new_json else "",
                        "version": new_version.strip() if new_version else None,
                    }
                    found = True
                    break

            if not found:
                return False, f"Custom source '{old_name}' not found."

            self.user_sources_file.write_text(json.dumps(custom_sources, indent=2), encoding="utf-8")
            return True, f"Source '{new_name}' updated successfully!"
        except Exception as e:
            return False, f"Failed to update source: {e}"

    def delete_custom_source(self, name: str) -> Tuple[bool, str]:
        """Delete a custom source."""
        try:
            custom_sources = []
            if self.user_sources_file.exists():
                custom_sources = json.loads(self.user_sources_file.read_text(encoding="utf-8"))
            
            new_list = [entry for entry in custom_sources if entry.get("source") != name]
            self.user_sources_file.write_text(json.dumps(new_list, indent=2), encoding="utf-8")
            return True, f"Source '{name}' deleted successfully!"
        except Exception as e:
            return False, f"Failed to delete source: {e}"

    def get_local_source(self, name: str) -> Optional[SourceInfo]:
        """Find an imported local source by name (case-insensitive)."""
        low = name.lower()
        for s in self.get_all_sources():
            if s.is_local and s.source.lower() == low:
                return s
        return None

    def validate_local_source_name(self, name: str) -> Optional[str]:
        """Return an error message if `name` cannot be used for a local source."""
        if not LOCAL_SOURCE_NAME_RE.match(name):
            return "Source name may only use letters, numbers, spaces, '.', '_' and '-' (max 40 characters)."
        if name.lower() in RESERVED_SOURCE_NAMES:
            return f"'{name}' is a reserved name. Pick another name."
        for s in self.get_all_sources():
            if not s.is_local and s.source.lower() == name.lower():
                return f"Source '{name}' already exists as a remote source. Pick another name."
        return None

    def _read_local_entries(self) -> List[Dict[str, Any]]:
        if not self.local_sources_file.exists():
            return []
        return json.loads(self.local_sources_file.read_text(encoding="utf-8"))

    def save_local_source(
        self, name: str, version: str, patcher_version: str, engine: str = "", public_key: str = ""
    ) -> Tuple[bool, str]:
        """Add or replace (case-insensitive) an imported local source."""
        err = self.validate_local_source_name(name)
        if err:
            return False, err
        try:
            entries = [e for e in self._read_local_entries() if str(e.get("source", "")).lower() != name.lower()]
            entry = {"source": name, "version": version, "patcher_version": patcher_version}
            if engine:
                entry["engine"] = engine
                entry["public_key"] = public_key
            entries.append(entry)
            self.local_sources_file.write_text(json.dumps(entries, indent=2), encoding="utf-8")
            return True, f"Local source '{name}' saved."
        except Exception as e:
            return False, f"Failed to save local source: {e}"

    def delete_local_source(self, name: str) -> Tuple[bool, str]:
        """Delete an imported local source entry."""
        try:
            new_list = [e for e in self._read_local_entries() if e.get("source") != name]
            self.local_sources_file.write_text(json.dumps(new_list, indent=2), encoding="utf-8")
            return True, f"Source '{name}' deleted successfully!"
        except Exception as e:
            return False, f"Failed to delete source: {e}"

    def _seed_starter_sources(self) -> None:
        """Copy each starter from sources.json into user_sources.json the first time its name is seen."""
        try:
            starters = json.loads(self.sources_file.read_text(encoding="utf-8"))
        except Exception:
            return
        if not isinstance(starters, list):
            return
        try:
            seeded = json.loads(self.seeded_sources_file.read_text(encoding="utf-8"))
            seeded = set(seeded) if isinstance(seeded, list) else set()
        except Exception:
            seeded = set()
        try:
            user = json.loads(self.user_sources_file.read_text(encoding="utf-8"))
        except Exception:
            return
        if not isinstance(user, list):
            return
        try:
            local_names = [str(e.get("source", "")) for e in self._read_local_entries()]
        except Exception:
            local_names = []
        taken = {str(e.get("source", "")).lower() for e in user if isinstance(e, dict)}
        taken.update(n.lower() for n in local_names)

        seeded_before = len(seeded)
        appended = False
        for item in starters:
            if not isinstance(item, dict):
                continue
            name = item.get("source")
            if not isinstance(name, str) or not name or not isinstance(item.get("repository"), str):
                continue
            if name in seeded:
                # Already seeded before the starter gained an engine/key: fill the
                # gap, never overwrite a value the user set.
                for entry in user:
                    if (
                        isinstance(entry, dict)
                        and entry.get("source") == name
                        and entry.get("repository") == item["repository"]
                    ):
                        for field_name in ("engine", "public_key"):
                            if item.get(field_name) and not entry.get(field_name):
                                entry[field_name] = item[field_name]
                                appended = True
                continue
            seeded.add(name)
            if name.lower() not in taken:
                user.append(item)
                taken.add(name.lower())
                appended = True

        try:
            if appended:
                self.user_sources_file.write_text(json.dumps(user, indent=2), encoding="utf-8")
            if len(seeded) > seeded_before:
                self.seeded_sources_file.write_text(json.dumps(sorted(seeded), indent=2), encoding="utf-8")
        except Exception:
            pass

    def fallback_source(self) -> str:
        """Source to activate when the active one is gone."""
        names = [s.source for s in self.get_all_sources()]
        default = DEFAULT_CONFIG["SOURCE"]
        return default if (default in names or not names) else names[0]

    # --- Tag Fetching & Caching ---

    def _get_headers(self, host: str = "") -> Dict[str, str]:
        """Request headers for a release API. The GitHub token only ever goes to GitHub."""
        if host:
            return {"Accept": "application/json", "User-Agent": USER_AGENT_GITHUB}
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": USER_AGENT_GITHUB,
        }
        tok = config.get_github_token()
        if tok:
            headers["Authorization"] = f"Bearer {tok}"
        return headers

    def _fetch_release_list(self, repo: str, host: str = "") -> Tuple[list, int]:
        """Newest-first release list from GitHub, or from a Forgejo host when ``host`` is set.

        Forgejo answers the same JSON shape (``tag_name``, ``prerelease``, ``assets``) but
        has no ``x-ratelimit-*`` headers, so it is not logged as a GitHub API call.
        """
        if host:
            url = f"{host}/api/v1/repos/{repo}/releases?limit=30"
            r = requests.get(url, headers=self._get_headers(host), timeout=8)
            return (r.json() if r.status_code == 200 else []), r.status_code
        url = f"https://api.github.com/repos/{repo}/releases?per_page=30"
        r = requests.get(url, headers=self._get_headers(), timeout=8)
        config.log_github_api_call(
            url,
            int(r.headers.get("x-ratelimit-limit", 0)),
            int(r.headers.get("x-ratelimit-remaining", 0)),
            int(r.headers.get("x-ratelimit-reset", 0)),
        )
        return (r.json() if r.status_code == 200 else []), r.status_code

    def fetch_latest_tag(self, repo: str, engine: str = "", host: str = "") -> Tuple[str, int]:
        """Fetch the stable release tag: the newest non-prerelease with a runnable bundle.

        ``/releases/latest`` is tried first on GitHub; when that release has no patches file
        an engine can run (a source that moved to a newer format), the release list is walked
        instead. A Forgejo ``host`` skips straight to the release list.
        """
        try:
            if host:
                releases, status = self._fetch_release_list(repo, host)
                if status != 200:
                    return "", status
                rel = pick_stable_release(releases, engine)
                return ((rel.get("tag_name", "") or "") if rel else ""), status
            url = f"https://api.github.com/repos/{repo}/releases/latest"
            r = requests.get(url, headers=self._get_headers(), timeout=5)
            # Log ratelimit
            limit = int(r.headers.get("x-ratelimit-limit", 0))
            rem = int(r.headers.get("x-ratelimit-remaining", 0))
            reset = int(r.headers.get("x-ratelimit-reset", 0))
            config.log_github_api_call(url, limit, rem, reset)

            if r.status_code == 200:
                data = r.json()
                if has_patch_bundle(data, engine) and not is_prerelease(data):
                    return data.get("tag_name", ""), r.status_code
                releases, status = self._fetch_release_list(repo)
                if status == 200:
                    rel = pick_stable_release(releases, engine)
                    return ((rel.get("tag_name", "") or "") if rel else ""), r.status_code
                return "", status
            return "", r.status_code
        except Exception:
            return "", 0

    def fetch_prerelease_tag(self, repo: str, engine: str = "", host: str = "") -> Tuple[str, int]:
        """Fetch the tag pre-release mode uses: the newest release of any channel.

        A stable release published after the last dev build is newer, so it
        wins; see ``pick_newest_release``. Releases without a runnable patches
        file are skipped.
        """
        try:
            releases, status = self._fetch_release_list(repo, host)
            if status != 200:
                return "", status
            rel = pick_newest_release(releases, require_bundle=True, engine=engine)
            return ((rel.get("tag_name", "") or "") if rel else ""), status
        except Exception:
            return "", 0

    def fetch_revanced_custom_api_version(self, use_prerelease: bool = False) -> str:
        """Fetch version from official ReVanced API."""
        url = "https://api.revanced.app/v5/patches/prerelease" if use_prerelease else "https://api.revanced.app/v5/patches"
        try:
            r = requests.get(url, headers={"Accept": "application/json", "User-Agent": USER_AGENT_GITHUB}, timeout=5)
            if r.status_code == 200:
                data = r.json()
                return data.get("version", "")
        except Exception:
            pass
        return ""

    def fetch_gitlab_tag(self, gitlab_id: str) -> str:
        """Fetch tag from GitLab releases API."""
        url = f"https://gitlab.com/api/v4/projects/{gitlab_id}/releases"
        try:
            r = requests.get(url, headers={"Accept": "application/json", "User-Agent": USER_AGENT_GITHUB}, timeout=5)
            if r.status_code == 200:
                data = r.json()
                if isinstance(data, list) and data:
                    return data[0].get("tag_name", "")
        except Exception:
            pass
        return ""

    def get_cached_tags(self) -> Dict[str, Dict[str, Any]]:
        """Read tags from tag.json."""
        if self.tag_file.exists():
            try:
                data = json.loads(self.tag_file.read_text(encoding="utf-8"))
                return data.get("sources", {})
            except Exception:
                pass
        return {}

    # --- Pre-release aware helpers ---

    #: Sources whose patches-list.json lives on main (stable) / dev (prerelease)
    #: branches. Mirrors bash update_sources_json() without mutating sources.json.
    PRE_RELEASE_DEV_BRANCH_SOURCES = frozenset({
        "Anddea",
        "De-Vanced",
        "ReVancedExperiments",
        "PikoTwitter",
        "MorpheApp",
        "Adobo",
        "hoo-dles",
        "AmpleRevanced",
        "Paresh-Patches",
        "brossh",
        "Doom-Patches",
    })

    def get_effective_json_url(
        self, source_name: str, json_url: str, prerelease: Optional[bool] = None
    ) -> str:
        """Return the JSON URL for the channel of the release actually chosen.

        For known sources the stable file is on ``main`` and the bleeding-edge
        file is on ``dev`` — swap the branch segment at runtime instead of
        rewriting sources.json like the bash version does. ``prerelease`` is
        the chosen release's flag; None falls back to the USE_PRE_RELEASE toggle.
        """
        if not json_url:
            return json_url
        use_pre = config.is_on("USE_PRE_RELEASE") if prerelease is None else prerelease
        if source_name not in self.PRE_RELEASE_DEV_BRANCH_SOURCES:
            return json_url
        if use_pre:
            # main -> dev
            new_url = json_url.replace("/refs/heads/main/", "/refs/heads/dev/")
            # Fallback for non-refs URLs (e.g. /raw/main/ or /blob/main/)
            if new_url == json_url:
                new_url = re.sub(r"/(raw|blob)/main/", r"/\1/dev/", json_url)
                new_url = new_url.replace("/main/", "/dev/", 1) if "/main/" in new_url and "refs/heads" not in new_url else new_url
            return new_url
        # Stable mode — force dev -> main in case a stale dev URL was stored.
        new_url = json_url.replace("/refs/heads/dev/", "/refs/heads/main/")
        if new_url == json_url:
            new_url = re.sub(r"/(raw|blob)/dev/", r"/\1/main/", json_url)
        return new_url

    def get_display_tag(self, source_name: str) -> Tuple[str, str]:
        """Return (tag, channel) honouring USE_PRE_RELEASE.

        channel is "pre" when a prerelease tag is shown, "stable" when a
        stable tag is shown, "" when nothing is cached.
        """
        tags = self.get_cached_tags().get(source_name, {})
        lat = (tags.get("latest") or "").strip()
        pre = (tags.get("prerelease") or "").strip()
        use_pre = config.is_on("USE_PRE_RELEASE")
        if use_pre:
            if pre:
                return pre, "pre"
            if lat:
                return lat, "stable"
            return "", ""
        if lat:
            return lat, "stable"
        if pre:
            return pre, "pre"
        return "", ""

    def fetch_source_tags(self, source_info: SourceInfo) -> Tuple[str, str]:
        """Fetch latest and prerelease tag for a single source."""
        latest = ""
        prerelease = ""

        if source_info.source == "ReVanced":
            latest = self.fetch_revanced_custom_api_version(False)
            prerelease = self.fetch_revanced_custom_api_version(True)
            if not latest and not prerelease:
                latest, _ = self.fetch_latest_tag(source_info.repository, source_info.engine)
                prerelease, _ = self.fetch_prerelease_tag(source_info.repository, source_info.engine)
        else:
            tag, status_code = self.fetch_latest_tag(source_info.repository, source_info.engine, source_info.host)
            if status_code == 404 and not source_info.host:
                # Try GitLab
                gl_id = source_info.gitlab_id or source_info.repository.replace("/", "%2F")
                tag = self.fetch_gitlab_tag(gl_id)
                latest = tag
                prerelease = tag
            else:
                latest = tag
                prerelease, _ = self.fetch_prerelease_tag(source_info.repository, source_info.engine, source_info.host)

        return latest, prerelease

    def update_tags(self, specific_source: Optional[str] = None, progress_callback=None) -> Dict[str, Dict[str, Any]]:
        """
        Refresh tag cache for sources.
        If specific_source is provided, only that source is updated;
        otherwise all sources (or current source if unauthenticated).
        """
        sources = [s for s in self.get_all_sources() if not s.is_local]
        has_token = bool(config.get_github_token())
        current_src_name = config.get("SOURCE", "Anddea")

        if specific_source:
            targets = [s for s in sources if s.source == specific_source]
        elif has_token:
            targets = sources
        else:
            # If no token, only fetch current source to conserve rate limits
            targets = [s for s in sources if s.source == current_src_name]
            if not targets and sources:
                targets = [sources[0]]

        tags_cache = self.get_cached_tags()
        total = len(targets)

        for idx, s in enumerate(targets):
            if progress_callback:
                progress_callback(idx + 1, total, s.source)
            try:
                lat, pre = self.fetch_source_tags(s)
                tags_cache[s.source] = {"latest": lat, "prerelease": pre}
            except Exception:
                pass

        # Save tag.json
        now_ts = int(time.time())
        now_dt = datetime.date.today().strftime("%Y-%m-%d")
        data = {
            "_meta": {
                "timestamp": now_ts,
                "date": now_dt,
                "has_token": "true" if has_token else "false",
            },
            "sources": tags_cache,
        }
        self.tag_file.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return tags_cache


# Global sources manager instance
sources_mgr = SourcesManager()
