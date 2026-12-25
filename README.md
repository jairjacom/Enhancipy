<div align="center">

<img src="docs/logo.svg" alt="EnhanciPy" width="560">

**Patch Android apps right on your phone, from a terminal UI in Termux.**

[![Release](https://img.shields.io/github/v/release/jairjacom/Enhancipy?label=release&color=2ea043)](https://github.com/jairjacom/Enhancipy/releases/latest)
[![Last commit](https://img.shields.io/github/last-commit/jairjacom/Enhancipy?color=blue)](https://github.com/jairjacom/Enhancipy/commits/main)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue)](https://www.python.org/)

Python-only fork of [Enhancify](https://github.com/Graywizard888/Enhancify), itself a fork of Revancify.

</div>

## What it does

EnhanciPy downloads an app, applies the patches you pick, signs it and, if
you allow it, installs the result. You never leave Termux.

<!-- FEATURES:START -->
### Patching

| Feature | What it does | Needs | Since |
| --- | --- | --- | --- |
| **Patch Android apps in Termux** | Pick an app, a version and the patches you want, then patch and sign it, all from a terminal UI on your phone. | Nothing extra | v1.0.0 |
| **Install it for you** | Install the patched app through root or Shizuku (rish), including a prompt to resolve version-downgrade conflicts. | Root or Shizuku | v1.0.0 |
| **Root mount, no re-signing** | With root, the patched app is mounted over the installed one straight from a safe system folder. No re-signing is needed, so the signature never matters. | Root or Shizuku | v1.10.2 |
| **Its own folders, safe next to Enhancify** | EnhanciPy keeps its logs, patched apps, backups and downloads in its own Enhancipy folders, so it can sit on the same phone as Enhancify without either overwriting the other. Your signing key is carried over automatically. | Storage access | v1.11.0 |
| **Old Twitter and new X patches, kept apart** | When one patch bundle mixes patches for the old Twitter app and the new X app (crimera/piko does), the patch list shows one family at a time. Switch with the Family button and Recommended, Select All and Deselect All only touch the family you are viewing. | Nothing extra | v1.10.0 |
| **Remembers your patch choices** | The patches you tick and the options you set (custom icon, app name, header logo and so on) are saved for each app and source the moment you change them, so the next patch run starts where you left off. A saved file that has since been deleted goes back to its default, with a notice. | Nothing extra | v1.12.0 |
| **Share the patch log** | After patching, press Share Logs and your phone's share sheet opens with the patch log attached, so you can send it to Telegram, WhatsApp or any other app. The app stays responsive while it opens. | Termux:API | v1.12.1 |
| **Live patch progress and timer** | The progress bar now moves as each patch is applied instead of sitting at 50%, a timer shows how long patching has been running and how long it took, and the live log shows the patcher's output as written. | Nothing extra | v1.12.2 |
| **Reseam switches** | Three switches in Configure, Features Toggles, all off: Ignore App Versions patches versions a bundle does not list, Leave Out Failed Patches finishes a build without the patch that failed, and Previous Reseam Engine offers a retry with the engine from the last release when the engine itself fails. | Nothing extra | v1.13.0 |
| **Reseam builds keep your signature** | With Use Custom Keystore on, your keystore signs Reseam builds; with it off, EnhanciPy's own key does. A new Reseam build then updates the last one in place, and moving between the two asks for one uninstall. | Nothing extra | v1.13.0 |
| **Clearer patch logs** | Every patch log opens with a boxed summary of your device, the app, the patch bundle, how the build is signed and the patch settings, and shows which native-library architectures the app file held when patching started next to the Optimize Libs setting. Reseam logs now match the layout of other sources. | Nothing extra | v1.15.0 |
| **Strip libs after patching** | Configure switch for .mpp sources: the patcher removes unused CPU architectures after patching instead of Optimize Libs rewriting the app first, so it works on the original file. In Root mode it is on whenever Optimize Libs is on, so the stock app that root mounting installs stays whole. Reseam sources ignore it. | Nothing extra | v1.16.0 |

### Sources

| Feature | What it does | Needs | Since |
| --- | --- | --- | --- |
| **Manage Sources** | One screen lists every patch source, repositories and imported files alike. Add or delete any of them and the changes stay after updates. | Nothing extra | v1.7.0 |
| **Import Patch File** | Use a `.mpp` patch bundle from your device as a source. The matching patcher is picked or downloaded for you. | Storage access | v1.4.0 |
| **Older Versions** | Pin one of a source's 5 newest releases as a local source that stays on that version until you delete it. | Nothing extra | v1.8.0 |
| **Always picks a release it can run** | For every source, EnhanciPy picks the newest release that has a patch file it can run, and shows that version in the source list. A source whose newest release is in a format EnhanciPy does not support yet no longer breaks: it falls back to its previous usable release. | Nothing extra | v1.12.3 |
| **Reseam sources (Anddea v5)** | Patch with Reseam bundles, the format Anddea's newest releases use. A source's signer key is shown and trusted the first time, and a changed key is refused. The patch list comes from the bundle, and after patching you see how many of your choices were applied. Configure, Runtime Dependencies checks that Java and the engine are ready. | Nothing extra | v1.13.0 |
| **Sources on Forgejo hosts (MadKarma)** | A source can live on a Forgejo site such as git.reseam.app, not only GitHub. Paste the repository link when you add a source. MadKarma's patches come ready-made as a starter source. Your GitHub token is never sent to another site, and files from any other site are refused. | Nothing extra | v1.14.0 |
| **Readable patch notes** | Before downloading, a popup shows the source's release notes, with long web addresses hidden so they are easy to read on a phone. | Nothing extra | v1.17.1 |

### Getting the app

| Feature | What it does | Needs | Since |
| --- | --- | --- | --- |
| **Bundle apps (APKM, APKS, XAPK)** | Apps that APKMirror serves as bundles are merged into one APK before patching, and install correctly afterwards. | Nothing extra | v1.3.7 |
| **Download in your browser when APKMirror blocks an app** | When APKMirror's browser check stops an automatic download, EnhanciPy opens the right page in your browser, marks the version your patch source targets, and carries on once the file lands in Downloads. It then brings Termux back to the front. | Storage access, Display over other apps | v1.9.0 |

### Look and feel

| Feature | What it does | Needs | Since |
| --- | --- | --- | --- |
| **10 themes** | From Cybernetic Green to Tokyo Night and OLED Midnight, with readable text and thin scrollbars in every one. Dialogs and lists fit small screens. | Nothing extra | v1.5.0 |
| **Automatic updates** | EnhanciPy checks for a newer version on every start and installs it. Turn it off in Configure, Features, Auto Update. | Nothing extra | v1.3.0 |
| **Choose how to start** | Rooted phone, but patching an app that needs no mounting? Start with `python main.py --no-root` to skip root, or `--no-privilege` to patch only. `--root` and `--rish` force those modes, and `--help` lists them all. The start screen reminds you. | Nothing extra | v1.12.0 |
| **Storage cleanup** | The storage cleaner removes downloaded tools and patches and shows how much space you get back, keeping imported patch files. Auto Cleanup in Configure can do it for you at startup, removing only what you have not used for 3, 7, 14 or 30 days. | Nothing extra | v1.17.0 |
<!-- FEATURES:END -->

## Requirements and permissions

Patching works with nothing extra. The table lists what the extra features need.

<!-- REQUIREMENTS:START -->
| Permission or tool | Needed for | How to set it up |
| --- | --- | --- |
| **Storage access** | Required | Run `termux-setup-storage` once in Termux and allow the prompt. |
| **Display over other apps** | Optional | Android Settings, Apps, Termux, Display over other apps: turn it on. Without it you switch back to Termux by hand. |
| **Root or Shizuku** | Optional | Only to install the patched app for you. Use `su`, or Shizuku running with its `rish` shell copied into Termux. Patching alone needs neither. |
| **Termux:API** | Optional | Only to share the patch log. Install the Termux:API app, then run `pkg install termux-api` in Termux. |
<!-- REQUIREMENTS:END -->

Core tools: Termux, `git`, Python 3.9+ and `java` (for signing and aligning
APKs). `aria2c` is optional and makes downloads faster.

## Quick start

```
pkg install git python openjdk-21 aria2
git clone https://github.com/jairjacom/Enhancipy.git
cd Enhancipy
pip install -r requirements.txt
python main.py
```

Optional flags:

```
python main.py --root        # force root (su) install mode
python main.py --rish        # force Shizuku (rish) install mode
python main.py --no-root     # skip root on a rooted phone
python main.py --no-privilege  # patch only, no root or rish
python main.py --help        # list all start modes
python main.py --no-update   # skip the automatic update check
```

## First run

On first start, EnhanciPy automatically downloads the two helper tools it
needs (an architecture-matched `aapt2` binary and `APKEditor.jar`) from this
project's GitHub Releases into its `bin/` folder. This is expected behavior,
needs roughly 12 MB of free space, and happens once.

## Installing patched apps

Patching works without special privileges. To let EnhanciPy install the
patched APK for you, you need either root (`su`) or the Shizuku app running
on your device with its `rish` shell copied into Termux (see the Shizuku
app's own instructions for enabling that).

## Changes

Every release is listed in [CHANGELOG.md](CHANGELOG.md).

<div align="center">

[![Telegram](https://img.shields.io/badge/Telegram-Join%20the%20group-2CA5E0?style=for-the-badge&logo=telegram&logoColor=white)](https://t.me/jair00den)
[![Latest Stable](https://img.shields.io/github/v/release/jairjacom/Enhancipy?style=for-the-badge&label=Latest%20Stable&color=2ea043)](https://github.com/jairjacom/Enhancipy/releases/latest)
[![Stars](https://img.shields.io/github/stars/jairjacom/Enhancipy?style=for-the-badge&color=e3b341)](https://github.com/jairjacom/Enhancipy/stargazers)
[![Open Issues](https://img.shields.io/github/issues/jairjacom/Enhancipy?style=for-the-badge&label=Open%20Issues&color=d73a4a)](https://github.com/jairjacom/Enhancipy/issues)

</div>
