"""Choosing Reseam patches: the list comes from the launcher's inspect output, selections are
stored by patch id, options keep the types the bundle declares.

Seam 2: a stub ``java`` replays a scripted inspect answer, so the real Python parser, the real
patch screen and the real selection storage run without an engine.
"""
from __future__ import annotations

import asyncio
import json
import os
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("ENHANCIFY_BOOT_SECONDS", "0.01")

from src import reseam_patch
from src.assets import assets_mgr
from src.config import config
from src.environment import env
from src.patches import PatchesManager, patches_mgr
from src.reseam import ENGINE_RESEAM
from src.reseam_patch import Inspection, InspectedPatch, PatchOption
from src.reseam_runtime import LauncherExit, ReseamRuntimeError
from src.tui.app import EnhancifyApp
from src.tui.screens.main_menu import MainMenuScreen
from src.tui.screens.options_edit import OptionsEditScreen
from src.tui.screens.patch_select import PatchSelectScreen
from src.tui.widgets.dialogs import MessageDialog

from test_reseam_runtime import RuntimeCase

KEY = "ab" * 32
SOURCE = "TestReseamSource"
PKG = "com.yt"


def option(key, kind="string", default="", values=(), required=False, allows_custom=True):
    return dict(key=key, title=key.title(), description=f"{key} help", type=kind, default=default,
                required=required, values=list(values), allows_custom=allows_custom)


def patch(pid, name, description="", default=False, hidden=False, incompatible="", deps=(), versions=(), options=()):
    return dict(id=pid, name=name, description=description, default=default, hidden=hidden,
                incompatible=incompatible, supported_versions=list(versions), dependencies=list(deps),
                options=list(options))


PATCHES = [
    patch("yt.ads", "Hide ads", "Removes ads", default=True, deps=["dep.settings"],
          options=[option("count", "int", "3"), option("scale", "float", "1.5"), option("flag", "bool", "true"),
                   option("title", required=True),
                   option("tags", "string_list", "a", values=["a", "b", "c"], allows_custom=False)]),
    patch("yt.theme", "Theme", "Dark [beta] theme"),
    patch("dep.settings", "Settings", hidden=True, default=True, deps=["dep.base"]),
    patch("dep.base", "Base", hidden=True),
    patch("music.only", "Music thing", default=True, incompatible="package"),
    patch("yt.old", "Old thing", default=True, incompatible="version", versions=["0.9"]),
]
INSPECT = json.dumps({"event": "inspect", "ok": True, "package": PKG, "version": "1.0", "patches": PATCHES})


class TestInspection(unittest.TestCase):
    def inspection(self) -> Inspection:
        return reseam_patch.parse_inspection(json.loads(INSPECT))

    def test_only_visible_patches_for_this_app_are_offered(self):
        self.assertEqual([p.id for p in self.inspection().selectable()], ["yt.ads", "yt.theme", "yt.old"])

    def test_defaults_skip_patches_that_do_not_fit_the_app_version(self):
        self.assertEqual(self.inspection().default_ids(), ["yt.ads"])

    def test_ignoring_versions_also_preselects_defaults_for_other_versions_but_never_other_apps(self):
        self.assertEqual(self.inspection().default_ids(ignore_versions=True), ["yt.ads", "yt.old"])

    def test_dependencies_are_found_through_other_dependencies_and_not_repeated(self):
        names = [p.id for p in self.inspection().pulled_in(["yt.ads", "yt.theme"])]
        self.assertEqual(sorted(names), ["dep.base", "dep.settings"])
        self.assertEqual(self.inspection().pulled_in(["dep.settings", "yt.ads"]), [
            self.inspection().by_id()["dep.base"]])
        self.assertEqual(self.inspection().pulled_in(["yt.theme"]), [])


class TestOptionTypes(unittest.TestCase):
    def entries(self):
        ins = reseam_patch.parse_inspection(json.loads(INSPECT))
        return reseam_patch.option_entries(ins.by_id()["yt.ads"])

    def test_each_declared_type_keeps_its_type_and_typed_default(self):
        got = {e["key"]: (e["type"], e["default"]) for e in self.entries()}
        self.assertEqual(got, {
            "count": ("Number", 3), "scale": ("Float", 1.5), "flag": ("Boolean", True),
            "title": ("String", ""), "tags": ("List", "a"),
        })

    def test_a_list_option_offers_the_bundles_values_as_choices(self):
        tags = next(e for e in self.entries() if e["key"] == "tags")
        self.assertEqual(tags["choices"], ["a", "b", "c"])

    def test_a_list_that_allows_custom_values_is_free_text_not_a_fixed_checklist(self):
        patch_with_list = InspectedPatch(
            "x", "X", "", False, False, "", [], [],
            [PatchOption("k", "K", "", "string_list", "a", values=["a", "b"], allows_custom=True)],
        )
        self.assertEqual(reseam_patch.option_entries(patch_with_list)[0]["choices"], [])

    def test_only_changed_values_of_enabled_patches_are_sent(self):
        entries = self.entries()
        for e in entries:
            if e["key"] == "count":
                e["value"] = 9
            if e["key"] == "flag":
                e["value"] = False
            if e["key"] == "tags":
                e["value"] = "a, c"
        self.assertEqual(reseam_patch.job_options(entries, ["yt.ads"]),
                         {"yt.ads": {"count": "9", "flag": "false", "tags": "a,c"}})
        self.assertEqual(reseam_patch.job_options(entries, ["yt.theme"]), {})


class TestSelectionStorage(unittest.TestCase):
    def test_selection_round_trips_by_id_per_source_and_app(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            pm = PatchesManager(Path(td))
            pm.save_patch_selection("S", "com.a", {"x.one"}, by_id=True)
            pm.save_patch_selection("S", "com.b", {"x.two"}, by_id=True)
            pm.save_patch_selection("Other", "com.a", {"Name"})
            self.assertEqual(pm.get_enabled_patches_for_pkg("S", "com.a", [], by_id=True), {"x.one"})
            self.assertEqual(pm.get_enabled_patches_for_pkg("S", "com.b", [], by_id=True), {"x.two"})
            self.assertEqual(pm.get_enabled_patches_for_pkg("Other", "com.a", []), {"Name"})

    def test_id_and_name_selections_never_share_a_file_and_the_notice_comes_once(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            pm = PatchesManager(Path(td))
            pm.save_patch_selection("S", "com.old", {"Remove Ads"})  # a name-keyed pick (stable channel)
            self.assertTrue(pm.begin_id_selection("S"))
            self.assertFalse(pm.begin_id_selection("S"))
            pm.save_patch_selection("S", "com.old", {"x.one"}, by_id=True)
            pm.save_patch_selection("S", "com.late", {"Hide Ads"})  # saved later on the stable channel
            self.assertFalse(pm.begin_id_selection("S"))  # no second notice, nothing wiped
            self.assertEqual(pm.get_enabled_patches_for_pkg("S", "com.old", [], by_id=True), {"x.one"})
            self.assertEqual(pm.get_enabled_patches_for_pkg("S", "com.old", []), {"Remove Ads"})
            self.assertEqual(pm.get_enabled_patches_for_pkg("S", "com.late", []), {"Hide Ads"})
            self.assertEqual(pm.get_enabled_patches_for_pkg("S", "com.late", [], by_id=True), set())

    def test_other_sources_files_keep_their_exact_shape(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            pm = PatchesManager(Path(td))
            pm.save_patch_selection("Classic", "com.a", {"Name"})
            pm.save_pkg_selection("Classic", "com.a", {"Name"}, [])
            self.assertEqual(pm.load_saved_patches("Classic"),
                             [{"pkgName": "com.a", "patches": ["Name"], "options": []}])


class TestInspectCommand(RuntimeCase):
    def setUp(self):
        super().setUp()
        self.apk = self.td / "yt.apk"
        self.apk.write_bytes(b"apk")
        self.bundle = self.td / "Patches-v5.reseam"

    def script(self, *lines, exit_code=0):
        path = self.td / "launcher-output.txt"
        path.write_text("\n".join(lines) + "\n")
        os.environ["STUB_LAUNCHER_FILE"] = str(path)
        os.environ["STUB_LAUNCHER_EXIT"] = str(exit_code)

    def inspect(self):
        return reseam_patch.inspect_bundle(self.rt, self.apk, self.bundle, KEY, "arm64-v8a")

    def test_the_launcher_gets_the_apk_bundle_key_and_abi_and_its_answer_is_parsed(self):
        self.script("WARNING: noise from the JVM", INSPECT)
        ins = self.inspect()
        self.assertEqual(ins.package, PKG)
        self.assertEqual(len(ins.patches), len(PATCHES))
        line = [l for l in self.calls("java") if ".Main inspect" in l][-1]
        args = line.split("app.enhancipy.launcher.Main ", 1)[1].split()
        pairs = {args[i]: args[i + 1] for i in range(1, len(args) - 1, 2)}
        self.assertEqual(args[0], "inspect")
        self.assertEqual(pairs, {"--apk": str(self.apk), "--bundle": str(self.bundle), "--trust": KEY,
                                 "--abi": "arm64-v8a"})

    def test_a_refused_bundle_raises_the_launchers_reason(self):
        self.script(json.dumps({"event": "result", "ok": False, "message": "signer not trusted", "failed": []}),
                    exit_code=int(LauncherExit.UNTRUSTED_OR_ENGINE_MISMATCH))
        with self.assertRaises(ReseamRuntimeError) as ctx:
            self.inspect()
        self.assertIn("signer not trusted", str(ctx.exception))
        self.assertIn("refused", str(ctx.exception))


def _run_async(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


async def _wait_for(pilot, predicate, attempts: int = 80, delay: float = 0.05) -> bool:
    for _ in range(attempts):
        await pilot.pause()
        if predicate():
            return True
        await asyncio.sleep(delay)
    return False


class TestPatchScreen(RuntimeCase):
    """The real patch screen, opened the way the app opens it, over a stub launcher."""

    def setUp(self):
        super().setUp()
        self.apk = self.td / "yt.apk"
        self.apk.write_bytes(b"apk")
        self.bundle = self.td / "Patches-v5.reseam"
        self.bundle.write_bytes(b"b")
        os.environ["STUB_LAUNCHER_FILE"] = str(self.write_answer(INSPECT))
        for target in (
            mock.patch("src.tui.screens.patch_select.latest_bundle", return_value=self.bundle),
            mock.patch.object(assets_mgr.trust, "pinned", return_value=KEY),
            mock.patch("src.tui.screens.patch_select.get_runtime", return_value=self.rt),
            mock.patch.object(env, "get_arch", return_value="arm64-v8a"),
            mock.patch.object(env, "check_network", return_value=(True, True, "Online")),
            mock.patch.object(env, "check_privileges", return_value=(False, False, "No")),
        ):
            target.start()
            self.addCleanup(target.stop)
        patches_mgr.save_patches(SOURCE, [])
        patches_mgr.get_patches_file(SOURCE, by_id=True).unlink(missing_ok=True)
        previous = config.get("SOURCE", "Anddea")
        self.addCleanup(config.set, "SOURCE", previous)

    def write_answer(self, *lines) -> Path:
        path = self.td / "answer.txt"
        path.write_text("\n".join(lines) + "\n")
        return path

    def open_screen(self, scenario):
        async def run():
            app = EnhancifyApp()
            async with app.run_test(size=(100, 40)) as pilot:
                self.assertTrue(await _wait_for(pilot, lambda: isinstance(app.screen, MainMenuScreen)))
                config.set("SOURCE", SOURCE)  # the app falls back from an unregistered source while starting
                app.selected_app = {
                    "appName": "YouTube", "version": "1.0", "pkgName": PKG,
                    "engine": ENGINE_RESEAM, "apk_path": str(self.apk),
                }
                app.open_patch_selection()
                await scenario(app, pilot)

        _run_async(run())

    @staticmethod
    def screen(app):
        return next((s for s in app.screen_stack if isinstance(s, PatchSelectScreen)), None)

    async def loaded(self, app, pilot):
        self.assertTrue(await _wait_for(
            pilot, lambda: (s := self.screen(app)) is not None and s.inspection is not None
        ), "the patch list never loaded")
        return self.screen(app)

    def test_the_list_shows_the_bundles_patches_with_defaults_and_shown_dependencies(self):
        async def scenario(app, pilot):
            screen = await self.loaded(app, pilot)
            self.assertEqual([p["name"] for p in screen.all_patches], ["yt.ads", "yt.old", "yt.theme"])
            self.assertEqual(screen.enabled_patches, {"yt.ads"})
            self.assertEqual(len(screen.query_one("#patches-list").children), 3)
            self.assertIn("Removes ads", screen.patch_descriptions["yt.ads"])
            self.assertIn("Also applies: Settings", screen.patch_descriptions["yt.ads"])
            label = screen.query_one("#patch-deps-label")
            self.assertTrue(label.display)
            self.assertIn("Settings", str(label.render()))
            self.assertIn("Base", str(label.render()))  # a dependency of a dependency is shown too

            screen.enabled_patches = {"yt.theme"}
            screen.filter_and_display()
            self.assertFalse(screen.query_one("#patch-deps-label").display)

            # still answering input
            app.push_screen(MessageDialog("t", "m"))
            self.assertTrue(await _wait_for(pilot, lambda: isinstance(app.screen, MessageDialog)))
            await pilot.click("#btn-ok")
            self.assertTrue(await _wait_for(pilot, lambda: isinstance(app.screen, PatchSelectScreen)))

        self.open_screen(scenario)

    def test_selection_is_stored_by_id_and_remembered_for_the_next_run(self):
        async def first(app, pilot):
            screen = await self.loaded(app, pilot)
            screen.enabled_patches = {"yt.ads"}
            screen.action_select_all()

        self.open_screen(first)
        saved = patches_mgr.load_saved_patches(SOURCE, by_id=True)
        self.assertEqual(saved[0]["patches"], ["yt.ads", "yt.old", "yt.theme"])
        self.assertEqual(patches_mgr.load_saved_patches(SOURCE), [])  # the name-keyed file is untouched

        async def second(app, pilot):
            screen = await self.loaded(app, pilot)
            self.assertEqual(screen.enabled_patches, {"yt.ads", "yt.old", "yt.theme"})

        self.open_screen(second)

    def test_the_old_name_based_selection_is_reset_with_a_notice_the_first_time_only(self):
        patches_mgr.save_patch_selection(SOURCE, PKG, {"Hide ads", "Remove Ads"})  # saved before v5

        async def first(app, pilot):
            screen = await self.loaded(app, pilot)
            self.assertIsInstance(app.screen, MessageDialog)
            self.assertEqual(screen.enabled_patches, {"yt.ads"})  # back to the defaults
            await pilot.click("#btn-ok")
            self.assertTrue(await _wait_for(pilot, lambda: isinstance(app.screen, PatchSelectScreen)))

        self.open_screen(first)

        async def second(app, pilot):
            await self.loaded(app, pilot)
            self.assertIsInstance(app.screen, PatchSelectScreen, "the notice came back")

        self.open_screen(second)

    def test_a_refused_bundle_is_explained_and_the_screen_stays_usable(self):
        os.environ["STUB_LAUNCHER_FILE"] = str(self.write_answer(
            json.dumps({"event": "result", "ok": False, "message": "signer not trusted", "failed": []})))
        os.environ["STUB_LAUNCHER_EXIT"] = str(int(LauncherExit.UNTRUSTED_OR_ENGINE_MISMATCH))

        async def scenario(app, pilot):
            self.assertTrue(await _wait_for(pilot, lambda: isinstance(app.screen, MessageDialog)))
            self.assertIsNone(self.screen(app).inspection)
            await pilot.click("#btn-ok")
            self.assertTrue(await _wait_for(pilot, lambda: isinstance(app.screen, PatchSelectScreen)))

        self.open_screen(scenario)

    def test_next_hands_ids_and_typed_options_to_the_options_screen(self):
        async def scenario(app, pilot):
            screen = await self.loaded(app, pilot)
            screen.action_next()
            self.assertTrue(await _wait_for(pilot, lambda: isinstance(app.screen, OptionsEditScreen)))
            self.assertEqual(app.selected_app["enabled_patches"], {"yt.ads"})
            options = app.screen.options_list
            self.assertEqual({o["key"]: o["type"] for o in options},
                             {"count": "Number", "scale": "Float", "flag": "Boolean", "title": "String", "tags": "List"})
            self.assertEqual({o["patchLabel"] for o in options}, {"Hide ads"})

        self.open_screen(scenario)

    def test_a_required_option_left_empty_stops_start_patching_and_is_named(self):
        async def scenario(app, pilot):
            screen = await self.loaded(app, pilot)
            screen.action_next()
            self.assertTrue(await _wait_for(pilot, lambda: isinstance(app.screen, OptionsEditScreen)))
            options_screen = app.screen
            options_screen.action_start_patching()
            self.assertTrue(await _wait_for(pilot, lambda: isinstance(app.screen, MessageDialog)))
            self.assertNotIn("configured_options", app.selected_app)
            await pilot.click("#btn-ok")
            self.assertTrue(await _wait_for(pilot, lambda: app.screen is options_screen))
            next(o for o in options_screen.options_list if o["key"] == "title")["value"] = "My title"
            with mock.patch.object(app, "push_screen") as push:
                options_screen.action_start_patching()
            push.assert_called_once_with("patch_progress_screen")

        self.open_screen(scenario)


if __name__ == "__main__":
    unittest.main()
