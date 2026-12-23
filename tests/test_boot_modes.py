"""Launch modes (--no-root etc.) and restoring saved patch options."""
import argparse
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

import main as entry
from src.environment import Environment
from src.patches import PatchesManager

ROOT = Path(__file__).resolve().parent.parent


def _args(**kw):
    base = dict(root=False, rish=False, no_root=False, no_privilege=False)
    base.update(kw)
    return argparse.Namespace(**base)


@pytest.mark.parametrize("kw,expected", [
    ({}, None),
    ({"root": True}, "root"),
    ({"rish": True}, "rish"),
    ({"no_root": True}, "no-root"),
    ({"no_privilege": True}, "none"),
])
def test_flag_to_override(kw, expected):
    assert entry.privilege_override(_args(**kw)) == expected


def test_help_lists_modes():
    out = subprocess.run([sys.executable, "main.py", "--help"], cwd=ROOT,
                         capture_output=True, text=True, timeout=60).stdout
    for flag in ("--no-root", "--rish", "--root", "--no-privilege", "--no-update"):
        assert flag in out


def test_no_root_never_runs_su():
    e = Environment()
    e.set_privilege_override("no-root")
    with mock.patch("src.environment.subprocess.run") as run, \
         mock.patch("src.environment.rish_available", return_value=True):
        assert e.check_privileges() == (False, True, "Rish Mode")
    run.assert_not_called()


def test_no_root_without_rish_is_nonprivileged():
    e = Environment()
    e.set_privilege_override("no-root")
    with mock.patch("src.environment.rish_available", return_value=False):
        assert e.check_privileges()[2] == "Non-privilege Mode"


def test_none_skips_rish_too():
    e = Environment()
    e.set_privilege_override("none")
    with mock.patch("src.environment.rish_available", return_value=True) as r:
        assert e.check_privileges() == (False, False, "Non-privilege Mode")
    r.assert_not_called()


def test_override_survives_refresh_and_root_still_default():
    e = Environment()
    e.set_privilege_override("no-root")
    with mock.patch("src.environment.rish_available", return_value=False):
        assert e.check_privileges(refresh=True)[0] is False
    e.set_privilege_override(None)
    ok = mock.Mock(returncode=0)
    with mock.patch("src.environment.subprocess.run", return_value=ok):
        assert e.check_privileges()[2] == "Root Mode"


def test_bad_override_rejected():
    with pytest.raises(ValueError):
        Environment().set_privilege_override("bogus")


# ---- saved option values ----------------------------------------------------

def _opts():
    return [
        {"patchName": "Branding", "key": "icon", "title": "Custom icon", "default": None, "value": None},
        {"patchName": "Branding", "key": "name", "title": "App name", "default": None, "value": None},
        {"patchName": "Shorts", "key": "hide", "title": "Hide", "default": False, "value": False},
    ]


def test_saved_values_restored_and_missing_file_reset(tmp_path):
    pm = PatchesManager(tmp_path)
    real = tmp_path / "logo.png"
    real.write_text("x")
    opts = _opts()
    opts[0]["value"] = str(tmp_path / "gone.png")
    opts[1]["value"] = "Mine"
    opts[2]["value"] = True
    pm.save_pkg_selection("Src", "com.app", {"Branding", "Shorts"}, opts)

    fresh = _opts()
    reset = pm.apply_saved_option_values("Src", "com.app", fresh)
    assert reset == ["Custom icon"]
    assert fresh[0]["value"] is None            # stale path -> default
    assert fresh[1]["value"] == "Mine"
    assert fresh[2]["value"] is True

    opts[0]["value"] = str(real)
    pm.save_pkg_selection("Src", "com.app", {"Branding", "Shorts"}, opts)
    fresh = _opts()
    assert pm.apply_saved_option_values("Src", "com.app", fresh) == []
    assert fresh[0]["value"] == str(real)


def test_selection_save_keeps_options_and_disabled_patch_values(tmp_path):
    pm = PatchesManager(tmp_path)
    opts = _opts()
    opts[1]["value"] = "Mine"
    pm.save_pkg_selection("Src", "com.app", {"Branding", "Shorts"}, opts)

    pm.save_patch_selection("Src", "com.app", {"Shorts"})        # toggle off Branding
    assert pm.get_enabled_patches_for_pkg("Src", "com.app", []) == {"Shorts"}

    # Options screen only lists enabled patches now; Branding's value survives.
    pm.save_pkg_selection("Src", "com.app", {"Shorts"}, [opts[2]])
    fresh = _opts()
    pm.apply_saved_option_values("Src", "com.app", fresh)
    assert fresh[1]["value"] == "Mine"


def test_selection_save_for_new_pkg(tmp_path):
    pm = PatchesManager(tmp_path)
    assert pm.save_patch_selection("Src", "com.new", {"A"})
    assert pm.get_enabled_patches_for_pkg("Src", "com.new", []) == {"A"}


# ---- TUI wiring ---------------------------------------------------------------

def _run_async(coro):
    import asyncio
    return asyncio.run(coro)


def test_boot_screen_shows_launch_hint_and_options_screen_restores(tmp_path):
    from src.config import config
    from src.patches import patches_mgr
    from src.tui.app import EnhancifyApp
    from src.tui.screens.main_menu import MainMenuScreen
    from src.tui.screens.boot_screen import BootScreen
    from src.tui.screens.options_edit import OptionsEditScreen

    gone = tmp_path / "gone.png"
    avail = [
        {"patchName": "Branding", "key": "icon", "title": "Custom icon", "default": None, "type": "String"},
        {"patchName": "Branding", "key": "name", "title": "App name", "default": None, "type": "String"},
    ]
    seeded = [dict(avail[0], value=str(gone)), dict(avail[1], value="Mine")]
    # must be a shipped source: startup rejects unknown ones
    patches_mgr.save_pkg_selection("Anddea", "com.app", {"Branding"}, seeded)

    async def _run():
        app = EnhancifyApp()
        async with app.run_test(size=(100, 40)) as pilot:
            for _ in range(300):
                if isinstance(app.screen, BootScreen):
                    assert app.screen.query_one("#boot-modes")
                    break
                await pilot.pause(0.01)
            for _ in range(300):
                if isinstance(app.screen, MainMenuScreen):
                    break
                await pilot.pause(0.02)
            app.selected_app = {"pkgName": "com.app", "enabled_patches": {"Branding"},
                                "available_options": avail}
            app.push_screen("options_edit_screen")
            edit = None
            for _ in range(300):
                edit = next((s for s in app.screen_stack if isinstance(s, OptionsEditScreen)), None)
                if edit is not None and edit.options_list:
                    break
                await pilot.pause(0.02)
            await pilot.pause(0.2)
            # the "file not found" notice is on top of the options screen
            assert app.screen is not edit and type(app.screen).__name__ == "MessageDialog"
            vals = {o["key"]: o["value"] for o in edit.options_list}
            assert vals == {"icon": None, "name": "Mine"}

    with mock.patch.dict(config.settings, {"SOURCE": "Anddea"}):
        _run_async(_run())
    # the stale path was also scrubbed from disk
    fresh = [dict(o, value=o["default"]) for o in avail]
    assert patches_mgr.apply_saved_option_values("Anddea", "com.app", fresh) == []
    assert fresh[0]["value"] is None and fresh[1]["value"] == "Mine"
