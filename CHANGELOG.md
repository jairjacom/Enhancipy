# EnhanciPy Changelog

## [v1.17.4] — Reseam engine 1.8.3

### Added

- **Newer Reseam engine.** Reseam sources now patch with engine 1.8.3 instead of 1.8.2. EnhanciPy downloads it the first time you patch after updating. If a build fails because of the engine, turn on Previous Reseam Engine in Configure to retry with the last one.

## [v1.17.3] — Reseam engine 1.8.2

### Added

- **Newer Reseam engine.** Reseam sources now patch with engine 1.8.2 instead of 1.7.0. EnhanciPy downloads it the first time you patch after updating. If a build fails because of the engine, turn on Previous Reseam Engine in Configure to retry with the last one.

## [v1.17.2] — Complete patch log

### Fixed

- **The live patch log shows all of its text again.** Parts written in brackets were hidden while patching.

## [v1.17.1] — Readable patch notes

### Fixed

- **The patch notes popup shows all of the text again.** Some parts, mostly the short labels in brackets, were invisible. The same fix covers patch descriptions and option help.
- **Patch notes are easier to read.** Long web addresses are now hidden and only their labels are shown.

## [v1.17.0] — Storage cleanup

### Added

- **Auto Cleanup.** In Configure you can now have EnhanciPy remove downloaded tools and patches you have not used for 3, 7, 14 or 30 days. It runs when the app starts, tells you how much it freed, and is off unless you turn it on. Imported patch files and downloaded apps are kept.

### Fixed

- **Delete CLI & Patch Assets now frees the space.** It left the tool cache behind, which could be hundreds of megabytes. It now clears it too and shows how much you will get back before you confirm.
- **Imported patch files are no longer deleted by that button.** They cannot be downloaded again, so they are now kept, along with the tool they need.
- **Root users are warned before deleting downloaded apps** that remounting them later means downloading and patching again.

## [v1.16.5] — Reseam engine 1.7.0

### Added

- **Newer Reseam engine.** Reseam sources now patch with engine 1.7.0 instead of 1.6.2. EnhanciPy downloads it the first time you patch after updating. If a build fails because of the engine, turn on Previous Reseam Engine in Configure to retry with the last one.

## [v1.16.4] — Reseam engine 1.6.2

### Added

- **Newer Reseam engine.** Reseam sources now patch with engine 1.6.2 instead of 1.6.1. EnhanciPy downloads it the first time you patch after updating. If a build fails because of the engine, turn on Previous Reseam Engine in Configure to retry with the last one.

## [v1.16.3] — Reseam engine 1.6.1

### Added

- **Newer Reseam engine.** Reseam sources now patch with engine 1.6.1 instead of 1.6.0. EnhanciPy downloads it the first time you patch after updating. If a build fails because of the engine, turn on Previous Reseam Engine in Configure to retry with the last one.

## [v1.16.2] — Root mounting keeps the stock app whole

### Fixed

- **Root mounting no longer installs a trimmed stock app.** Root mounting
  installs the original app first when the installed version differs from
  the one you patched, then mounts the patched app over it. With Optimize
  Libs on, EnhanciPy used to rewrite that original before patching, so the
  stock app that got installed had lost the other CPU architectures. In
  Root mode, .mpp sources now always strip the unused architectures after
  patching, as if Strip Libs After Patching were on. The original stays
  whole and only the patched app is trimmed. You do not need to turn the
  switch on.

What changed for .mpp sources (Optimize Libs on):

| Mode | Strip Libs After Patching | Before | Now |
|---|---|---|---|
| Root | off | Original rewritten before patching, so the stock app was trimmed | Original untouched, patched app trimmed after patching |
| Root | on | Patched app trimmed after patching | Same |
| Rish or no privileges | off | Original rewritten before patching | Same |
| Rish or no privileges | on | Patched app trimmed after patching | Same |

Reseam sources are unchanged. With Optimize Libs off, Root mode does not
trim anything unless you turn Strip Libs After Patching on yourself.

## [v1.16.1] — Reseam engine 1.6.0

### Added

- **Newer Reseam engine.** Reseam sources now patch with engine 1.6.0 instead of 1.4.1. EnhanciPy downloads it the first time you patch after updating. If a build fails because of the engine, turn on Previous Reseam Engine in Configure to retry with the last one.

## [v1.16.0] — strip libs after patching, safer imports

### Added

- **Strip Libs After Patching (.mpp sources).** A new switch in Configure.
  When on, the patcher removes the CPU architectures your phone does not
  need after patching, and Optimize Libs no longer rewrites the app before
  patching. The patcher works on the original file. It is off by default.
  Reseam sources ignore it.

### Fixed

- **Importing an app no longer changes your original file.** Optimize Libs
  used to rewrite the APK you picked, so it stopped being the stock app.
  Imports are now copied into EnhanciPy's own app folder first, and only the
  copy is optimized or patched. Merged bundles (.apkm, .apks, .xapk) are
  saved there too, not next to the file you picked.

## [v1.15.0] — clearer patch logs, fewer dead switches

### Added

- **Clearer patch logs.** The patch log for Reseam sources now opens with the
  same boxed summary as other sources: your device, the app, the bundle and
  engine versions, how the build is signed, and the patch settings. Both
  kinds of log also show which native-library architectures the app file
  held when patching started, next to the Optimize Libs setting, so you can
  tell whether libraries were already trimmed.

### Fixed

- **Switches that did nothing are gone.** Force Background Whitelist, the CLI
  RipLib override (it repeated Optimize Libs), and two hidden leftovers no
  longer clutter Configure.
- **Clearer labels.** Multi-Patcher and Cache CLI Jar now say they apply to
  `.mpp` sources, not Reseam ones.
- **Old patch file types are no longer offered.** Only `.mpp` and Reseam
  patch files are used. A release that ships only the older `.rvp` or `.jar`
  files is treated as having nothing usable, instead of failing later.

## [v1.14.0] — Sources on Forgejo sites (MadKarma)

### Added

- **Sources on Forgejo sites.** A source can live on a Forgejo site such as
  git.reseam.app, not only GitHub: paste the repository link when adding a
  source. MadKarma's patches come ready-made as a starter source. Your GitHub
  token is never sent to another site, and files from any other site are
  refused.

### Fixed

- **Patching no longer fails on the wrong patcher.** Patching could fail, or
  the app list could stay empty (Waze, MorpheApp dev builds), when the newest
  downloaded patcher could not load a patches file. EnhanciPy now falls back
  to another installed patcher that can, remembers which one worked for each
  source, and uses that one to patch.

## [v1.13.0] — Reseam sources (Anddea v5)

### Added

- **Patch with Reseam sources.** Anddea's newest releases (v5) use a new
  patch format called Reseam. EnhanciPy now runs it: pick Anddea with
  pre-release on and patch as usual. The first time you use a Reseam source
  it shows the signer's key and asks you to trust it; a changed key is
  refused. Choose patches from the list the bundle itself provides, and
  after patching you see how many of your choices were applied.
- **Reseam health check.** Configure, Runtime Dependencies now checks Java,
  the Reseam engine and its self-test, and names exactly what is missing.
- **Three new switches** in Configure, Features Toggles (all off): Ignore
  App Versions (patch app versions a bundle does not list), Leave Out
  Failed Patches (finish the build without a patch that fails), and Previous
  Reseam Engine (after an engine failure, offer to retry with the engine
  from the last release).
- **Reseam builds keep your signature.** With Use Custom Keystore on, your
  keystore signs Reseam builds too; with it off, EnhanciPy's own key signs
  them, so a new Reseam build updates the last one in place. Changing from
  one to the other asks for one uninstall.
- **Your last patch log is kept** next to the new one, so a second run no
  longer erases the evidence of the first.

### Fixed

- **Watch builds picked for phone apps.** App lists no longer offer the
  Wear OS (watch) build of a phone app.

## [v1.12.3] — Anddea works again

### Fixed

- **Anddea showed a release EnhanciPy cannot use.** Anddea's newest
  releases moved to a patch format this version cannot run yet, so Anddea
  showed that release but failed to fetch it. EnhanciPy now picks the
  newest release it can actually use (the stable and pre-release lists each
  show the right one), and the source list shows the version that will be
  downloaded. Other sources behave the same way if they ever do this.
- **Clearer message when nothing is usable.** If a source has no usable
  release, you now get an explanation instead of a bare failure.

## [v1.12.2] — live patch progress and timer

### Added

- **Patching timer.** A counter shows how long patching has been running,
  and how long it took once it finishes.

### Fixed

- **Progress bar stuck at 50%.** During patching the bar stayed at 50%
  until the very end, then jumped to 100%. It now moves forward as each
  patch is applied, and the status line shows which one is being done.
- **Outdated install command in the README.** The quick start now installs
  Java 21, which newer patch tools need.

## [v1.12.1] — Share Logs works again

### Fixed

- **Share Logs did nothing useful.** After patching, the Share Logs button
  claimed to open the share menu but never did. It now opens your phone's
  share sheet with the patch log attached, so you can pick Telegram,
  WhatsApp or any other app. EnhanciPy no longer freezes while it opens,
  and if sharing is not possible you are shown where the log is saved.

## [v1.12.0] — start without root, remembers your patch choices

### Added

- **Start without root.** On a rooted phone you can now start EnhanciPy
  with `python main.py --no-root` when the app you are patching (Instagram,
  for example) does not need mounting. `--no-privilege` patches only, and
  `python main.py --help` lists every start mode. The start screen now
  shows a reminder.
- **Your patch choices are remembered.** The patches you tick and the
  options you set, such as a custom icon or header logo, are saved for each
  app and patch source as soon as you change them. The next time you patch
  the same app they are already in place.

### Fixed

- **`--root` and `--rish` did nothing.** The flags were accepted but the
  app still detected the mode by itself. They now take effect.
- **Options reset on every run.** Settings you changed were saved but not
  loaded back. A saved file that no longer exists goes back to its default,
  and you are told which option was reset.

## [v1.11.0] — own folders, steadier root mounting

### Fixed

- **Clashes with Enhancify on the same phone.** EnhanciPy shared its
  folders with Enhancify, so each app could overwrite the other's patched
  apps and logs. EnhanciPy now uses its own Enhancipy folders. Your signing
  key is copied over on first start, so updates to apps you already patched
  keep working. If you use root, mount your apps once more so they show up
  under Unmount.
- **Root mounting with an app you imported.** Mounting needed the original
  app but could not find it when you had imported the APK from another
  folder. It now uses that file, and the mount log says clearly which
  version of the original app it is using or what is missing.
- **Wrong "installed" detection on root.** The mount step could mistake a
  related app (for example YouTube Music) for the one you patched, or think
  the original was missing. It now checks the exact app and version.
- **Install through Shizuku on a fresh setup.** A folder needed for the
  install was only created when it already existed.

## [v1.10.2] — root mounting works again

### Fixed

- **Root mounting failed with "Can't open file".** On rooted phones the mount
  step could not find the patched app or the original app, so it stopped
  before mounting anything, and its log still claimed the install worked.
  Mounting now finds both files wherever EnhanciPy is installed, copies them
  to a system-readable folder first, works with app or source names that
  contain spaces, and reports a failed install honestly.
- **Needless re-signing in root mode.** If a custom keystore was enabled,
  EnhanciPy still re-signed the app even though a root mount never checks
  the signature. It now skips that step.

## [v1.10.1] — patching works with the newest Morphe patcher

### Fixed

- **Patching failed right away with the newest patcher.** Patch sources that
  use the Morphe patcher (Piko included) stopped with "Unknown option" the
  moment patching started, because the newest patcher no longer accepts one
  of the settings EnhanciPy always sent. EnhanciPy now checks what the
  installed patcher accepts and only sends the setting when it is supported.

## [v1.10.0] — old Twitter and new X patches kept apart

### Added

- **Old Twitter and new X patches, kept apart.** crimera/piko now puts patches
  for the old Twitter app and the new X app in one bundle, so the patch list
  mixed both and you could not tell which belonged where. When a bundle
  contains both, the list now shows one family at a time. The Family button
  (or F) switches between Legacy and NewX, and Recommended, Select All and
  Deselect All only touch the family you are viewing. Patches that work with
  both apps show up in both lists. Patch details are read when the bundle is
  downloaded, so a bundle you already have lists shared patches only under
  Legacy until the next update.

## [v1.9.0] — browser download when APKMirror blocks an app

### Added

- **Download in your browser when APKMirror blocks an app.** Some apps
  (Instagram, for example) are protected by a browser check, so EnhanciPy
  could not download them and showed an empty version list. It now tells you
  what happened and offers "Use Browser": it lists the versions, marks the
  one your patch source targets (with its build number), opens the APKMirror
  page in your browser, and carries on by itself once the file lands in
  Downloads.
- **Back to Termux automatically.** When the browser download is detected,
  EnhanciPy brings Termux back to the front. This needs Termux's "Display
  over other apps" permission in Android settings; without it you switch back
  by hand as before.

### Fixed

- **Apps with no listed version.** When a patch source does not name a
  supported version for an app, EnhanciPy now asks the patch bundle for its
  target version instead of recommending nothing.
- **Fewer requests to APKMirror.** A blocked or rate-limited app now costs
  one request instead of about ten.

Note: the file you downloaded stays in your Downloads folder (a copy is
used); delete the original yourself when you no longer need it.

## [v1.8.1] — pre-release follows the newest release

### Fixed

- **Pre-release setting no longer serves older builds.** With Pre-release
  turned on, EnhanciPy picked the latest development build even when a newer
  stable release existed (for example after a maintainer promoted the last
  dev build or stopped publishing dev builds). It now uses whichever release
  is newest, stable or pre-release, for both patches and the CLI.

## [v1.8.0] — older patch versions

### Added

- **Older Versions.** On the source list, press O (or tap "Older Versions")
  to pick a remote source and see its 5 newest releases. Choose one and it is
  downloaded and imported as a local source that stays on that version until
  you delete it in Manage Sources. The list follows your Pre-release
  setting, and a help button explains the steps.

### Removed

- **Bundle Patcher (Experimental).** It only saved links that nothing else
  used. Use Older Versions or Import Patch File instead.

## [v1.7.0] — one list of sources you control

### Added

- **Manage Sources replaces Custom Sources.** One screen lists every source,
  both patch repositories and imported patch files. Add or delete any of
  them from there.

### Fixed

- **The source list no longer carries defaults you never use.** It starts
  with Anddea, MorpheApp, hoo-dles and NewX. Delete the ones you don't want
  and they stay gone after updates. If your active source was one of the
  removed defaults, the app switches to Anddea.
- **Deleting the active source now picks a valid one** instead of leaving
  a missing source selected.
- **Source list is empty-safe.** With no sources, the list explains how to
  add one and "Proceed" tells you to add a source first.

## [v1.6.0] — dialogs that fit small screens, language checklist

### Added

- **Pick languages from a checklist.** Options that take a list of language
  codes (such as "String resources to keep") now open a scrollable checklist
  with a live "N of 92 selected" count instead of one long text line.
  "Deselect all" lets you clear everything and tick only the few you want.
  Saving with nothing ticked is blocked, so you can't accidentally keep
  every language.

### Fixed

- **Long messages were cut off in dialogs** (for example the install result).
  Text now wraps to fit the screen.
- **Scrollbars were drawn over the text field and the bottom key bar.**
  Both are clean again.
- **Choice and toggle lists could show as an empty box** on small screens.
  They now show their rows and scroll.
- **The "Running DEX Optimization" spinner overflowed its dialog.** It now
  fits.
- **The live patch log scrolled sideways on narrow screens.** Long lines now
  wrap.

## [v1.5.1] — signing keys that work with every patch source

### Added

- **Warning when you turn on "Use Custom Keystore" without one set up.**
  Settings now tells you right away and explains how to fix it.

### Fixed

- **Patching with the built-in signing key failed with newer Morphe tools.**
  The app now creates its own signing key the first time you patch and
  reuses it, so every patch source signs with the same key and updates
  keep installing over older builds. A key you already have is kept.
- **"Use Custom Keystore" could fail only at the very end.** Patching now
  stops immediately, with the reason, if your keystore is missing or
  unreadable, instead of finishing and then failing to install.
- **The built-in key could be used while "Use Custom Keystore" was on**
  with tools that can't skip signing. Your own key is now the only one
  used for the final app.
- **The wrong keystore file could be used** when more than one was in the
  keystore folder. The app now uses exactly the one you set up.
- **Imported keystores were always treated as one type**, so some of them
  failed when signing. The real type is now detected, and a wrong password
  no longer wipes the keystore you already had.
- **Tool features could be misdetected** after switching to a different
  patching tool version, which affected signing and native-library options.

## [v1.5.0] — easier-to-read text, thin scrollbars, new themes

### Added

- **Five new themes:** Kanagawa Dragon, Gotham, Moonfly, Jellybeans and
  Tokyo Night.
- **Swipe sideways panels.** Panels with wide content that can't wrap now
  move sideways when you drag them up or down, just like vertical panels
  follow your finger. At the edge, the swipe scrolls the page again.

### Fixed

- **Secondary text (hints, placeholders, unselected markers, waiting
  labels) was too close to the panel background** and hard to read. Every
  theme now uses a clearly readable shade.
- **Scrollbars were thick and blended into the background.** They are now
  a single thin line in the theme's colors, with a dot at each end instead
  of arrows.

### Removed

- The Dracula Vampire, Nordic Frost and Catppuccin Mocha themes. If one of
  them was selected, the app falls back to OLED Midnight.

## [v1.4.0] — import your own patch files

### Added

- **Import Patch File.** On the source list, the new "Import Patch File"
  button (or `I`) lets you pick a `.mpp` patch bundle from your device,
  name it, and use it like any other source — choose an app, version and
  patches, then patch. Imported sources are tagged `[LOCAL]` and are kept
  between sessions.
- **The right CLI is picked automatically.** The patcher version the
  bundle was built for is compared with the CLIs you already have. If none
  fits, the latest Morphe CLI is downloaded; if that still doesn't match,
  you are warned and asked before importing.
- **Imported sources can be removed** from Custom Sources, which also
  deletes their stored files.

## [v1.3.8] — status badges and scrollbars now match your theme

### Fixed

- **The privilege and network status badges in the header always showed
  the same two colors**, no matter the actual mode or connection state.
  They now use distinct colors for Rish Mode, root, offline, and partial
  connectivity, so you can tell the state at a glance.
- **Scrollbars everywhere except the main screen border ignored your
  selected theme**, always showing a fixed navy thumb on a black track —
  in list screens, detail cards, the log viewer, and dialogs. They now
  use your theme's colors and update immediately when you switch themes.

## [v1.3.7] — opening Specs no longer freezes; bundle apps actually install now

### Fixed

- **The Specs screen froze for a moment every time you opened it.** It now
  opens instantly.
- **Downloading a patches list could end with an empty "Asset load
  failed" error and a blank app list**, even though the list had actually
  loaded fine. This no longer happens.
- **Patching some apps downloaded as a "bundle" from APKMirror (or any app
  with multiple CPU versions) could fail with a confusing certificate
  error**, especially for patches that unlock paid features. Fixed.
- **Those same apps could then fail to install** with an "invalid APK"
  error after patching succeeded. Fixed.
- **Rish installs failed to even start for any app whose name has a space
  in it** (most apps) with a "failed to stage APK" error. Fixed.
- **Installing a patched app over the original (unpatched) version from
  the Play Store failed with a signature error and no way forward.**
  EnhanciPy now offers to uninstall the original app and install the
  patched one, the same way it already does for version downgrades.

## [v1.3.6] — clearer error when your Java version is too old

### Fixed

- **Patching with some sources (e.g. MorpheApp) on OpenJDK 17 used to
  crash with a raw Java error instead of a useful message.** EnhanciPy
  now checks the CLI you're about to run against your installed Java
  version beforehand, and if it's too old, tells you plainly which
  OpenJDK version to install instead of letting the patch attempt
  crash partway through.

## [v1.3.5] — screens open instantly now

### Fixed

- **Opening any screen no longer freezes the app.** EnhanciPy used to
  pause for up to a couple of seconds on every screen you opened while
  it re-checked root/Rish access and your network connection. Those
  checks now run in the background — the screen opens immediately with
  the last known status and updates it moments later.
- **The main menu's "Unmount Patched App" button now shows up reliably**
  once root access is confirmed, instead of only appearing if it was
  detected before the menu first drew.
- Removed a hidden background process the header was launching on every
  screen open for no visible benefit, shaving more time off each
  transition.
- Pressing **Install** now shows the "Installing APK" progress screen
  immediately instead of freezing first while it double-checks
  privileges.

## [v1.3.4] — uniform windows that adapt to the keyboard

### Added

- **Every screen now shares the same window layout** — header, content
  area, and footer line up identically across the whole app instead of
  drifting slightly from screen to screen.
- **Lists and scrolling panels now grow and shrink with your terminal
  size.** When the on-screen keyboard hides, lists expand to use the
  extra room; when it pops up and shrinks the terminal, they shrink back
  down instead of overflowing.

## [v1.3.3] — complete setup instructions on the project page

### Fixed

- The setup instructions on the project page skipped the step that
  downloads the app itself, so someone following them from scratch
  could not get started. They now cover the whole sequence: install
  the needed Termux packages, download the app, install its Python
  requirements, and run it. The page also explains what gets
  downloaded automatically on first start.

## [v1.3.2] — version list now sorted newest to oldest

### Fixed

- **The version list for an app could show up in a random order** every
  time you opened it, sometimes even changing which version showed a
  recommended tag first. It now always shows the up to 3 newest
  recommended versions at the top, followed by every other version
  newest to oldest, and "Auto Recommended" always picks the newest
  recommended version.

## [v1.3.1] — rish installs and optimizes the actual patched app

### Fixed

- **Some patched apps now install and optimize correctly.** When a patch
  set changes an app's package name (so the patched app is installed
  alongside the original instead of replacing it), the install process now
  detects and uses the patched app's real package — so speed optimization
  and auto-launch target the app you actually just installed, not the
  original. You'll also see a note in the result when this happens.
- **Android version detection could silently read as 0**, which quietly
  skipped the "bypass low target SDK" install option on some devices even
  when it was turned on in Settings. Fixed so the device's real Android
  version is always read correctly.

## [v1.3.0] — automatic updates on launch

### Added

- EnhanciPy now checks for a newer version every time it starts and
  installs it automatically, so you're always on the latest release
  without re-cloning or pulling by hand. Turn it off any time in
  Configure ▸ Features ▸ Auto Update.

## [v1.2.1] — correct version display

### Fixed

- The app showed version 1.0.0 even when you had a newer version
  installed, and the changelog screen displayed the release notes for
  1.0.0 instead of the version you actually have. Both now show the
  correct version and its release notes.

## [v1.2.0] — scrollbar arrow decoration

### Added

- **Scrollbars now show ▲▼ (vertical) / ◀▶ (horizontal) arrow glyphs** at
  both ends, app-wide, on every screen. Colored with the active theme's
  scrollbar accent and hover color, so they recolor exactly like the thumb
  and need no per-theme work. Clicking an arrow step-scrolls, same as
  clicking the end of the track today.

## [v1.1.0] — theme persistence fix + rish downgrade-conflict resolution

### Fixed

- **Theme choice no longer resets.** The test suite was writing straight to
  the live `.config` file (no test isolation), so running `pytest` reverted
  whatever theme you'd picked back to Cybernetic Green. Tests now run
  against a throwaway sandboxed config; your selected theme survives every
  relaunch.

### Added

- **Version-downgrade conflict dialog.** Installing a patched APK with a
  lower version code than the currently installed app used to fail with a
  generic Rish error. It now detects `INSTALL_FAILED_VERSION_DOWNGRADE` and
  offers a clear Yes/No dialog (green Yes, red No, legible in every theme)
  to uninstall the current version and install the patched one in a single
  flow.
- **Settings ▸ Allow Version Downgrades is now wired up.** When enabled, the
  Rish installer first tries a data-preserving `pm install -d`; the
  uninstall-and-reinstall prompt only appears if that still fails.

## [v1.0.0] — first release

EnhanciPy is a pure-Python Textual TUI for patching Android apps on Termux.
It is a full rewrite of the Enhancify bash/dialog tool (itself a fork of
Revancify), based on Enhancify v6.2.6, modded by jair-00.

### What it does

- Downloads a patch source's ReVanced-style CLI + patch bundle, picks an app
  and version, and patches it — all inside Termux, no PC required.
- Fetches APKs from APKMirror with version tags (RECOMMENDED / INSTALLED /
  STABLE / BETA), or imports a local APK / APKM / APKS / XAPK.
- Merges split bundles (APKM/APKS/XAPK) with APKEditor and strips unused
  native ABIs with aapt2.
- Signs with the bundled apksigner + BouncyCastle, or your own keystore, and
  installs via root mount, Shizuku `rish`, or plain export to storage.
- Manages extra dependencies (GmsCore, PotHelper), GitHub tokens, custom
  patch sources, bundle patchers, and stock-app backups.

### Differences from Enhancify v6.2.6

- The bash/`dialog` UI is gone. The whole interface is Textual: real
  scrolling, long-press patch descriptions, animated toggles, gradient
  download gauges, and live progress on every long operation.
- Every colour comes from one ~14-value theme token palette, so switching a
  theme repaints the running screen instantly.
- Layout is verified at 40×25 through 120×40, so it fits a portrait phone.
- `bin/aapt2` and `bin/APKEditor.jar` are downloaded on first launch from
  this project's own release assets instead of third-party repositories, and
  can be re-fetched from Configure ▸ Runtime Dependencies.
- The GmsCore directory is `Dependencies/`, holding both GmsCore and
  PotHelper, always resolved to the latest published APK.
