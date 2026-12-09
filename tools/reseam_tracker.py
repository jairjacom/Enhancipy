"""Reseam engine tracker: finds new upstream engines and proposes the pin change.

Run daily by .github/workflows/reseam-tracker.yml. It never merges, never touches
`main`, never tags and never publishes a release: it opens a pull request that
changes only src/reseam_engine_pin.json, or an issue when something needs a human.

    python tools/reseam_tracker.py --known known.json [--apply]

`known.json` is a JSON list of the titles of open issues and the names of open
pull-request branches, so the same finding is never reported twice.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import reseam  # noqa: E402
from src.reseam_runtime import ReseamRuntime, artifact_url  # noqa: E402

PIN_FILE = reseam.PIN_FILE
REGISTRY = "https://git.reseam.app/api/packages/reseam/maven"
KOTLIN_REPOSITORY = "https://repo1.maven.org/maven2"
ENGINE_ARTIFACTS = {"sdk": ("app.reseam", "reseam-sdk-android", "aar"), "patch_sdk": ("app.reseam", "reseam-patch-sdk", "jar")}
BUNDLE_REPO_RELEASES = "https://api.github.com/repos/anddea/revanced-patches/releases?per_page=10"

Fetch = Callable[[str], bytes]


def http_get(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "EnhanciPy-reseam-tracker"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def parse_versions(metadata_xml: str) -> List[str]:
    """Release versions listed in a registry's maven-metadata.xml, oldest first. Pre-releases are ignored."""
    found = [(v.text or "").strip() for v in ET.fromstring(metadata_xml).iter("version")]
    return sorted((v for v in found if re.fullmatch(r"\d+\.\d+\.\d+", v)), key=_key)


def _key(version: str) -> Tuple[int, ...]:
    return tuple(int(p) for p in version.split("."))


@dataclass
class Finding:
    kind: str  # "update" | "new_major"
    version: str


def findings(pin: dict, versions: List[str]) -> List[Finding]:
    """What the registry offers beyond the pin: a newer version in its major line, a newer major line."""
    current = _key(pin["engine"])
    result: List[Finding] = []
    same_major = [v for v in versions if _key(v)[0] == current[0] and _key(v) > current]
    if same_major:
        result.append(Finding("update", same_major[-1]))
    newer_major = [v for v in versions if _key(v)[0] > current[0]]
    if newer_major:
        result.append(Finding("new_major", newer_major[-1]))
    return result


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def kotlin_version_from_pom(pom_xml: str, fallback: str) -> str:
    """The kotlin-stdlib version the engine's POM manages; the current one when the POM names none."""
    ns = {"m": "http://maven.apache.org/POM/4.0.0"}
    root = ET.fromstring(pom_xml)
    for dep in root.findall(".//m:dependencyManagement/m:dependencies/m:dependency", ns):
        if dep.findtext("m:artifactId", "", ns) == "kotlin-stdlib":
            return dep.findtext("m:version", fallback, ns)
    return fallback


def build_pin(pin: dict, version: str, fetch: Fetch) -> dict:
    """The pin for ``version``: new coordinates and hashes, with today's engine as ``previous``."""
    new = copy.deepcopy(pin)
    new.pop("previous", None)
    new["engine"] = version
    for key, (group, name, kind) in ENGINE_ARTIFACTS.items():
        art = new["artifacts"][key]
        art["coordinates"] = f"{group}:{name}:{version}"
        art["sha256"] = _sha256(fetch(artifact_url(art)))
    pom_url = f"{REGISTRY}/app/reseam/reseam-patch-sdk/{version}/reseam-patch-sdk-{version}.pom"
    kotlin = new["artifacts"]["kotlin_stdlib"]
    old_version = kotlin["coordinates"].rsplit(":", 1)[1]
    wanted = kotlin_version_from_pom(fetch(pom_url).decode("utf-8"), old_version)
    if wanted != old_version:
        kotlin["coordinates"] = kotlin["coordinates"].rsplit(":", 1)[0] + ":" + wanted
    kotlin["sha256"] = _sha256(fetch(artifact_url(kotlin)))  # also checks a kept version still downloads
    new["previous"] = {
        "engine": pin["engine"],
        "min_java": pin["min_java"],
        "artifacts": copy.deepcopy(pin["artifacts"]),
    }
    return new


def smoke_test(pin: dict) -> Tuple[bool, str]:
    """Download the engine, compile our launcher against it and run its native self-test."""
    with tempfile.TemporaryDirectory() as work:
        report = ReseamRuntime(Path(work), pin=pin).health()
    return report.ok, report.summary()


def latest_bundle_engine(releases_json: str, fetch: Fetch) -> Optional[Tuple[str, str]]:
    """(tag, declared engine) of the newest Anddea release that carries a .reseam bundle."""
    for release in json.loads(releases_json):
        if release.get("draft"):
            continue
        for asset in release.get("assets") or []:
            if str(asset.get("name", "")).endswith(reseam.BUNDLE_EXT):
                with tempfile.TemporaryDirectory() as work:
                    path = Path(work) / asset["name"]
                    path.write_bytes(fetch(asset["browser_download_url"]))
                    return str(release.get("tag_name", "")), reseam.read_manifest(path).engine
    return None


@dataclass
class Action:
    kind: str  # "pr" | "issue"
    key: str  # branch name for a PR, title for an issue: what `known` is matched against
    title: str
    body: str
    pin: Optional[dict] = None


def plan(
    pin: dict,
    versions: List[str],
    fetch: Fetch,
    smoke: Callable[[dict], Tuple[bool, str]],
    bundle: Optional[Tuple[str, str]],
    known: List[str],
) -> List[Action]:
    """The pull request or issues this run should open. Nothing already `known` is repeated."""
    actions: List[Action] = []
    effective = pin  # the pin a bundle is judged against: the proposed one when it passes

    def add(action: Action) -> None:
        if action.key not in known and all(a.key != action.key for a in actions):
            actions.append(action)

    for found in findings(pin, versions):
        if found.kind == "new_major":
            add(Action(
                "issue", f"Reseam engine {found.version} is a new major version",
                f"Reseam engine {found.version} is a new major version",
                f"The registry now offers engine {found.version}; EnhanciPy is pinned to {pin['engine']}.\n\n"
                "A new major needs a human decision: the launcher and the bundles on this line may not work "
                "with it. No pull request was opened.",
            ))
            continue
        try:
            candidate = build_pin(pin, found.version, fetch)
        except Exception as e:  # network, bad POM, missing artifact
            add(Action(
                "issue", f"Reseam engine {found.version} could not be pinned",
                f"Reseam engine {found.version} could not be pinned",
                f"Building the pin for {found.version} failed: {e}",
            ))
            continue
        ok, summary = smoke(candidate)
        if ok:
            effective = candidate
            add(Action(
                "pr", f"chore/reseam-{found.version}", f"Pin Reseam engine {found.version}",
                f"Moves the pinned Reseam engine from {pin['engine']} to {found.version}; {pin['engine']} becomes "
                "the previous engine.\n\nSmoke test (engine download, launcher compile, native self-test) passed:\n\n"
                f"```\n{summary}\n```\n\nIt does not prove any patch works on a real app: test on a device before "
                "releasing.",
                candidate,
            ))
        else:
            add(Action(
                "issue", f"Reseam engine {found.version} failed the smoke test",
                f"Reseam engine {found.version} failed the smoke test",
                f"Engine {found.version} was not proposed. Result:\n\n```\n{summary}\n```",
            ))

    if bundle:
        tag, engine = bundle
        try:
            reseam.check_engine(engine, effective["engine"])
        except reseam.ReseamRefusal as e:
            add(Action(
                "issue", f"Reseam bundle {tag} needs engine {engine}",
                f"Reseam bundle {tag} needs engine {engine}",
                f"Anddea's latest bundle {tag} declares engine {engine}; the pinned engine is "
                f"{effective['engine']}. EnhanciPy refuses it until the pin moves.\n\n{e}",
            ))
    return actions


def apply(actions: List[Action], run: Callable[[List[str]], None], pin_path: Path = PIN_FILE) -> None:
    """Open the pull requests and issues. Pull requests change only the pin file and never touch `main`."""
    for action in actions:
        if action.kind == "issue":
            run(["gh", "issue", "create", "--title", action.title, "--body", action.body])
            continue
        pin_path.write_text(json.dumps(action.pin, indent=2) + "\n", encoding="utf-8")
        run(["git", "checkout", "-b", action.key])
        run(["git", "add", str(pin_path)])
        run(["git", "commit", "-m", action.title, "-m", action.body.split("\n\n")[0]])
        run(["git", "push", "origin", action.key])
        run(["gh", "pr", "create", "--base", "main", "--head", action.key, "--title", action.title, "--body", action.body])
        run(["git", "checkout", "-"])


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--known", type=Path, help="JSON list of open issue titles and open PR branches")
    ap.add_argument("--apply", action="store_true", help="open the PR/issues (needs git and gh); default prints them")
    args = ap.parse_args(argv)

    pin = reseam.load_pin()
    known = json.loads(args.known.read_text()) if args.known else []
    versions = sorted(
        set(parse_versions(http_get(f"{REGISTRY}/app/reseam/reseam-patch-sdk/maven-metadata.xml").decode()))
        & set(parse_versions(http_get(f"{REGISTRY}/app/reseam/reseam-sdk-android/maven-metadata.xml").decode())),
        key=_key,
    )
    try:
        bundle = latest_bundle_engine(http_get(BUNDLE_REPO_RELEASES).decode(), http_get)
    except Exception as e:  # the bundle check is a warning; it must not hide an engine finding
        print(f"bundle check skipped: {e}", file=sys.stderr)
        bundle = None

    actions = plan(pin, versions, http_get, smoke_test, bundle, known)
    if not actions:
        print(f"Reseam engine {pin['engine']}: nothing to do.")
        return 0
    for action in actions:
        print(f"{action.kind}: {action.title}")
    if args.apply:
        apply(actions, lambda cmd: subprocess.run(cmd, check=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
