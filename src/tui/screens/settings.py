"""
Enhancify Configure Screen
Opening Configure shows category buttons — Appearance & Themes,
Configuration Modules, Features Toggles, Rish Installer Flags, Auto Cleanup.
Pressing a category opens a small centred dialog with its options.
Feature / Optimization and Rish Installer flag options are animated custom
switches with a Save button (changes apply only on Save).
"""

from typing import Dict, List, Optional

from textual import work
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import Button, Label

from src.config import config
from src.tui.screens.base import BaseScreen
from src.theme import get_current_theme
from src.tui.widgets.dialogs import (
    AppearanceDialog,
    ConfigModulesDialog,
    InputDialog,
    MessageDialog,
    ProgressModal,
    SelectDialog,
    ToggleSwitchDialog,
)
from src.tui.widgets.button_bar import ButtonBar


TOGGLE_KEYS = [
    ("OPTIMIZE_LIBS", "Optimize Libs (RipLibs)", "Strip unused native CPU architecture binaries from APK"),
    ("CLI_RIPLIB_ANTISPLIT", "Strip Libs After Patching (.mpp sources)", "The patch CLI strips unused CPU architectures after patching, and Optimize Libs no longer rewrites the app first. In Root mode this happens whenever Optimize Libs is on, even with this switch off. Reseam sources ignore this"),
    ("LAUNCH_APP_AFTER_MOUNT", "Auto Launch After Mount", "Automatically launch patched application after install/mount"),
    ("ALLOW_APP_VERSION_DOWNGRADE", "Allow Version Downgrades", "Permit installing APK with lower version code"),
    ("USE_PRE_RELEASE", "Use Pre-release Patches", "Fetch and use bleeding-edge pre-release patches & CLI"),
    ("DISABLE_NETWORK_ACCELERATION", "Disable Network Acceleration", "Use standard downloader instead of aria2c multi-thread"),
    ("Use_CUSTOM_KEYSTORE", "Use Custom Keystore", "Sign patched APK with your custom cryptographic keystore"),
    ("USE_PARALLEL_GC", "Parallel Garbage Collection", "Enable multi-threaded Java ParallelGC engine"),
    ("CACHE_CLI", "Cache CLI Jar (.mpp sources)", "Cache downloaded CLI binaries locally across runs. Reseam sources need no CLI"),
    ("ENABLE_MULTIPATCHER", "Multi-Patcher (Experimental, .mpp sources)", "Combine and merge patches from up to 3 sources. Reseam sources ignore this"),
    ("AUTO_UPDATE", "Auto Update", "Automatically check for and install EnhanciPy updates on launch"),
    ("IGNORE_APP_VERSIONS", "Ignore App Versions (Reseam)", "Patch any app version, not just the ones a bundle lists. The app may crash or misbehave"),
    ("LEAVE_OUT_FAILED_PATCHES", "Leave Out Failed Patches (Reseam)", "Skip a failed patch and finish the build. Patches that depend on it may not run, so the app can lack features you chose"),
    ("PREVIOUS_RESEAM_ENGINE", "Previous Reseam Engine", "Off: always use the newest engine. On: if the engine fails to start or crashes, EnhanciPy warns you and offers to retry with the previous engine from the last release"),
]

CLEANUP_CHOICES = [("Off", "off"), *((f"Unused for {d} days", str(d)) for d in (3, 7, 14, 30))]


RISH_FLAGS = [
    ("SKIP_VERIFICATION", "Skip Signature Verification", "Pass --skip-verification to Rish installer"),
    ("BYPASS_LOW_TARGET_SDK_BLOCK", "Bypass Low Target SDK Block", "Pass --bypass-low-target-sdk-block to Rish installer"),
]


class SettingsScreen(BaseScreen):
    """Configure screen — category buttons, options in small centred dialogs."""

    BINDINGS = [
        ("t", "theme_select", "Change Theme"),
        ("b", "back", "Back"),
        ("escape", "back", "Back"),
    ]

    def compose_content(self) -> ComposeResult:
        # Single card: with two auto-height cards Textual 8.x splits the
        # container between them, which squashes the button rows.
        with Vertical(classes="card"):
            yield Label("⚙️ Configure", classes="card-title")
            yield Label("Open a module below to manage its options:", classes="card-desc")

            with ButtonBar():
                yield Button("🎨 Appearance & Themes", id="cat-appearance", classes="btn-primary")
                yield Button("🔧 Configuration Modules", id="cat-modules")

            with ButtonBar():
                yield Button("⚡ Features Toggles", id="cat-features")
                yield Button("🛡️ Rish Installer Flags", id="cat-rish")
                yield Button("🧹 Auto Cleanup", id="cat-cleanup")

            # Live summary of current toggle states (updates after Save)
            yield Label("📊 Current State", classes="card-title")
            yield Label("", id="state-summary", classes="card-desc")

            with ButtonBar():
                yield Button("🔙 Back to Main Menu [B]", id="btn-back", classes="btn-secondary")

    def on_mount(self) -> None:
        self.refresh_summary()

    def refresh_summary(self) -> None:
        """Show a compact on/off summary of features + rish flags."""
        try:
            feat_on = sum(1 for key, _t, _d in TOGGLE_KEYS if config.is_on(key))
            flag_on = sum(1 for key, _t, _d in RISH_FLAGS if config.is_on(key))
            cleanup = {v: k for k, v in CLEANUP_CHOICES}.get(config.get("AUTO_CLEANUP_DAYS"), "Off")
            self.query_one("#state-summary", Label).update(
                f"Feature & Optimization: [bold $enh-accent]{feat_on}[/] ON / {len(TOGGLE_KEYS)}  ·  "
                f"Rish Flags: [bold $enh-accent]{flag_on}[/] ON / {len(RISH_FLAGS)}  ·  "
                f"Auto Cleanup: [bold $enh-accent]{cleanup}[/]"
            )
        except Exception:
            pass

    # ------------------------------------------------------------- category

    def open_appearance_dialog(self) -> None:
        cur_theme = get_current_theme()
        dlg = AppearanceDialog(
            theme_name=cur_theme.name,
            theme_description=cur_theme.description,
            theme_color=cur_theme.accent,
        )
        self.app.push_screen(dlg, self._on_appearance_result)

    def _on_appearance_result(self, result: Optional[str]) -> None:
        if result == "switch_theme":
            self.action_theme_select()

    def open_modules_dialog(self) -> None:
        self.app.push_screen(ConfigModulesDialog(), self._on_modules_result)

    def _on_modules_result(self, result: Optional[str]) -> None:
        if result == "custom_sources":
            self.app.push_screen("custom_sources_screen")
        elif result == "keystore":
            self.app.push_screen("keystore_mgr_screen")
        elif result == "token":
            self.app.push_screen("token_mgr_screen")
        elif result == "apkmirror":
            self.configure_apkmirror()
        elif result == "backup":
            from src.features import storage_ops

            count, msg = storage_ops.backup_stock_apps()
            self.app.push_screen(MessageDialog("Backup Result", msg))
        elif result == "auto_upgrade":
            from src.features import storage_ops

            modal = ProgressModal("Auto Upgrade", "Checking for package updates via pkg...")
            self.app.push_screen(modal)
            self.run_auto_upgrade_worker(modal)
        elif result == "dependencies":
            modal = ProgressModal("Runtime Dependencies", "Checking bin/aapt2, bin/APKEditor.jar and the Reseam engine...")
            self.app.push_screen(modal)
            self.run_deps_worker(modal)

    def open_features_dialog(self) -> None:
        initial = {key: config.is_on(key) for key, _t, _d in TOGGLE_KEYS}
        dlg = ToggleSwitchDialog(
            title="⚡ Feature & Optimization Toggles",
            options=TOGGLE_KEYS,
            initial=initial,
        )
        self.app.push_screen(dlg, self._on_features_result)

    def open_rish_dialog(self) -> None:
        initial = {key: config.is_on(key) for key, _t, _d in RISH_FLAGS}
        dlg = ToggleSwitchDialog(
            title="🛡️ Rish Installer Flags",
            options=RISH_FLAGS,
            initial=initial,
        )
        self.app.push_screen(dlg, self._on_rish_result)

    def open_cleanup_dialog(self) -> None:
        dlg = SelectDialog(
            title="🧹 Auto Cleanup",
            prompt="At startup, delete downloaded CLI jars and patches you have not used for this long. "
            "Imported patch files and downloaded apps are kept.",
            choices=CLEANUP_CHOICES,
            current_value=config.get("AUTO_CLEANUP_DAYS"),
        )
        self.app.push_screen(dlg, self._on_cleanup_result)

    def _on_cleanup_result(self, result: Optional[str]) -> None:
        if result:
            config.set("AUTO_CLEANUP_DAYS", result)
            self.refresh_summary()

    # ------------------------------------------------------------ save apply

    def _apply_toggles(self, values: Dict[str, bool]) -> List[tuple]:
        """Write values to config; returns [(key, new_state)] that changed."""
        changed: List[tuple] = []
        for key, new_state in values.items():
            if config.is_on(key) != bool(new_state):
                config.set(key, "on" if new_state else "off")
                changed.append((key, bool(new_state)))
        return changed

    def _on_features_result(self, result: Optional[Dict[str, bool]]) -> None:
        if not result:
            return
        changed = self._apply_toggles(result)
        self.refresh_summary()
        for key, new_state in changed:
            if key == "USE_PRE_RELEASE":
                if new_state:
                    self.app.push_screen(
                        MessageDialog(
                            "Pre-release Enabled",
                            "Pre-release patches enabled!\n"
                            "These patches are under active development and may be unstable.\n\n"
                            "Next: open Source Selection and press Refresh Tags [R]\n"
                            "to fetch prerelease tags, then re-download assets.",
                        )
                    )
                else:
                    self.app.push_screen(
                        MessageDialog(
                            "Stable Channel",
                            "Switched back to stable releases.\n\n"
                            "Next: open Source Selection and press Refresh Tags [R]\n"
                            "to show stable tags again.",
                        )
                    )
            elif key == "ENABLE_MULTIPATCHER" and new_state:
                self.app.push_screen(
                    MessageDialog("Warning", "Multi-Patcher is experimental!\nCombining patches from multiple sources may cause runtime conflicts.")
                )
            elif key == "Use_CUSTOM_KEYSTORE" and new_state:
                from src.features import keystore_mgr
                active, reason = keystore_mgr.resolve_active_keystore()
                if active is None:
                    self.app.push_screen(
                        MessageDialog(
                            "Custom Keystore Not Ready",
                            f"{reason}\n\nPatching stays blocked until a keystore is set up, or this toggle is turned off.",
                        )
                    )
        if not changed:
            self.app.push_screen(MessageDialog("Saved", "No changes to save."))

    def _on_rish_result(self, result: Optional[Dict[str, bool]]) -> None:
        if not result:
            return
        changed = self._apply_toggles(result)
        self.refresh_summary()
        if not changed:
            self.app.push_screen(MessageDialog("Saved", "No changes to save."))

    # --------------------------------------------------------------- buttons

    def on_button_pressed(self, event: Button.Pressed) -> None:
        btn_id = event.button.id
        if btn_id == "cat-appearance":
            self.open_appearance_dialog()
        elif btn_id == "cat-modules":
            self.open_modules_dialog()
        elif btn_id == "cat-features":
            self.open_features_dialog()
        elif btn_id == "cat-rish":
            self.open_rish_dialog()
        elif btn_id == "cat-cleanup":
            self.open_cleanup_dialog()
        elif btn_id == "btn-back":
            self.action_back()

    @work(thread=True)
    def run_auto_upgrade_worker(self, modal: ProgressModal) -> None:
        from src.features import storage_ops

        ok, msg = storage_ops.auto_upgrade_dependencies()
        self.app.call_from_thread(modal.safe_dismiss)
        self.app.call_from_thread(
            self.app.push_screen,
            MessageDialog("Auto Upgrade Result", msg),
        )

    @work(thread=True)
    def run_deps_worker(self, modal: ProgressModal) -> None:
        from src.deps import deps

        ok, summary = deps.ensure(
            progress_callback=lambda label, cur, total: modal.update_message(
                f"Downloading {label}... {int(cur * 100 / total) if total else 0}%"
            )
        )
        from src.reseam_runtime import get_runtime

        report = get_runtime().health(progress=modal.update_message)
        self.app.call_from_thread(modal.safe_dismiss)
        self.app.call_from_thread(
            self.app.push_screen,
            MessageDialog(
                "Runtime Dependencies",
                f"{summary}\n\nLocation: {deps.bin_dir}\n\nReseam engine:\n{report.summary()}",
            ),
        )

    def action_theme_select(self) -> None:
        self.app.push_screen("theme_select_screen")

    def configure_apkmirror(self) -> None:
        cur_limit = config.get_apkmirror_page_limit()

        def handle_limit(res: Optional[str]) -> None:
            if res is not None:
                try:
                    val = int(res)
                    if val > 0:
                        config.set_apkmirror_page_limit(val)
                        self.app.push_screen(MessageDialog("Saved", f"APKMirror max page limit set to {val}"))
                        return
                except ValueError:
                    pass
                self.app.push_screen(MessageDialog("Invalid Input", "Must be a positive integer!"))

        self.app.push_screen(
            InputDialog(
                title="APKMirror Scraper Config",
                prompt="Enter max pages to scrape for version lists (default: 5):",
                initial_value=str(cur_limit),
            ),
            handle_limit,
        )

    def action_back(self) -> None:
        self.app.pop_screen()
