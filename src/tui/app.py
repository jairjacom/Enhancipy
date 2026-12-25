"""
Enhancify Textual Application
Main TUI application class tying all screens, themes, and global events together.
"""

from pathlib import Path
from typing import Any, Dict, List, Optional

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.scrollbar import ScrollBar
from textual.screen import Screen

from src.assets import assets_mgr
from src.config import config
from src.environment import env
from src.sources import sources_mgr
from src.hangdump import default_paths, install_state_dump
from src.theme import THEME_MAP, css_variables, get_current_theme, palette
from src.utils import format_size
from src.tui.scrollbar import LineScrollBarRender
from src.tui.screens.app_select import AppSelectScreen
from src.tui.screens.boot_screen import BootScreen
from src.tui.screens.custom_sources import CustomSourcesScreen
from src.tui.screens.dependency_select import DependencySelectScreen
from src.tui.screens.gmscore import GmsCoreScreen
from src.tui.screens.keystore_mgr import KeystoreManagerScreen
from src.tui.screens.main_menu import MainMenuScreen
from src.tui.screens.options_edit import OptionsEditScreen
from src.tui.screens.patch_progress import PatchProgressScreen
from src.tui.screens.patch_select import PatchSelectScreen
from src.tui.screens.pothelper import PotHelperScreen
from src.tui.screens.settings import SettingsScreen
from src.tui.screens.source_select import SourceSelectScreen
from src.tui.screens.specs import SpecsScreen
from src.tui.screens.storage_mgr import StorageManagerScreen
from src.tui.screens.theme_select import ThemeSelectScreen
from src.tui.screens.token_mgr import TokenManagerScreen
from src.tui.screens.unmount import UnmountScreen
from src.tui.screens.version_select import VersionSelectScreen


TCSS_PATH = Path(__file__).resolve().parent / "styles.tcss"

# Render every scrollbar (all screens, both axes) as a thin themed line with dot ends.
ScrollBar.renderer = LineScrollBarRender


class EnhancifyApp(App):
    """Main Textual Application for Enhancify."""

    TITLE = "EnhanciPy"
    SUB_TITLE = "modded by jair-00"
    CSS_PATH = TCSS_PATH

    # Default AUTO_FOCUS ("*") lands on the first focusable widget in DOM
    # order, which is the scrollable container itself (it's focusable so it
    # can be scrolled with the keyboard) — not a button. That means arrow
    # keys silently scroll the container by a line at a time instead of
    # moving between options, until something is explicitly touched once.
    # Restricting the selector to actual controls fixes that on every screen.
    AUTO_FOCUS = "Button, ListView, Input"

    BINDINGS = [
        Binding("down", "focus_next_widget", show=False),
        Binding("right", "focus_next_widget", show=False),
        Binding("up", "focus_previous_widget", show=False),
        Binding("left", "focus_previous_widget", show=False),
        Binding("pageup", "scroll_container_up", show=False),
        Binding("pagedown", "scroll_container_down", show=False),
        Binding("home", "scroll_container_home", show=False),
        Binding("end", "scroll_container_end", show=False),
    ]

    SCREENS = {
        "boot_screen": BootScreen,
        "main_menu_screen": MainMenuScreen,
        "source_select_screen": SourceSelectScreen,
        "app_select_screen": AppSelectScreen,
        "version_select_screen": VersionSelectScreen,
        "patch_select_screen": PatchSelectScreen,
        "options_edit_screen": OptionsEditScreen,
        "patch_progress_screen": PatchProgressScreen,
        "settings_screen": SettingsScreen,
        "theme_select_screen": ThemeSelectScreen,
        "custom_sources_screen": CustomSourcesScreen,
        "keystore_mgr_screen": KeystoreManagerScreen,
        "token_mgr_screen": TokenManagerScreen,
        "storage_mgr_screen": StorageManagerScreen,
        "specs_screen": SpecsScreen,
        "dependency_select_screen": DependencySelectScreen,
        "gmscore_screen": GmsCoreScreen,
        "pothelper_screen": PotHelperScreen,
        "unmount_screen": UnmountScreen,
    }

    def get_screen(self, screen, screen_class=None):
        """Always create a FRESH screen instance for named screens.

        Textual caches the first instance created from ``App.SCREENS`` and
        reuses it on later ``push_screen("name")`` calls; a screen whose pump
        was closed by an earlier pop never mounts again (on_mount never fires),
        so e.g. the asset-fetch flow would silently never start a second time.
        """
        if isinstance(screen, str) and screen in self.SCREENS:
            screen_cls = self.SCREENS[screen]
            if isinstance(screen_cls, type) and issubclass(screen_cls, Screen):
                return screen_cls()
        return super().get_screen(screen, screen_class)

    def __init__(self, force_root: Optional[bool] = None, force_rish: Optional[bool] = None, **kwargs):
        self._theme_id: str = get_current_theme().id
        super().__init__(**kwargs)
        self.force_root = force_root
        self.force_rish = force_rish
        self.selected_app: Dict[str, Any] = {}
        names = {s.source for s in sources_mgr.get_all_sources()}
        if names and config.get("SOURCE", "Anddea") not in names:
            config.set("SOURCE", sources_mgr.fallback_source())
        self.multi_sources: List[str] = [config.get("SOURCE", "Anddea")]

    def get_css_variables(self) -> Dict[str, str]:
        """Inject the active theme's tokens as `$enh-*` CSS variables so the
        stylesheet re-resolves them on `refresh_css()` — see apply_theme().
        Also re-points Textual's built-in `$scrollbar*` design variables at
        the theme so every widget's scrollbar (not just ContentContainer)
        follows it."""
        pal = palette(THEME_MAP.get(self._theme_id))
        scrollbar_vars = {
            "scrollbar": pal["accent"],
            "scrollbar-hover": pal["accent_2"],
            "scrollbar-active": pal["accent_2"],
            "scrollbar-background": pal["bg"],
            "scrollbar-background-hover": pal["bg"],
            "scrollbar-background-active": pal["bg"],
            "scrollbar-corner-color": pal["bg"],
        }
        return {
            **super().get_css_variables(),
            **css_variables(THEME_MAP.get(self._theme_id)),
            **scrollbar_vars,
        }

    def on_mount(self) -> None:
        """Apply active theme and start with the 'Enhancify Rebranded' boot screen."""
        cur_theme = get_current_theme()
        self.apply_theme(cur_theme.id)
        # Before any screen can start a download, so nothing is removed from under it.
        days = config.get("AUTO_CLEANUP_DAYS")
        self._cleaned_bytes = assets_mgr.delete_unused(int(days)) if days.isdigit() else 0
        self.push_screen("boot_screen")
        install_state_dump(self, lambda: default_paths(env.storage_dir)[0])

    def on_boot_complete(self) -> None:
        """Called by BootScreen when the splash finishes / is skipped."""
        try:
            top = self.screen_stack[-1] if self.screen_stack else None
            if isinstance(top, BootScreen):
                self.pop_screen()
        except Exception:
            pass
        self.push_screen("main_menu_screen")
        if self._cleaned_bytes:
            self.notify(f"Cleaned up {format_size(self._cleaned_bytes)} of unused downloads.")
            self._cleaned_bytes = 0

    def open_patch_selection(self) -> None:
        """Next step after the app file is ready: choose patches.

        Reseam apps load their patch list from the launcher after the screen mounts, in a worker;
        the screen never navigates while mounting (skill enhancipy-tui-screen-flow).
        """
        self.push_screen("patch_select_screen")

    def action_focus_next_widget(self) -> None:
        """Move focus forward, mirroring Tab. Only fires when the focused
        widget doesn't already own the arrow key (e.g. ListView cursor)."""
        if self.screen is not None:
            widget = self.screen.focus_next()
            self._scroll_focused_to_top(widget)

    def action_focus_previous_widget(self) -> None:
        """Move focus backward, mirroring Shift+Tab. See action_focus_next_widget."""
        if self.screen is not None:
            widget = self.screen.focus_previous()
            self._scroll_focused_to_top(widget)

    def _scroll_focused_to_top(self, widget) -> None:
        """Scroll the newly focused widget to the top of its scrollable
        ancestor, instead of Textual's default "just barely visible" scroll.
        On a phone with the on-screen keyboard open, only a few rows of
        terminal remain — pinning focus to the top keeps it visible/orientable
        instead of leaving it ambiguously placed within a tiny viewport."""
        if widget is not None:
            widget.scroll_visible(top=True, animate=False)

    def apply_theme(self, theme_id: str) -> None:
        """Switch the active theme's `$enh-*` token values and re-resolve the
        stylesheet live. `refresh_css` alone updates CSS-declared colors but
        leaves already-rendered `$enh-*` markup (Static/Label content) with
        its old resolved color baked into the render cache, so every mounted
        widget also needs an explicit refresh."""
        self._theme_id = theme_id if theme_id in THEME_MAP else "cyber_green"
        self.refresh_css(animate=False)
        for screen in self.screen_stack:
            for widget in screen.walk_children():
                widget.refresh()
            screen.refresh()

    def _focused_scroller(self):
        """Nearest scrollable ancestor of the focused widget, falling back to
        the current screen's outer scroll container."""
        widget = self.focused
        if widget is not None:
            for ancestor in [widget, *widget.ancestors]:
                if getattr(ancestor, "is_scrollable", False):
                    return ancestor
        try:
            return self.screen.query_one(".container-box")
        except Exception:
            return None

    def action_scroll_container_up(self) -> None:
        scroller = self._focused_scroller()
        if scroller is not None:
            scroller.scroll_page_up(animate=False)

    def action_scroll_container_down(self) -> None:
        scroller = self._focused_scroller()
        if scroller is not None:
            scroller.scroll_page_down(animate=False)

    def action_scroll_container_home(self) -> None:
        scroller = self._focused_scroller()
        if scroller is not None:
            scroller.scroll_home(animate=False)

    def action_scroll_container_end(self) -> None:
        scroller = self._focused_scroller()
        if scroller is not None:
            scroller.scroll_end(animate=False)
