"""
Enhancify Patches & Options Management Module
Handles reading and writing saved patches and patch options in $STORAGE/<source>-patches.json.
Ensures 100% data compatibility with original bash scripts.
"""

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from src.config import config
from src.environment import env


@dataclass
class PatchOptionValue:
    title: str
    patch_name: str
    key: str
    value: Any


@dataclass
class SavedAppPatches:
    pkg_name: str
    patches: List[str] = field(default_factory=list)
    options: List[Dict[str, Any]] = field(default_factory=list)


class PatchesManager:
    """Manages patch selections and option configuration for apps."""

    def __init__(self, workspace_dir: Optional[Path] = None):
        self.workspace_dir = workspace_dir or Path(__file__).resolve().parent.parent
        self.storage_dir = (workspace_dir / "storage") if workspace_dir else env.storage_dir

    def _get_storage_key(self, source_name: str, multi_sources: Optional[List[str]] = None) -> str:
        if config.is_on("ENABLE_MULTIPATCHER") and multi_sources and len(multi_sources) > 1:
            return "&".join(multi_sources)
        return source_name

    def get_patches_file(self, source_name: str, multi_sources: Optional[List[str]] = None) -> Path:
        """Get the storage path for saved patches JSON."""
        key = self._get_storage_key(source_name, multi_sources)
        return self.storage_dir / f"{key}-patches.json"

    def load_saved_patches(self, source_name: str, multi_sources: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        """Load saved patches JSON from storage."""
        fpath = self.get_patches_file(source_name, multi_sources)
        if fpath.exists():
            try:
                data = json.loads(fpath.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    return data
            except Exception:
                pass
        return []

    def save_patches(self, source_name: str, patches_data: List[Dict[str, Any]], multi_sources: Optional[List[str]] = None) -> bool:
        """Save enabled patches and options to storage."""
        fpath = self.get_patches_file(source_name, multi_sources)
        fpath.parent.mkdir(parents=True, exist_ok=True)
        try:
            fpath.write_text(json.dumps(patches_data, indent=2), encoding="utf-8")
            return True
        except Exception:
            return False

    def get_enabled_patches_for_pkg(
        self,
        source_name: str,
        pkg_name: str,
        available_patches_meta: List[Dict[str, Any]],
        multi_sources: Optional[List[str]] = None,
    ) -> Set[str]:
        """Get the set of enabled patch names for a package."""
        saved = self.load_saved_patches(source_name, multi_sources)
        for entry in saved:
            if entry.get("pkgName") == pkg_name:
                return set(entry.get("patches", []))

        # Default to recommended patches from available metadata —
        # merge the app-specific entry with universal (null) entries so no
        # patch set is silently dropped.
        merged: Set[str] = set()
        for item in available_patches_meta:
            if item.get("pkgName") == pkg_name or item.get("pkgName") is None:
                rec = item.get("patches", {}).get("recommended", [])
                merged.update(rec)

        return merged

    def get_options_for_pkg(
        self,
        source_name: str,
        pkg_name: str,
        available_patches_meta: List[Dict[str, Any]],
        multi_sources: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Get all available options for enabled patches with saved values populated."""
        saved = self.load_saved_patches(source_name, multi_sources)
        saved_options_map: Dict[Tuple[str, str], Any] = {}
        saved_entry = None
        for entry in saved:
            if entry.get("pkgName") == pkg_name:
                saved_entry = entry
                for opt in entry.get("options", []):
                    k = opt.get("key")
                    pn = opt.get("patchName")
                    if k and pn:
                        saved_options_map[(pn, k)] = opt.get("value")

        # Collect options from available metadata
        options_list = []
        for item in available_patches_meta:
            if item.get("pkgName") == pkg_name or item.get("pkgName") is None:
                for opt in item.get("options", []):
                    pn = opt.get("patchName")
                    k = opt.get("key")
                    default_val = opt.get("default")
                    val = saved_options_map.get((pn, k), default_val)
                    options_list.append({
                        "patchName": pn,
                        "key": k,
                        "title": opt.get("title", k),
                        "description": opt.get("description", ""),
                        "required": opt.get("required", False),
                        "default": default_val,
                        "type": opt.get("type", "String"),
                        "values": opt.get("values", []),
                        "value": val,
                    })

        return options_list

    def save_pkg_selection(
        self,
        source_name: str,
        pkg_name: str,
        enabled_patches: Set[str],
        options_list: List[Dict[str, Any]],
        multi_sources: Optional[List[str]] = None,
        by_id: bool = False,
    ) -> bool:
        """Update saved selection for a package and persist to storage."""
        saved = self.load_saved_patches(source_name, multi_sources)
        
        # Build options to persist for enabled patches
        persisted_options = []
        current_keys = {(o.get("patchName"), o.get("key")) for o in options_list}
        for entry in saved:
            if entry.get("pkgName") == pkg_name:
                # Keep values of patches switched off right now, so turning
                # one back on later brings its settings back.
                persisted_options.extend(
                    o for o in entry.get("options", [])
                    if (o.get("patchName"), o.get("key")) not in current_keys
                )
        for opt in options_list:
            if opt.get("patchName") in enabled_patches:
                persisted_options.append({
                    "title": opt.get("title", opt.get("key")),
                    "patchName": opt.get("patchName"),
                    "key": opt.get("key"),
                    "value": opt.get("value"),
                })

        found = False
        for entry in saved:
            if entry.get("pkgName") == pkg_name:
                entry["patches"] = sorted(list(enabled_patches))
                entry["options"] = persisted_options
                self._mark_key(entry, by_id)
                found = True
                break

        if not found:
            entry = {
                "pkgName": pkg_name,
                "patches": sorted(list(enabled_patches)),
                "options": persisted_options,
            }
            self._mark_key(entry, by_id)
            saved.append(entry)

        return self.save_patches(source_name, saved, multi_sources)

    def save_patch_selection(
        self,
        source_name: str,
        pkg_name: str,
        enabled_patches: Set[str],
        multi_sources: Optional[List[str]] = None,
        by_id: bool = False,
    ) -> bool:
        """Persist only the enabled patch names, leaving saved options alone."""
        saved = self.load_saved_patches(source_name, multi_sources)
        for entry in saved:
            if entry.get("pkgName") == pkg_name:
                entry["patches"] = sorted(enabled_patches)
                self._mark_key(entry, by_id)
                break
        else:
            entry = {"pkgName": pkg_name, "patches": sorted(enabled_patches), "options": []}
            self._mark_key(entry, by_id)
            saved.append(entry)
        return self.save_patches(source_name, saved, multi_sources)

    @staticmethod
    def _mark_key(entry: Dict[str, Any], by_id: bool) -> None:
        """Record what the entry's patch list is keyed by: ids (Reseam sources) or names (every other engine)."""
        if by_id:
            entry["keyedBy"] = "id"
        else:
            entry.pop("keyedBy", None)

    def reset_name_selection(self, source_name: str, multi_sources: Optional[List[str]] = None) -> bool:
        """Drop saved selections that are keyed by patch name; a Reseam source selects by id.

        True when something was dropped, so the caller can tell the user once: afterwards
        nothing name-keyed is left to drop.
        """
        saved = self.load_saved_patches(source_name, multi_sources)
        kept = [e for e in saved if e.get("keyedBy") == "id"]
        if len(kept) == len(saved):
            return False
        self.save_patches(source_name, kept, multi_sources)
        return True

    @staticmethod
    def _is_missing_path(value: Any) -> bool:
        """True for an absolute-path string (a file the user picked) that is gone."""
        return isinstance(value, str) and value.startswith("/") and not os.path.exists(value)

    def apply_saved_option_values(
        self,
        source_name: str,
        pkg_name: str,
        options_list: List[Dict[str, Any]],
        multi_sources: Optional[List[str]] = None,
    ) -> List[str]:
        """Fill options_list with the user's saved values (in place).

        A saved value that points at a file which no longer exists is dropped
        and the option keeps its default. Returns the titles of those options.
        """
        saved_map: Dict[Tuple[str, str], Any] = {}
        for entry in self.load_saved_patches(source_name, multi_sources):
            if entry.get("pkgName") == pkg_name:
                for o in entry.get("options", []):
                    if o.get("patchName") and o.get("key"):
                        saved_map[(o["patchName"], o["key"])] = o.get("value")

        reset: List[str] = []
        for opt in options_list:
            k = (opt.get("patchName"), opt.get("key"))
            if k not in saved_map:
                continue
            val = saved_map[k]
            if self._is_missing_path(val):
                opt["value"] = opt.get("default")
                reset.append(str(opt.get("title") or opt.get("key")))
            else:
                opt["value"] = val
        return reset


# Global patches manager instance
patches_mgr = PatchesManager()
