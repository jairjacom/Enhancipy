"""
Enhancify Live Patch Execution & Log Viewer Screen
Executes the CLI patcher, streams live console output, renders progress,
and handles one-click installation or log sharing upon completion.
"""

import shutil
import logging
import subprocess
import time
from pathlib import Path
from typing import Optional

from textual import work
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import Button, Label, ProgressBar, RichLog

from src.assets import assets_mgr
from src.config import config
from src.environment import env
from src.installer import CONFLICT_SIGNATURE_MISMATCH, CONFLICT_VERSION_DOWNGRADE, InstallResult, app_installer, rish_export_name
from src.patcher import PatchExecutionConfig, input_apk_for, patcher_engine
from src.reseam import ENGINE_RESEAM, latest_bundle, load_pin, previous_pin
from src.sources import sources_mgr
from src.theme import palette
from src.tui.screens.base import BaseScreen
from src.tui.screens.main_menu import MainMenuScreen
from src.tui.widgets.dialogs import ConfirmDialog, MessageDialog, ProgressModal
from src.tui.widgets.button_bar import ButtonBar


logger = logging.getLogger(__name__)


class PatchProgressScreen(BaseScreen):
    """Live patch execution console and installer."""

    BINDINGS = [
        ("i", "install", "Install & Finalize"),
        ("s", "share_logs", "Share Logs"),
        ("m", "main_menu", "Main Menu"),
    ]

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.patch_in_progress = False
        self.patch_success = False
        self.output_apk: Optional[Path] = None
        self._install_ctx: dict = {}

    def compose_content(self) -> ComposeResult:
        app_info = getattr(self.app, "selected_app", {})
        app_name = app_info.get("appName", "App")
        app_ver = app_info.get("version", "")
        source_name = config.get("SOURCE", "Anddea")

        with Vertical(classes="card"):
            yield Label(f"🚀 Patching [bold $enh-accent]{app_name} {app_ver}[/] with [bold $enh-accent-2]{source_name}[/]", classes="card-title")
            yield Label("Status: [bold $enh-warning]Initializing JVM & CLI Patcher...[/]", id="status-label", classes="card-desc")
            yield ProgressBar(total=100, show_eta=False, id="progress-bar")
            yield Label("Elapsed: 0s", id="elapsed-label", classes="card-desc")

            with ButtonBar(id="action-buttons"):
                yield Button("⚡ Install & Finalize [I]", id="btn-install", classes="btn-primary", disabled=True)
                yield Button("📤 Share Logs [S]", id="btn-share")
                yield Button("🏠 Main Menu [M]", id="btn-menu", classes="btn-secondary")

        with Vertical(classes="card log-card"):
            yield Label("📜 Live Console Output", classes="card-title")
            # markup off: patcher output is shown as written, "[...]" included.
            yield RichLog(id="log-viewer", highlight=True, wrap=True, min_width=1)

    def on_mount(self) -> None:
        self.start_patching_process()

    def start_patching_process(self) -> None:
        """Initialize parameters and start worker."""
        app_info = getattr(self.app, "selected_app", {})
        app_name = app_info.get("appName", "")
        app_ver = app_info.get("version", "1.0")
        pkg_name = app_info.get("pkgName", "")
        source_name = config.get("SOURCE", "Anddea")
        enabled_patches = app_info.get("enabled_patches", set())
        options_list = app_info.get("configured_options", [])

        # Paths
        input_apk = input_apk_for(app_info, assets_mgr.workspace_dir)

        output_apk = assets_mgr.workspace_dir / "apps" / app_name / f"{app_ver}-{source_name}.apk"
        self.output_apk = output_apk
        # Stock APK that was patched; root mode may need it to install the base app.
        self.input_apk = Path(input_apk)

        if app_info.get("skip_patch") and output_apk.exists():
            self._show_reused_patch_state()
            return

        # Find CLI and Patches. Multiple versions can accumulate on disk across updates, so the
        # CLI is the one that listed this source's bundle (see AssetsManager.cli_for_source), not
        # the newest file; the bundle is the most recently downloaded one.
        local_src = sources_mgr.get_local_source(source_name)
        if local_src:
            # Imported bundle: use the same CLI that generated its patch list.
            pinned, _ = assets_mgr.select_cli_for_bundle(local_src.patcher_version)
            cli_jar = pinned
        else:
            cli_jar = assets_mgr.cli_for_source(source_name)
        src_dir = assets_mgr.assets_dir / source_name
        patch_files = list(src_dir.glob("Patches-*.*"))
        # The app list says which engine this app came from; never mix formats by file age
        # (a source can hold both a .mpp and a .reseam after switching channels).
        want_reseam = app_info.get("engine") == ENGINE_RESEAM
        if want_reseam:
            newest = latest_bundle(src_dir)
            patch_bins = [newest] if newest else []
        else:
            patch_bins = [p for p in patch_files if p.suffix.lower() == ".mpp"]

        # A Reseam bundle is run by the launcher; every other bundle needs a CLI jar.
        if not patch_bins or not Path(input_apk).exists() or (not want_reseam and not cli_jar):
            self.app.push_screen(
                MessageDialog("Error", "Missing input APK, CLI jar, or patches bundle!")
            )
            return

        latest_patch_bin = max(patch_bins, key=lambda p: p.stat().st_mtime)
        latest_cli_jar = None if want_reseam else cli_jar
        # Also reached without a release fetch (imported APK after a failed one).
        assets_mgr.mark_used(source_name, latest_cli_jar)

        cfg = PatchExecutionConfig(
            source_name=source_name,
            app_name=app_name,
            app_version=app_ver,
            pkg_name=pkg_name,
            input_apk_path=Path(input_apk),
            output_apk_path=output_apk,
            cli_jar=latest_cli_jar,
            patches_file=latest_patch_bin,
            enabled_patches=enabled_patches,
            patch_options=options_list,
        )

        self.patch_in_progress = True
        self._start_elapsed_timer()
        self.run_patcher_worker(cfg)

    @staticmethod
    def _fmt_elapsed(secs: float) -> str:
        m, s = divmod(int(secs), 60)
        return f"{m}m {s:02d}s" if m else f"{s}s"

    def _start_elapsed_timer(self) -> None:
        self._t0 = time.monotonic()
        self._elapsed_timer = self.set_interval(1.0, self._tick_elapsed)

    def _tick_elapsed(self) -> None:
        try:
            self.query_one("#elapsed-label", Label).update(
                f"Elapsed: {self._fmt_elapsed(time.monotonic() - self._t0)}"
            )
        except Exception:
            pass

    def _show_reused_patch_state(self) -> None:
        """Reusing an already-patched APK (user picked 'Install' on the
        classic bash findPatchedApp prompt) — skip straight to the success
        state instead of re-running the CLI patcher."""
        self.patch_success = True
        pal = palette()
        self.query_one("#log-viewer", RichLog).write(
            f"[bold {pal['accent']}]Reusing previously patched APK — skipping patch step.[/]"
        )
        self.query_one("#progress-bar", ProgressBar).update(progress=100)
        self.query_one("#status-label", Label).update(
            "Status: [bold $enh-accent]✓ Using existing patched APK![/]"
        )
        self.query_one("#btn-install", Button).disabled = False

    @work(thread=True)
    def run_patcher_worker(self, cfg: PatchExecutionConfig) -> None:
        def log_cb(line: str) -> None:
            def write_log():
                try:
                    self.query_one("#log-viewer", RichLog).write(line)
                except Exception:
                    pass
            self.app.call_from_thread(write_log)

        def prog_cb(pct: float, msg: str) -> None:
            def update_ui():
                try:
                    self.query_one("#status-label", Label).update(f"Status: [bold $enh-accent-2]{msg}[/]")
                    self.query_one("#progress-bar", ProgressBar).update(progress=int(pct * 100))
                except Exception:
                    pass
            self.app.call_from_thread(update_ui)

        success, msg = patcher_engine.run_patch(cfg, log_cb, prog_cb)
        self.patch_success = success
        self.patch_in_progress = False

        def finalize_ui():
            try:
                total = time.monotonic() - self._t0
                self._elapsed_timer.stop()
                self.query_one("#elapsed-label", Label).update(
                    f"Patching took {self._fmt_elapsed(total)}"
                )
                pbar = self.query_one("#progress-bar", ProgressBar)
                status_lbl = self.query_one("#status-label", Label)
                btn_install = self.query_one("#btn-install", Button)

                if success:
                    pbar.update(progress=100)
                    status_lbl.update("Status: [bold $enh-accent]✓ Patching Succeeded![/]")
                    btn_install.disabled = False
                    self.app.push_screen(MessageDialog("Success", "Patching completed successfully! Click 'Install & Finalize' to install or export."))
                else:
                    status_lbl.update("Status: [bold $enh-danger]✗ Patching Failed![/]")
                    if (
                        patcher_engine.last_engine_failed
                        and config.is_on("PREVIOUS_RESEAM_ENGINE")
                        and not cfg.use_previous_engine
                    ):
                        self._offer_previous_engine(cfg, msg)
                    else:
                        self.app.push_screen(MessageDialog("Patching Failed", msg))
            except Exception:
                pass

        self.app.call_from_thread(finalize_ui)

    def _offer_previous_engine(self, cfg: PatchExecutionConfig, msg: str) -> None:
        """The engine itself failed and the user opted in: offer the same build on the previous engine."""
        older = previous_pin(load_pin())
        if older is None:
            self.app.push_screen(
                MessageDialog("Patching Failed", f"{msg}\n\nNo previous Reseam engine is available to retry with.")
            )
            return
        self.app.push_screen(
            ConfirmDialog(
                "Reseam Engine Failed",
                f"{msg}\n\nThe newest engine failed, and this may be the engine rather than the patch bundle. "
                f"Retry the same build with the previous engine ({older['engine']})?",
                yes_label="Yes, Retry",
                no_label="No, Cancel",
                yes_class="btn-success",
                no_class="btn-danger",
            ),
            lambda retry: self._retry_previous_engine(cfg) if retry else None,
        )

    def _retry_previous_engine(self, cfg: PatchExecutionConfig) -> None:
        cfg.use_previous_engine = True
        self.query_one("#progress-bar", ProgressBar).update(progress=0)
        self.query_one("#status-label", Label).update(
            "Status: [bold $enh-warning]Retrying with the previous engine...[/]"
        )
        self.patch_in_progress = True
        self._start_elapsed_timer()
        self.run_patcher_worker(cfg)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        btn_id = event.button.id
        if btn_id == "btn-install":
            self.action_install()
        elif btn_id == "btn-share":
            self.action_share_logs()
        elif btn_id == "btn-menu":
            self.action_main_menu()

    def action_install(self) -> None:
        """Trigger installer."""
        if not self.output_apk or not self.output_apk.exists():
            self.app.push_screen(MessageDialog("Error", "Patched APK file not found!"))
            return

        app_info = getattr(self.app, "selected_app", {})
        app_name = app_info.get("appName", "")
        app_ver = app_info.get("version", "1.0")
        pkg_name = app_info.get("pkgName", "")
        source_name = config.get("SOURCE", "Anddea")

        self._install_ctx = {
            "app_name": app_name,
            "pkg_name": pkg_name,
            "app_ver": app_ver,
            "source_name": source_name,
        }

        modal = ProgressModal("Installing APK", "Finalizing, signing, and installing APK...")
        self.app.push_screen(modal)
        self.run_install_worker(
            modal, app_name, pkg_name, app_ver, source_name,
            app_info.get("engine") == ENGINE_RESEAM,
        )

    @work(thread=True)
    def run_install_worker(
        self,
        modal: ProgressModal,
        app_name: str,
        pkg_name: str,
        app_ver: str,
        source_name: str,
        reseam: bool,
    ) -> None:
        try:
            # Live re-probe (refresh=True): a stale boot-time negative must not
            # decide the install. Runs here, off the UI thread: su + rish can
            # take ~13s.
            has_root, has_rish, _ = env.check_privileges(refresh=True)

            res = app_installer.install_or_export(
                self.output_apk,
                app_name,
                pkg_name,
                app_ver,
                source_name,
                has_root,
                has_rish,
                progress_callback=lambda m: modal.update_message(m),
                stock_apk=getattr(self, "input_apk", None),
                reseam=reseam,
            )
            if getattr(res, "pkg_name", None):
                self._install_ctx["pkg_name"] = res.pkg_name
            self.app.call_from_thread(modal.safe_dismiss)
            if res.ok:
                self.app.call_from_thread(
                    self.app.push_screen,
                    MessageDialog("Installation Result", res.message)
                )
            elif res.conflict == CONFLICT_VERSION_DOWNGRADE:
                self.app.call_from_thread(self._prompt_downgrade, res)
            elif res.conflict == CONFLICT_SIGNATURE_MISMATCH:
                self.app.call_from_thread(self._prompt_signature_mismatch, res)
            else:
                self.app.call_from_thread(
                    self.app.push_screen,
                    MessageDialog("Installation Error", res.message)
                )
        except Exception as e:
            self.app.call_from_thread(modal.safe_dismiss)
            self.app.call_from_thread(
                self.app.push_screen,
                MessageDialog("Error", f"Installation error: {e}")
            )

    def _prompt_downgrade(self, res: InstallResult) -> None:
        """Offer to uninstall the currently installed app and reinstall the
        patched APK after rish reported INSTALL_FAILED_VERSION_DOWNGRADE."""
        app_name = self._install_ctx.get("app_name", "the app")
        exported_name = res.exported_name or rish_export_name(
            app_name,
            self._install_ctx.get("app_ver", "1.0"),
            self._install_ctx.get("source_name", ""),
        )
        self._install_ctx["exported_name"] = exported_name

        message = (
            f"{res.message}\n\n"
            f"Uninstall the currently installed {app_name} and install the patched version?\n\n"
            "WARNING: uninstalling deletes that app's data (logins, settings)."
        )
        if not config.is_on("ALLOW_APP_VERSION_DOWNGRADE"):
            message += (
                "\n\nTip: enable Settings > Allow Version Downgrades to try a "
                "data-preserving downgrade first."
            )

        self.app.push_screen(
            ConfirmDialog(
                "Version Downgrade Detected",
                message,
                yes_label="Yes, Uninstall & Install",
                no_label="No, Cancel",
                yes_class="btn-success",
                no_class="btn-danger",
            ),
            self._on_conflict_confirm,
        )

    def _prompt_signature_mismatch(self, res: InstallResult) -> None:
        """Offer to uninstall the currently installed app and reinstall the
        patched APK after rish reported INSTALL_FAILED_UPDATE_INCOMPATIBLE.
        Common case: the device has the stock (e.g. Play Store) build
        installed, signed with its real developer certificate, and the
        patched build is signed with a different one (EnhanciPy's own
        auto-managed keystore, or a configured custom keystore) -- pm
        correctly refuses to treat that as an in-place update regardless
        of version/downgrade settings, since the two signatures can never
        match."""
        app_name = self._install_ctx.get("app_name", "the app")
        exported_name = res.exported_name or rish_export_name(
            app_name,
            self._install_ctx.get("app_ver", "1.0"),
            self._install_ctx.get("source_name", ""),
        )
        self._install_ctx["exported_name"] = exported_name

        message = (
            f"{res.message}\n\n"
            f"The installed {app_name} is signed with a different certificate "
            "than this patched build (often the original, unpatched version). "
            f"Uninstall the currently installed {app_name} and install the "
            "patched version?\n\n"
            "WARNING: uninstalling deletes that app's data (logins, settings)."
        )

        self.app.push_screen(
            ConfirmDialog(
                "Signature Mismatch Detected",
                message,
                yes_label="Yes, Uninstall & Install",
                no_label="No, Cancel",
                yes_class="btn-success",
                no_class="btn-danger",
            ),
            self._on_conflict_confirm,
        )

    def _on_conflict_confirm(self, confirmed: Optional[bool]) -> None:
        if not confirmed:
            self.app.push_screen(
                MessageDialog(
                    "Installation Cancelled",
                    "The patched APK was left in Internal Storage; nothing was uninstalled.",
                )
            )
            return

        modal = ProgressModal("Resolving Conflict", "Uninstalling current version...")
        self.app.push_screen(modal)
        self.run_uninstall_install_worker(modal)

    @work(thread=True)
    def run_uninstall_install_worker(self, modal: ProgressModal) -> None:
        try:
            res = app_installer.uninstall_and_reinstall(
                self._install_ctx.get("app_name", ""),
                self._install_ctx.get("pkg_name", ""),
                self._install_ctx.get("exported_name", ""),
                progress_callback=lambda m: modal.update_message(m),
            )
            self.app.call_from_thread(modal.safe_dismiss)
            if res.ok:
                self.app.call_from_thread(
                    self.app.push_screen,
                    MessageDialog("Installation Result", res.message)
                )
            else:
                self.app.call_from_thread(
                    self.app.push_screen,
                    MessageDialog("Installation Error", res.message)
                )
        except Exception as e:
            self.app.call_from_thread(modal.safe_dismiss)
            self.app.call_from_thread(
                self.app.push_screen,
                MessageDialog("Error", f"Installation error: {e}")
            )

    def action_share_logs(self) -> None:
        """Send patch_log.txt to the Android share sheet (Telegram, WhatsApp...)."""
        log_file = env.storage_dir / "patch_log.txt"
        if not log_file.exists():
            self.app.push_screen(MessageDialog("Error", "No log file found!"))
            return
        self._share_log_worker(log_file)

    @work(thread=True)
    def _share_log_worker(self, log_file: Path) -> None:
        """Run the share command off the UI thread so the TUI never freezes."""
        cmds = []
        if shutil.which("termux-share"):
            cmds.append(["termux-share", "-a", "send", "-c", "text/plain", str(log_file)])
        if shutil.which("termux-open"):
            cmds.append(["termux-open", "--send", "--content-type", "text/plain", str(log_file)])
        for cmd in cmds:
            start = time.monotonic()
            detail = ""
            try:
                # stdin=DEVNULL: don't let the child touch the TUI's tty.
                res = subprocess.run(
                    cmd, capture_output=True, text=True, timeout=5,
                    stdin=subprocess.DEVNULL,
                )
                # termux-share/termux-open exit 0 even on failure: judge by output.
                out = f"{res.stdout}{res.stderr}".lower()
                ok = res.returncode == 0 and "error" not in out and "nothing to share" not in out
                detail = f"rc={res.returncode} out={res.stdout[:200]!r} err={res.stderr[:200]!r}"
            except (OSError, subprocess.SubprocessError) as e:
                ok = False
                detail = f"{type(e).__name__}: {e}"
            logger.info("share log: %s ok=%s in %.2fs %s", cmd[0], ok, time.monotonic() - start, detail)
            if ok:
                self.app.call_from_thread(
                    self.app.push_screen,
                    MessageDialog("Share Logs", "Choose an app to share the patch log with."),
                )
                return
        hint = "" if cmds else "\nInstall the Termux:API app and run: pkg install termux-api"
        self.app.call_from_thread(
            self.app.push_screen,
            MessageDialog("Log Path", f"Couldn't open the share menu. Logs saved at:\n{log_file}{hint}"),
        )

    def action_main_menu(self) -> None:
        # Pop back to the main menu screen itself, rather than assuming a
        # fixed stack depth — a stray dialog left on the stack (or the
        # default screen sitting below main_menu) would otherwise pop too
        # many or too few screens.
        while len(self.app.screen_stack) > 1 and not isinstance(
            self.app.screen, MainMenuScreen
        ):
            self.app.pop_screen()
