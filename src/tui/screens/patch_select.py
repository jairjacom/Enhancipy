"""
Enhancify Patch Selection Screen
Interactive checklist for enabling/disabling patches with real-time search,
category filtering (Recommended / All / None), a patch description inspector,
and long-press on a row to open the full description in a small centred dialog.
"""

from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.containers import Container, Horizontal, Vertical
from textual.message import Message
from textual.widgets import Button, Checkbox, Input, Label, ListItem, ListView, Static
from src.tui.widgets.pan_scroll import PanScroll

from src.assets import assets_mgr
from src.config import config
from src.theme import palette
from src.patch_family import LEGACY, NEWX, split_families
from src.reseam import ENGINE_RESEAM
from src.patches import patches_mgr
from src.tui.screens.base import BaseScreen
from src.tui.widgets.dialogs import MessageDialog, PatchDescriptionDialog
from src.tui.widgets.button_bar import ButtonBar


class PatchLongPressed(Message):
    """Posted by PatchItem when a patch row is held (long-pressed)."""

    def __init__(self, patch_name: str, recommended: bool = False, item: Optional["PatchItem"] = None):
        self.patch_name = patch_name
        self.recommended = recommended
        self.item = item
        super().__init__()


class PatchItem(ListItem):
    """ListItem with long-press detection (hold ~0.55s) for the description dialog."""

    LONG_PRESS_SECONDS = 0.55
    MOVE_TOLERANCE = 2  # cells; more than this = scrolling, not a press

    def __init__(
        self,
        content: Any,
        *,
        patch_name: str,
        recommended: bool = False,
        **kwargs,
    ):
        super().__init__(content, **kwargs)
        self.patch_name = patch_name
        self.recommended = recommended
        self._press_timer = None
        self._down_pos: Optional[tuple] = None
        self._long_press_fired = False

    # ------------------------------------------------------------- long press

    def on_mouse_down(self, event: events.MouseDown) -> None:
        self._down_pos = (event.x, event.y)
        self._long_press_fired = False
        self._cancel_press_timer()
        try:
            self._press_timer = self.set_timer(self.LONG_PRESS_SECONDS, self._fire_long_press)
        except Exception:
            self._press_timer = None

    def on_mouse_up(self, event: events.MouseUp) -> None:
        self._down_pos = None
        self._cancel_press_timer()

    def on_mouse_move(self, event: events.MouseMove) -> None:
        if self._down_pos is None:
            return
        dx = abs(event.x - self._down_pos[0])
        dy = abs(event.y - self._down_pos[1])
        if dx > self.MOVE_TOLERANCE or dy > self.MOVE_TOLERANCE:
            # User is scrolling — not a long press.
            self._cancel_press_timer()
            self._down_pos = None

    def on_leave(self, event: events.Leave) -> None:
        self._cancel_press_timer()
        self._down_pos = None

    def _cancel_press_timer(self) -> None:
        if self._press_timer is not None:
            try:
                self._press_timer.cancel()
            except Exception:
                pass
            self._press_timer = None

    def _fire_long_press(self) -> None:
        self._press_timer = None
        self._long_press_fired = True
        self.post_message(PatchLongPressed(self.patch_name, self.recommended, self))

    # NOTE: no _on_click override here. Textual 8.x dispatches handlers at
    # every MRO level, so overriding _on_click would run BOTH this method
    # and the base ListItem._on_click (double toggle). The base handler
    # posts exactly one click per press; the screen suppresses that click
    # when it follows a long press (see PatchSelectScreen.on_list_view_selected).


class PatchSelectScreen(BaseScreen):
    """Patch selection checklist screen."""

    BINDINGS = [
        ("r", "select_recommended", "Recommended"),
        ("a", "select_all", "Select All"),
        ("d", "deselect_all", "Deselect All"),
        ("f", "toggle_family", "Family"),
        ("n", "next", "Next: Options"),
        ("b", "back", "Back"),
        ("escape", "back", "Back"),
    ]

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.all_patches: List[Dict[str, Any]] = []
        self.filtered_patches: List[Dict[str, Any]] = []
        self.enabled_patches: Set[str] = set()
        self.patch_descriptions: Dict[str, str] = {}
        self.patch_options: List[Dict[str, Any]] = []
        self._every_patch: List[Dict[str, Any]] = []
        self.families: Dict[str, List[str]] = {}
        self.family: Optional[str] = None
        self._family_enabled: Dict[str, Set[str]] = {}

    def compose_content(self) -> ComposeResult:
        app_info = getattr(self.app, "selected_app", {})
        app_name = app_info.get("appName", "App")
        source_name = config.get("SOURCE", "Anddea")

        with Vertical(classes="card list-card"):
            yield Label(f"🛠️ Select Patches for [bold $enh-accent]{app_name}[/]", classes="card-title")
            yield Label(f"📦 Source: {source_name}", id="patch-source-label", classes="card-desc")
            yield Label("Enabled: 0 / 0", id="patch-count-label", classes="card-desc")

            yield Input(placeholder="🔍 Search patches by name or keyword...", id="search-patches")
            yield Label("💡 Tip: hold (long-press) a patch row to open its full description.", id="long-press-hint", classes="card-desc")

            with ButtonBar():
                yield Button("⚡ Recommended [R]", id="btn-rec", classes="btn-primary")
                yield Button("✅ Select All [A]", id="btn-all")
                yield Button("❌ Deselect All [D]", id="btn-none")
                yield Button("🔀 Family [F]", id="btn-family")
            with ButtonBar():
                yield Button("🚀 Next: Options [N]", id="btn-next", classes="btn-primary")
                yield Button("🔙 Back [B]", id="btn-back", classes="btn-secondary")

            yield ListView(id="patches-list")

        with PanScroll(classes="card detail-card"):
            yield Label("ℹ️ Patch Description", classes="card-title")
            yield Label("Select a patch above to view its details.", id="patch-desc-label", classes="card-desc")

    def on_mount(self) -> None:
        if getattr(self.app, "selected_app", {}).get("engine") == ENGINE_RESEAM:
            # Reseam patches are chosen by id in a later step; for now the bundle's
            # defaults are applied, so go straight to patching.
            self.app.call_after_refresh(self.app.switch_screen, "patch_progress_screen")
            return
        self.load_patches()

    def load_patches(self) -> None:
        """Load available patches and populate checklist."""
        app_info = getattr(self.app, "selected_app", {})
        pkg_name = app_info.get("pkgName", "")
        source_name = config.get("SOURCE", "Anddea")

        src_dir = assets_mgr.assets_dir / source_name
        # Find json
        json_files = list(src_dir.glob("Patches-*.json"))
        if not json_files:
            self.app.push_screen(
                MessageDialog("Error", f"No patches metadata found for {source_name}!")
            )
            return

        # Multiple versions can accumulate on disk across updates; the
        # most recently downloaded one is the current release.
        patches_meta = max(json_files, key=lambda p: p.stat().st_mtime)
        version_label = patches_meta.stem.removeprefix("Patches-")
        try:
            self.query_one("#patch-source-label", Label).update(
                f"📦 Source: {source_name}  ·  Patches: {version_label}"
            )
        except Exception:
            pass
        import json
        try:
            meta_list = json.loads(patches_meta.read_text(encoding="utf-8"))
        except Exception:
            meta_list = []

        # Collect ALL entries that apply to this app: the app-specific entry
        # plus universal (pkgName: null) entries. Taking only the first match
        # used to silently drop patches defined in the other entry.
        app_entries: List[Dict[str, Any]] = []
        for item in meta_list:
            if item.get("pkgName") == pkg_name or item.get("pkgName") is None:
                app_entries.append(item)

        if not app_entries:
            self.app.push_screen(
                MessageDialog("Error", f"No patch entries found for package: {pkg_name}")
            )
            return

        # Merge recommended / optional / descriptions / options across entries
        rec: List[str] = []
        opt: List[str] = []
        descriptions: Dict[str, str] = {}
        options: List[Dict[str, Any]] = []
        seen_opts = set()
        patch_versions: Dict[str, List[str]] = {}
        for item in app_entries:
            patches = item.get("patches", {}) or {}
            for name in patches.get("recommended", []) or []:
                if name not in rec:
                    rec.append(name)
            for name in patches.get("optional", []) or []:
                if name not in rec and name not in opt:
                    opt.append(name)
            for k, v in (item.get("descriptions") or {}).items():
                descriptions.setdefault(k, v)
            patch_versions.update(item.get("patchVersions") or {})
            for o in item.get("options", []) or []:
                okey = (o.get("patchName"), o.get("key"))
                if okey not in seen_opts:
                    seen_opts.add(okey)
                    options.append(o)

        self.patch_descriptions = descriptions
        self.patch_options = options

        # Load saved enabled patches or default to recommended
        saved_enabled = patches_mgr.get_enabled_patches_for_pkg(source_name, pkg_name, meta_list)
        start = saved_enabled if saved_enabled else set(rec)

        all_p = []
        for p in rec:
            all_p.append({"name": p, "recommended": True})
        for p in opt:
            if p not in rec:
                all_p.append({"name": p, "recommended": False})
        self._every_patch = sorted(all_p, key=lambda x: (not x["recommended"], x["name"]))

        # A bundle mixing legacy Twitter and NewX patches: show one family at a
        # time so patches for the other app line are never applied by accident.
        self.families = split_families([p["name"] for p in self._every_patch], patch_versions)
        self.family = None
        self._family_enabled = {}
        if self.families:
            legacy_only = set(self.families[LEGACY]) - set(self.families[NEWX])
            newx_only = set(self.families[NEWX]) - set(self.families[LEGACY])
            self.family = NEWX if len(saved_enabled & newx_only) > len(saved_enabled & legacy_only) else LEGACY
        self._apply_family()

        members = {p["name"] for p in self.all_patches}
        self.enabled_patches = (start & members) or {p["name"] for p in self.all_patches if p["recommended"]}
        self.filter_and_display()

    def _apply_family(self) -> None:
        """Restrict the visible patch list to the active family (if any)."""
        if self.family:
            members = set(self.families[self.family])
            self.all_patches = [p for p in self._every_patch if p["name"] in members]
        else:
            self.all_patches = list(self._every_patch)
        try:
            btn = self.query_one("#btn-family", Button)
            btn.display = bool(self.families)
            if self.family:
                btn.label = f"🔀 Target: {self.family} [F]"
        except Exception:
            pass

    def action_toggle_family(self) -> None:
        if not self.family:
            return
        self._family_enabled[self.family] = set(self.enabled_patches)
        self.family = NEWX if self.family == LEGACY else LEGACY
        self._apply_family()
        self.enabled_patches = self._family_enabled.get(self.family) or {
            p["name"] for p in self.all_patches if p["recommended"]
        }
        self.filter_and_display(self.query_one("#search-patches", Input).value)

    def _persist_selection(self) -> None:
        """Remember the current patch selection so the next run starts from it."""
        pkg_name = getattr(self.app, "selected_app", {}).get("pkgName", "")
        if pkg_name and self.enabled_patches:
            patches_mgr.save_patch_selection(
                config.get("SOURCE", "Anddea"), pkg_name, set(self.enabled_patches)
            )

    def filter_and_display(self, query: str = "") -> None:
        """Filter patch list by search string and populate ListView."""
        p_list = self.query_one("#patches-list", ListView)
        p_list.clear()

        q = query.strip().lower()
        self.filtered_patches = [
            p for p in self.all_patches
            if not q or q in p["name"].lower() or q in self.patch_descriptions.get(p["name"], "").lower()
        ]

        # Update counter
        tot_enabled = len(self.enabled_patches)
        tot_all = len(self.all_patches)
        try:
            prefix = f"[bold $enh-accent]{self.family}[/] · " if self.family else ""
            self.query_one("#patch-count-label", Label).update(
                f"{prefix}Enabled: [bold $enh-accent]{tot_enabled}[/] / {tot_all} patches"
            )
        except Exception:
            pass

        pal = palette()
        for idx, p in enumerate(self.filtered_patches):
            name = p["name"]
            is_enabled = name in self.enabled_patches
            is_rec = p["recommended"]

            txt = Text()
            if is_enabled:
                txt.append("☑ ", style=f"bold {pal['accent']}")
            else:
                txt.append("☐ ", style=pal["muted"])

            txt.append(f"{name:<35}", style=f"bold {pal['text']}" if is_enabled else pal["muted"])
            if is_rec:
                txt.append(" [RECOMMENDED]", style=f"bold {pal['accent']}")

            item = PatchItem(Label(txt), patch_name=name, recommended=is_rec)
            item.patch_idx = idx
            p_list.append(item)

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "search-patches":
            self.filter_and_display(event.value)

    def on_patch_long_pressed(self, event: PatchLongPressed) -> None:
        """Long-press on a patch row → small centred description dialog."""
        desc = self.patch_descriptions.get(event.patch_name, "No description available.")
        self.app.push_screen(
            PatchDescriptionDialog(
                event.patch_name,
                desc,
                recommended=event.recommended,
            )
        )

    def on_list_view_highlighted(self, event: ListView.Highlighted) -> None:
        """Update description panel when an item is focused."""
        if not event.item:
            return
        pname = getattr(event.item, "patch_name", None)
        if not pname and event.item.id and event.item.id.startswith("patch-"):
            idx = int(event.item.id[6:])
            if 0 <= idx < len(self.filtered_patches):
                pname = self.filtered_patches[idx]["name"]
        
        if pname:
            desc = self.patch_descriptions.get(pname, "No description available.")
            try:
                self.query_one("#patch-desc-label", Label).update(f"[bold $enh-accent]{pname}[/]:\n{desc}")
            except Exception:
                pass

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        """Toggle patch on click or Enter."""
        # A long press already opened the description dialog; swallow the
        # click that follows it so the patch is not toggled as a side effect.
        if getattr(event.item, "_long_press_fired", False):
            event.item._long_press_fired = False
            return

        pname = getattr(event.item, "patch_name", None)
        if not pname and event.item.id and event.item.id.startswith("patch-"):
            idx = int(event.item.id[6:])
            pname = self.filtered_patches[idx]["name"]

        if pname:
            if pname in self.enabled_patches:
                self.enabled_patches.remove(pname)
            else:
                self.enabled_patches.add(pname)
            self._persist_selection()
            self.filter_and_display(self.query_one("#search-patches", Input).value)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        btn_id = event.button.id
        if btn_id == "btn-rec":
            self.action_select_recommended()
        elif btn_id == "btn-all":
            self.action_select_all()
        elif btn_id == "btn-none":
            self.action_deselect_all()
        elif btn_id == "btn-family":
            self.action_toggle_family()
        elif btn_id == "btn-next":
            self.action_next()
        elif btn_id == "btn-back":
            self.action_back()

    def action_select_recommended(self) -> None:
        self.enabled_patches = {p["name"] for p in self.all_patches if p["recommended"]}
        self._persist_selection()
        self.filter_and_display(self.query_one("#search-patches", Input).value)

    def action_select_all(self) -> None:
        self.enabled_patches = {p["name"] for p in self.all_patches}
        self._persist_selection()
        self.filter_and_display(self.query_one("#search-patches", Input).value)

    def action_deselect_all(self) -> None:
        self.enabled_patches.clear()
        self.filter_and_display(self.query_one("#search-patches", Input).value)

    def action_next(self) -> None:
        if not self.enabled_patches:
            self.app.push_screen(
                MessageDialog("Warning", "No patches enabled! Please select at least one patch.")
            )
            return

        # Save enabled patches to app state
        self.app.selected_app["enabled_patches"] = self.enabled_patches
        self.app.selected_app["available_options"] = self.patch_options
        self.app.push_screen("options_edit_screen")

    def action_back(self) -> None:
        self.app.pop_screen()
