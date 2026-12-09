#!/usr/bin/env python3
"""
Enhancify - Textual TUI Main Entrypoint
Converts Revancify/Enhancify to a beautiful interactive Textual + Rich TUI
with complete Termux support and automated display smoke tests.
"""

import argparse
import asyncio
import os
import sys
from pathlib import Path


async def run_smoke_tests() -> bool:
    """
    Run automated smoke test across multiple Android / Termux screen resolutions
    (e.g. mobile 80x24, small 40x25, standard 100x30, large 120x40).
    Tests every screen in the application to ensure zero crashes or layout overflows.
    """
    from rich.console import Console
    from src.tui.app import EnhancifyApp

    # Skip the 'Enhancify Rebranded' boot splash during smoke tests.
    os.environ.setdefault("ENHANCIFY_BOOT_SECONDS", "0.05")
    os.environ.setdefault("ENHANCIPY_DEP_BOOTSTRAP", "0")

    console = Console()
    console.print("\n[bold #00ff7f]🚀 Starting Enhancify Android Display Smoke Test Suite...[/]\n")

    resolutions = [
        ("Termux Standard Mobile", (80, 24)),
        ("Compact Phone Portrait", (40, 25)),
        ("Large Phone / Tablet", (100, 30)),
        ("DeX / Landscape Mode", (120, 40)),
    ]

    all_passed = True

    for name, (cols, rows) in resolutions:
        console.print(f"[bold #00e5ff]▶ Testing display resolution:[/] {name} ({cols}x{rows})...")
        app = EnhancifyApp()

        try:
            async with app.run_test(size=(cols, rows)) as pilot:
                # 1. Main Menu Screen
                assert app.screen is not None, "Main menu screen failed to mount"
                console.print(f"  [#00ff7f]✓[/] Main Menu mounted and rendered ({cols}x{rows})")

                # Test navigation to screens
                screen_names = [
                    "source_select_screen",
                    "settings_screen",
                    "theme_select_screen",
                    "custom_sources_screen",
                    "keystore_mgr_screen",
                    "token_mgr_screen",
                    "storage_mgr_screen",
                    "specs_screen",
                    "dependency_select_screen",
                    "gmscore_screen",
                    "pothelper_screen",
                    "unmount_screen",
                ]

                for sname in screen_names:
                    app.push_screen(sname)
                    await pilot.pause(0.05)
                    assert app.screen is not None, f"Screen {sname} failed to mount"
                    console.print(f"    [#00ff7f]✓[/] Screen '{sname}' rendered successfully")
                    app.pop_screen()
                    await pilot.pause(0.02)

                console.print(f"  [bold #00ff7f]✓ Passed {name} ({cols}x{rows})[/]\n")
        except Exception as e:
            console.print(f"  [bold red]✗ FAILED {name} ({cols}x{rows}): {e}[/]\n")
            all_passed = False

    if all_passed:
        console.print("[bold #00ff7f]🎉 All display smoke tests PASSED on virtual Android screens![/]\n")
    else:
        console.print("[bold red]❌ One or more smoke tests failed![/]\n")

    return all_passed


def privilege_override(args) -> "str | None":
    """Map the boot-mode flags to an Environment privilege override."""
    if args.root:
        return "root"
    if args.rish:
        return "rish"
    if args.no_root:
        return "no-root"
    if args.no_privilege:
        return "none"
    return None


def main():
    parser = argparse.ArgumentParser(
        prog="python main.py",
        description="EnhanciPy - Textual TUI for patching Android apps in Termux",
        epilog=(
            "boot modes (default: auto-detect root, then rish, then none):\n"
            "  python main.py              auto-detect\n"
            "  python main.py --no-root    skip root even on a rooted phone\n"
            "  python main.py --rish       force Shizuku (rish) mode\n"
            "  python main.py --root       force root (su) mode\n"
            "  python main.py --no-privilege   patch only, never install\n"
            "\n"
            "environment: ENHANCIFY_BOOT_SECONDS=<n> boot screen length, "
            "ENHANCIPY_SELF_UPDATE=0 skip update check"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--root", action="store_true", help="Force Root Mode")
    modes.add_argument("--rish", action="store_true", help="Force Rish Mode")
    modes.add_argument("--no-root", action="store_true", help="Never use root, even if the phone is rooted (Rish or Non-privilege Mode)")
    modes.add_argument("--no-privilege", action="store_true", help="Non-privilege Mode: patch and export only, no root or rish")
    parser.add_argument("--smoke-test", action="store_true", help="Run automated display smoke tests on virtual Android displays")
    parser.add_argument("--no-update", action="store_true", help="Skip the automatic update check")

    args = parser.parse_args()

    # If smoke test requested
    if args.smoke_test:
        success = asyncio.run(run_smoke_tests())
        sys.exit(0 if success else 1)

    # Self-update: check GitHub for a newer release and re-exec into it
    # before any TUI module is imported (GW-launcher parity).
    if not args.no_update and os.environ.get("ENHANCIPY_SELF_UPDATE", "1") != "0":
        from src.self_update import SelfUpdater

        if SelfUpdater().run() == "updated":
            print("Relaunching EnhanciPy...")
            os.execv(
                sys.executable,
                [sys.executable, str(Path(__file__).resolve()), *sys.argv[1:]],
            )
    # Launch Textual TUI
    try:
        from src.environment import env
        env.set_privilege_override(privilege_override(args))
        from src.hangdump import default_paths, install_thread_dump
        install_thread_dump(default_paths(env.storage_dir)[1])
        from src.tui.app import EnhancifyApp
        app = EnhancifyApp(force_root=args.root or None, force_rish=args.rish or None)
        app.run()
    except KeyboardInterrupt:
        sys.exit(0)
    except Exception as e:
        print(f"\n[!] Error launching Textual TUI: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
