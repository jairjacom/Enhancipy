"""Run only the tests a change can affect.

    python tools/run_tests.py full                 # whole suite (release gate)
    python tools/run_tests.py changed [BASE]       # edits vs BASE (default origin/main), committed or not
    python tools/run_tests.py files PATH [PATH...] # explicit changed paths (used by the pre-push hook)
    python tools/run_tests.py --plan files PATH... # print the selection, run nothing

A full-suite pass records the git tree of the tested files in
<git dir>/tests-green. The same code is then never tested in full again, and the
pre-push hook skips it. A pass on a selected subset is never recorded.

Selection is by import graph: a test file runs if it imports a changed src
module or anything that (transitively) imports one. A change to a path the
graph cannot place (config files, tests/conftest.py, tools/, unknown top-level
files) selects the full suite. Release files (.info, CHANGELOG.md,
docs/features.json, README.md) select the tests that name them: a release
changes no code.

When pytest-xdist is installed, runs of more than one test file are spread
across all cores (-n auto); without it they run serially.
"""

from __future__ import annotations

import ast
import functools
import importlib.util
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FULL = "full"
# Files a release writes; tests read them by name.
RELEASE_FILES = {".info", "CHANGELOG.md", "docs/features.json", "README.md"}
# Paths that no test reads.
IGNORED_PREFIXES = ("docs/",)
IGNORED_SUFFIXES = (".md", ".gitignore")
# The app shell and main menu import almost every screen, so a change anywhere
# would otherwise select nearly every TUI test. A change does not propagate
# *through* them; a change *to* them still selects every test that imports them.
# The release gate (full suite) covers the shell wiring.
HUBS = {"src.tui.app", "src.tui.screens.main_menu"}


def _module_name(path: Path) -> str:
    rel = path.relative_to(ROOT).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _imports(path: Path, known: set[str]) -> set[str]:
    """Names of known src modules that `path` imports (absolute or relative)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    pkg = _module_name(path).split(".")
    if path.name != "__init__.py":
        pkg = pkg[:-1]
    found: set[str] = set()

    def add(name: str) -> None:
        # `import src.tui.app` also loads src and src.tui.
        parts = name.split(".")
        for i in range(1, len(parts) + 1):
            cand = ".".join(parts[:i])
            if cand in known:
                found.add(cand)

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                add(a.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = pkg[: len(pkg) - (node.level - 1)]
                mod = ".".join(base + ([node.module] if node.module else []))
            else:
                mod = node.module or ""
            add(mod)
            for a in node.names:
                add(f"{mod}.{a.name}")
    return found


@functools.cache
def build_graph():
    src_files = {_module_name(p): p for p in (ROOT / "src").rglob("*.py")}
    known = set(src_files)
    deps = {m: _imports(p, known) - {m} for m, p in src_files.items()}
    tests = {p: _imports(p, known) for p in sorted((ROOT / "tests").glob("test_*.py"))}
    return known, deps, tests


def reverse_closure(changed: set[str], deps: dict[str, set[str]]) -> set[str]:
    out = set(changed)
    grew = True
    while grew:
        grew = False
        for mod, d in deps.items():
            if mod not in out and mod not in HUBS and d & out:
                out.add(mod)
                grew = True
    return out


def script_tests(name: str) -> list[Path]:
    return [
        p
        for p in sorted((ROOT / "tests").glob("test_*.py"))
        if name in p.read_text(encoding="utf-8")
    ]


def select(paths: list[str]):
    """Return FULL or a sorted list of test files (relative strings)."""
    known, deps, tests = build_graph()
    changed_mods: set[str] = set()
    chosen: set[Path] = set()
    for raw in paths:
        p = raw.strip()
        if not p:
            continue
        if p in RELEASE_FILES:
            chosen.update(script_tests(Path(p).name))
        elif p.startswith("src/") and p.endswith(".py"):
            mod = _module_name(ROOT / p)
            if mod not in known:
                return FULL  # deleted or renamed module: be safe
            changed_mods.add(mod)
        elif p.startswith("tests/test_") and p.endswith(".py"):
            if (ROOT / p).exists():
                chosen.add(ROOT / p)
        elif p.startswith("system/") and p.endswith(".sh"):
            hits = script_tests(Path(p).name)
            if not hits:
                return FULL
            chosen.update(hits)
        elif p.startswith(IGNORED_PREFIXES) or p.endswith(IGNORED_SUFFIXES):
            continue
        else:
            return FULL  # conftest, tools/, config, unknown: unplaceable
    if changed_mods:
        hit = reverse_closure(changed_mods, deps)
        chosen.update(t for t, imp in tests.items() if imp & hit)
    # Tests with no src import that read no system script (docs/version sync)
    # are cheap: always include. Script tests run only when their script changes.
    scripts = [s.name for s in (ROOT / "system").glob("*.sh")]
    chosen.update(
        t for t, imp in tests.items()
        if not imp and not any(s in t.read_text(encoding="utf-8") for s in scripts)
    )
    return sorted(str(t.relative_to(ROOT)) for t in chosen)


def _git(*args: str, **env: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, text=True, check=True,
        env={**os.environ, **env} if env else None,
    ).stdout.strip()


def worktree_tree() -> str:
    """The tree a commit of everything on disk (ignored files aside) would have.
    Built in a scratch index so the real one is left alone."""
    with tempfile.TemporaryDirectory() as tmp:
        index = str(Path(tmp) / "index")
        _git("read-tree", "HEAD", GIT_INDEX_FILE=index)
        _git("add", "-A", GIT_INDEX_FILE=index)
        return _git("write-tree", GIT_INDEX_FILE=index)


def _green_file() -> Path:
    # The common git dir, so linked worktrees share what has passed.
    return ROOT / _git("rev-parse", "--git-common-dir") / "tests-green"


def _git_changed(base: str) -> list[str]:
    return _git("diff", "--name-only", _git("merge-base", base, "HEAD"), worktree_tree()).split()


def main(argv: list[str]) -> int:
    argv = list(argv)
    plan_only = "--plan" in argv
    argv = [a for a in argv if a != "--plan"]
    mode = argv[0] if argv else "changed"
    if mode == "full":
        sel = FULL
    elif mode == "files":
        sel = select(argv[1:])
    elif mode == "changed":
        sel = select(_git_changed(argv[1] if len(argv) > 1 else "origin/main"))
    else:
        print(__doc__)
        return 2
    if sel == FULL:
        cmd = [sys.executable, "-m", "pytest", "tests", "-q", "-x"]
        print("run_tests: full suite")
    else:
        cmd = [sys.executable, "-m", "pytest", *sel, "-q", "-x"]
        print(f"run_tests: {len(sel)} test files")
    if (sel == FULL or len(sel) > 1) and importlib.util.find_spec("xdist"):
        cmd += ["-n", "auto"]
    if plan_only:
        print("\n".join(sel) if sel != FULL else "(all)")
        return 0
    if sel != FULL:
        return subprocess.call(cmd, cwd=ROOT)
    tree, green = worktree_tree(), _green_file()
    if green.exists() and tree in green.read_text(encoding="utf-8").splitlines():
        print("run_tests: the full suite already passed on exactly this code, not running it again")
        return 0
    rc = subprocess.call(cmd, cwd=ROOT)
    if rc == 0 and worktree_tree() == tree:  # not if files changed mid-run
        with green.open("a", encoding="utf-8") as fh:
            fh.write(tree + "\n")
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
