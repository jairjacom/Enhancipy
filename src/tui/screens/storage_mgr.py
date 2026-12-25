"""
Enhancify Storage & Cleanup Manager Screen
Handles deletion of cached assets, temporary build files, patched output APKs,
and stock app backups to free up device storage.
"""

from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import Button, Label

from src.assets import assets_mgr
from src.environment import env
from src.features import storage_ops
from src.tui.screens.base import BaseScreen
from src.tui.widgets.button_bar import ButtonBar
from src.tui.widgets.dialogs import ConfirmDialog, MessageDialog
from src.utils import format_size


class StorageManagerScreen(BaseScreen):
    """Storage and cleanup manager screen."""

    BINDINGS = [
        ("b", "back", "Back"),
        ("escape", "back", "Back"),
    ]

    def compose_content(self) -> ComposeResult:
        with Vertical(classes="card"):
            yield Label("🗑️ Storage & File Cleaner", classes="card-title")
            yield Label("Manage internal storage and workspace cache:", classes="card-desc")

            with ButtonBar():
                yield Button("🗑️ Delete Internal Storage Patched APKs", id="btn-del-patched", classes="btn-danger")
                yield Button("🗑️ Delete Terminal Stock / Build APKs", id="btn-del-terminal", classes="btn-danger")
                yield Button("🗑️ Delete CLI & Patch Assets", id="btn-del-assets", classes="btn-danger")
                yield Button("📦 Backup Stock Apps to Internal Storage", id="btn-backup-stock", classes="btn-primary")
                yield Button("🔙 Back to Main Menu [B]", id="btn-back", classes="btn-secondary")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        btn_id = event.button.id
        if btn_id == "btn-del-patched":
            self.confirm_delete_patched()
        elif btn_id == "btn-del-terminal":
            self.confirm_delete_terminal()
        elif btn_id == "btn-del-assets":
            self.confirm_delete_assets()
        elif btn_id == "btn-backup-stock":
            self.backup_stock()
        elif btn_id == "btn-back":
            self.action_back()

    def confirm_delete_patched(self) -> None:
        def handle_confirm(yes: bool) -> None:
            if yes:
                count = storage_ops.delete_patched_apks()
                self.app.push_screen(MessageDialog("Cleaned", f"Deleted {count} patched APKs from storage."))

        self.app.push_screen(
            ConfirmDialog("Confirm Deletion", "Are you sure you want to delete all Patched APKs from Internal Storage?", yes_label="Delete", no_label="Cancel"),
            handle_confirm,
        )

    def confirm_delete_terminal(self) -> None:
        def handle_confirm(yes: bool) -> None:
            if yes:
                count = storage_ops.delete_workspace_apps()
                self.app.push_screen(MessageDialog("Cleaned", f"Deleted {count} apps from workspace apps/ directory."))

        message = "Delete all stock/downloaded APKs in the workspace?"
        if env.check_privileges()[0]:
            message += "\n\nMounted apps keep working, but you'll need to download and patch again to remount them."
        self.app.push_screen(
            ConfirmDialog("Confirm Deletion", message, yes_label="Delete", no_label="Cancel"),
            handle_confirm,
        )

    def confirm_delete_assets(self) -> None:
        size = assets_mgr.cleanup_size()
        if not size:
            self.app.push_screen(MessageDialog("Nothing to Delete", "No downloaded CLI jars or patches to remove."))
            return
        freed = format_size(size)

        def handle_confirm(yes: bool) -> None:
            if yes:
                assets_mgr.delete_assets()
                self.app.push_screen(MessageDialog("Cleaned", f"Freed {freed}."))

        self.app.push_screen(
            ConfirmDialog(
                "Confirm Deletion",
                f"Delete downloaded CLI jars, patches and the CLI cache? This frees {freed}.\n\n"
                "Imported patch files, and the CLI they need, are kept.",
                yes_label="Delete",
                no_label="Cancel",
            ),
            handle_confirm,
        )

    def backup_stock(self) -> None:
        count, msg = storage_ops.backup_stock_apps()
        self.app.push_screen(MessageDialog("Backup Result", msg))

    def action_back(self) -> None:
        self.app.pop_screen()
