"""The Reseam tracker (ticket 08): what it proposes for a new upstream engine, with no network and no engine.

The smoke test is injected; ``tests/test_reseam_runtime.py`` covers what it runs.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from src import reseam

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("reseam_tracker", ROOT / "tools" / "reseam_tracker.py")
tracker = importlib.util.module_from_spec(_spec)
sys.modules["reseam_tracker"] = tracker
_spec.loader.exec_module(tracker)

# Always engine 1.4.1, whatever the shipped pin is: the tracker's own pull requests move the shipped pin,
# and these tests must not break each time. Only the artifact shape is taken from it.
PIN = {**reseam.load_pin()["previous"], "engine": "1.4.1"}


def pom(kotlin: str) -> str:
    return (
        '<project xmlns="http://maven.apache.org/POM/4.0.0"><dependencyManagement><dependencies>'
        f"<dependency><groupId>org.jetbrains.kotlin</groupId><artifactId>kotlin-stdlib</artifactId><version>{kotlin}</version>"
        "</dependency></dependencies></dependencyManagement></project>"
    )


class Registry:
    """Any artifact URL downloads fixed bytes derived from the URL; the POM names a kotlin version."""

    def __init__(self, kotlin="2.4.20", broken=False):
        self.kotlin, self.broken = kotlin, broken

    def __call__(self, url: str) -> bytes:
        if self.broken:
            raise OSError("registry unreachable")
        return pom(self.kotlin).encode() if url.endswith(".pom") else b"bytes:" + url.encode()


def sha(url: str) -> str:
    return hashlib.sha256(b"bytes:" + url.encode()).hexdigest()


def passes(pin):
    return True, "Engine ok"


def fails(pin):
    return False, "Self-test: the engine failed to start"


def plan(versions, smoke=passes, bundle=None, known=(), fetch=None):
    return tracker.plan(PIN, versions, fetch or Registry(), smoke, bundle, list(known))


class TestVersions(unittest.TestCase):
    def test_versions_sort_numerically_and_ignore_prereleases(self):
        xml = "<metadata><versioning><versions>" + "".join(
            f"<version>{v}</version>" for v in ("0.10.0", "0.9.1", "1.4.2-rc1", "1.4.1")
        ) + "</versions></versioning></metadata>"
        self.assertEqual(tracker.parse_versions(xml), ["0.9.1", "0.10.0", "1.4.1"])


class TestNothingToDo(unittest.TestCase):
    def test_current_engine_and_a_matching_bundle_open_nothing(self):
        self.assertEqual(plan(["1.4.0", "1.4.1"], bundle=("v5", "1.4.1")), [])

    def test_an_older_bundle_engine_is_fine(self):
        self.assertEqual(plan(["1.4.1"], bundle=("v5", "1.3.0")), [])


class TestNewEngineInTheSameMajor(unittest.TestCase):
    def test_a_passing_engine_gets_a_pull_request_that_changes_only_the_pin(self):
        actions = plan(["1.4.1", "1.5.0"])
        self.assertEqual([a.kind for a in actions], ["pr"])
        pr = actions[0]
        self.assertEqual(pr.key, "chore/reseam-1.5.0")
        new = pr.pin
        self.assertEqual(new["engine"], "1.5.0")
        self.assertEqual(new["previous"]["engine"], "1.4.1")
        self.assertEqual(new["previous"]["artifacts"], PIN["artifacts"])
        self.assertNotIn("previous", new["previous"])
        for key in ("sdk", "patch_sdk"):
            art = new["artifacts"][key]
            self.assertTrue(art["coordinates"].endswith(":1.5.0"))
            self.assertEqual(art["sha256"], sha(tracker.artifact_url(art)))
        self.assertEqual(new["artifacts"]["kotlin_stdlib"]["coordinates"], PIN["artifacts"]["kotlin_stdlib"]["coordinates"])
        self.assertEqual(new["min_java"], PIN["min_java"])
        self.assertIn("Previous Reseam Engine", pr.body)
        self.assertNotIn("test on a device", pr.body)

    def test_the_newest_of_several_new_versions_is_proposed(self):
        self.assertEqual(plan(["1.4.1", "1.4.2", "1.4.3"])[0].pin["engine"], "1.4.3")

    def test_a_kotlin_version_the_engine_now_needs_is_pinned_with_its_hash(self):
        new = plan(["1.5.0"], fetch=Registry(kotlin="2.5.0"))[0].pin
        kotlin = new["artifacts"]["kotlin_stdlib"]
        self.assertTrue(kotlin["coordinates"].endswith(":2.5.0"))
        self.assertEqual(kotlin["sha256"], sha(tracker.artifact_url(kotlin)))

    def test_a_failing_smoke_test_opens_an_issue_and_no_pull_request(self):
        actions = plan(["1.5.0"], smoke=fails)
        self.assertEqual([a.kind for a in actions], ["issue"])
        self.assertIn("failed the smoke test", actions[0].title)
        self.assertIn("the engine failed to start", actions[0].body)

    def test_an_unreachable_registry_opens_an_issue_and_no_pull_request(self):
        actions = plan(["1.5.0"], fetch=Registry(broken=True))
        self.assertEqual([(a.kind, a.title) for a in actions], [("issue", "Reseam engine 1.5.0 could not be pinned")])


class TestNewMajor(unittest.TestCase):
    def test_a_new_major_is_an_issue_only_and_never_a_pull_request(self):
        actions = plan(["1.4.1", "2.0.0"])
        self.assertEqual([(a.kind, a.pin) for a in actions], [("issue", None)])
        self.assertIn("2.0.0", actions[0].title)

    def test_a_minor_update_and_a_new_major_are_reported_separately(self):
        self.assertEqual(sorted(a.kind for a in plan(["1.4.1", "1.4.2", "2.0.0"])), ["issue", "pr"])


class TestBundles(unittest.TestCase):
    def test_a_bundle_needing_a_newer_engine_than_the_pin_opens_an_issue(self):
        actions = plan(["1.4.1"], bundle=("v6.0.0", "1.5.0"))
        self.assertEqual([a.kind for a in actions], ["issue"])
        self.assertIn("v6.0.0", actions[0].title)
        self.assertIn("1.5.0", actions[0].title)

    def test_no_issue_when_the_proposed_engine_already_covers_the_bundle(self):
        actions = plan(["1.4.1", "1.5.0"], bundle=("v6.0.0", "1.5.0"))
        self.assertEqual([a.kind for a in actions], ["pr"])

    def test_the_bundle_is_still_reported_when_the_proposed_engine_failed(self):
        actions = plan(["1.5.0"], smoke=fails, bundle=("v6.0.0", "1.5.0"))
        self.assertEqual(sorted(a.kind for a in actions), ["issue", "issue"])


class TestNoRepeats(unittest.TestCase):
    def test_a_finding_that_is_already_open_is_not_reported_again(self):
        self.assertEqual(plan(["1.5.0"], known=["chore/reseam-1.5.0"]), [])
        self.assertEqual(plan(["1.5.0"], smoke=fails, known=["Reseam engine 1.5.0 failed the smoke test"]), [])
        self.assertEqual(plan(["2.0.0"], known=["Reseam engine 2.0.0 is a new major version"]), [])

    def test_only_the_open_one_is_skipped(self):
        actions = plan(["1.4.2", "2.0.0"], known=["chore/reseam-1.4.2"])
        self.assertEqual([a.kind for a in actions], ["issue"])


class TestApply(unittest.TestCase):
    def run_apply(self, actions):
        commands = []
        with TemporaryDirectory() as td:
            pin_file = Path(td) / "reseam_engine_pin.json"
            changelog = Path(td) / "CHANGELOG.md"
            info = Path(td) / ".info"
            changelog.write_text((ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), encoding="utf-8")
            info.write_text("VERSION='v1.16.0'\n", encoding="utf-8")
            tracker.apply(actions, commands.append, pin_file, changelog, info)
            written = json.loads(pin_file.read_text()) if pin_file.exists() else None
            self.files = (changelog.read_text(encoding="utf-8"), info.read_text(encoding="utf-8"))
        return commands, written

    def test_a_pull_request_is_release_ready_and_targets_main(self):
        commands, written = self.run_apply(plan(["1.5.0"]))
        self.assertEqual(written["engine"], "1.5.0")
        changelog, info = self.files
        self.assertEqual(info, "VERSION='v1.16.1'\n")
        self.assertTrue(changelog.startswith("# EnhanciPy Changelog\n\n## [v1.16.1] — Reseam engine 1.5.0"))
        self.assertIn("instead of 1.4.1", changelog)
        flat = [" ".join(c) for c in commands]
        self.assertEqual(commands[0], ["git", "checkout", "-b", "chore/reseam-1.5.0"])
        added = commands[1]
        self.assertEqual(added[:2], ["git", "add"])
        self.assertEqual([Path(p).name for p in added[2:]], ["reseam_engine_pin.json", "CHANGELOG.md", ".info"])
        self.assertIn("git push origin chore/reseam-1.5.0", flat)
        pr = next(c for c in flat if c.startswith("gh pr create"))
        self.assertTrue(pr.startswith("gh pr create --base main --head chore/reseam-1.5.0"))
        self.assertNotIn("--label", pr)
        self.assertFalse(any(re.search(r"\bmain\b", c) and c.startswith(("git push", "git merge")) for c in flat))
        self.assertFalse(any(c.startswith(("git tag", "gh release", "gh pr merge")) for c in flat))

    def test_an_issue_only_creates_an_issue_and_leaves_the_pin_alone(self):
        commands, written = self.run_apply(plan(["1.5.0"], smoke=fails))
        self.assertIsNone(written)
        self.assertEqual([c[:3] for c in commands], [["gh", "issue", "create"]])


class TestOnePinPullRequestAtATime(unittest.TestCase):
    def test_an_open_pin_pull_request_holds_back_the_next_one(self):
        actions = plan(["1.5.0"], known=["chore/reseam-1.4.9"])
        self.assertEqual(actions, [])


class TestWorkflowFile(unittest.TestCase):
    text = (ROOT / ".github" / "workflows" / "reseam-tracker.yml").read_text()

    def test_it_asks_for_no_more_than_branch_push_pull_requests_and_issues(self):
        block = re.search(r"^permissions:\n((?:  .+\n)+)", self.text, re.M).group(1)
        granted = dict(re.findall(r"^  (\S+): (\w+)", block, re.M))
        self.assertEqual(granted, {"contents": "write", "pull-requests": "write", "issues": "write"})

    def test_it_never_merges_tags_or_releases(self):
        code = "\n".join(l for l in self.text.splitlines() if not l.lstrip().startswith("#"))
        for forbidden in ("gh release", "gh pr merge", "git tag", "git push origin main", "--admin", "deps-v1"):
            self.assertNotIn(forbidden, code)


class TestStubApk(unittest.TestCase):
    """The engine itself opens the stub (checked by hand against the real engine); here its binary XML must be well formed."""

    def chunks(self, data):
        import struct

        kind, header, size = struct.unpack_from("<HHI", data, 0)
        self.assertEqual((kind, header, size), (0x0003, 8, len(data)))
        pos, found = 8, []
        while pos < size:
            ckind, _, csize = struct.unpack_from("<HHI", data, pos)
            self.assertGreater(csize, 0)
            found.append(ckind)
            pos += csize
        self.assertEqual(pos, size)
        return found

    def test_manifest_is_a_well_formed_binary_xml_with_the_package_and_uses_sdk(self):
        stub = importlib.import_module("stub_apk")
        data = stub.build_manifest("com.example.demo", 7, "2.1")
        kinds = self.chunks(data)
        self.assertEqual(kinds[:2], [0x0001, 0x0180])  # string pool, then the attribute resource ids
        self.assertEqual(kinds.count(0x0102), kinds.count(0x0103))  # every element is closed
        text = data.decode("utf-16-le", errors="ignore")
        for expected in ("com.example.demo", "2.1", "uses-sdk", "targetSdkVersion"):
            self.assertIn(expected, text)

    def test_apk_is_a_zip_with_the_manifest(self):
        stub = importlib.import_module("stub_apk")
        with TemporaryDirectory() as td:
            path = stub.write_stub_apk(Path(td) / "stub.apk")
            self.assertTrue(tracker._valid_apk(path))

    def test_a_file_that_is_not_an_apk_is_not_valid(self):
        with TemporaryDirectory() as td:
            path = Path(td) / "x.apk"
            path.write_bytes(b"nope")
            self.assertFalse(tracker._valid_apk(path))
            self.assertFalse(tracker._valid_apk(Path(td) / "missing.apk"))


class TestLatestBundle(unittest.TestCase):
    RELEASES = json.dumps([
        {"tag_name": "v6-draft", "draft": True, "assets": [{"name": "a.reseam", "browser_download_url": "u/draft"}]},
        {"tag_name": "v5.1", "assets": [{"name": "notes.txt", "browser_download_url": "u/notes"}]},
        {"tag_name": "v5.0", "assets": [{"name": "rvx.reseam", "browser_download_url": "u/rvx"}]},
    ])

    def test_the_newest_published_release_with_a_bundle_wins(self):
        got = tracker.latest_bundle(self.RELEASES, lambda url: url.encode())
        self.assertEqual(got, ("v5.0", "rvx.reseam", b"u/rvx"))

    def test_no_bundle_anywhere_gives_none(self):
        self.assertIsNone(tracker.latest_bundle("[]", lambda url: b""))


class TestSmokeTestWithoutBundle(unittest.TestCase):
    def test_no_bundle_means_the_stub_was_not_patched_and_the_smoke_test_fails(self):
        class Report:
            ok = True

            @staticmethod
            def summary():
                return "Health: ok"

        class Runtime:
            def __init__(self, *args, **kwargs):
                pass

            def health(self, native=True):
                return Report()

        original, original_host = tracker.ReseamRuntime, tracker._android_host
        tracker.ReseamRuntime = Runtime
        tracker._android_host = lambda: True
        try:
            ok, summary = tracker.smoke_test(PIN, None)
        finally:
            tracker.ReseamRuntime, tracker._android_host = original, original_host
        self.assertFalse(ok)
        self.assertIn("no bundle could be downloaded", summary)

    def test_off_android_the_native_steps_are_skipped_and_the_summary_says_so(self):
        asked = []

        class Report:
            ok = True

            @staticmethod
            def summary():
                return "✓ Launcher: compiled"

        class Runtime:
            def __init__(self, *args, **kwargs):
                pass

            def health(self, native=True):
                asked.append(native)
                return Report()

        original, original_host = tracker.ReseamRuntime, tracker._android_host
        tracker.ReseamRuntime = Runtime
        tracker._android_host = lambda: False
        try:
            ok, summary = tracker.smoke_test(PIN, None)
        finally:
            tracker.ReseamRuntime, tracker._android_host = original, original_host
        self.assertTrue(ok)
        self.assertEqual(asked, [False])
        self.assertIn("not run", summary)

    def test_a_download_or_compile_failure_still_fails_off_android(self):
        class Report:
            ok = False

            @staticmethod
            def summary():
                return "✗ Launcher: javac failed"

        class Runtime:
            def __init__(self, *args, **kwargs):
                pass

            def health(self, native=True):
                return Report()

        original, original_host = tracker.ReseamRuntime, tracker._android_host
        tracker.ReseamRuntime = Runtime
        tracker._android_host = lambda: False
        try:
            ok, _ = tracker.smoke_test(PIN, None)
        finally:
            tracker.ReseamRuntime, tracker._android_host = original, original_host
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()
