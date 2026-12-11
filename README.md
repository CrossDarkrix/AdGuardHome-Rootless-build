<p align="center">
    <img alt="AdGuardHome iOS deb Builder" src="image/AdGuard.png" width="150px" height="150px">
</p>

# AdGuardHome iOS deb Builder

A single-file build script that packages AdGuard Home into a .deb for jailbroken iOS.
It can package the official binary or build from source with Go.

[日本語](README_ja.md)

## Features

- Built-in Mach-O platform retargeting (macOS → iOS) and ad-hoc re-signing; no `ldid` required
- Ships with the workaround for `os.Executable()` failing on jailbroken iOS, applied automatically to source trees that do not have it yet
  - An `ios-fixes.patch` placed next to the script takes precedence over the embedded copy
- Stamps version, channel, and commit time into the binary via ldflags, the same way the official build script does
- Package layout (rootless / RootHide / rootful), package ID and name, and icon are all configurable; the daemon's arguments live in a `daemon.args` file shipped in the package and can be edited on the device
- Package versions are `2.<upstream tag>` (e.g. AGH v1.0.1 → 2.1.0.1)
- Can itself run on a jailbroken iOS host: when node reports platform `ios`, the frontend build spoofs `darwin` for the toolchain, installs with `--ignore-scripts`, and retargets the native binaries in `node_modules` (esbuild, rollup, ...) to iOS automatically
- Also on an iOS host, a missing or outdated Go toolchain is provisioned automatically: the official darwin/arm64 distribution of the version `go.mod` requires is downloaded, its binaries are retargeted to iOS, and the tree is cached in `go-tc/` next to the script
- A missing git is handled too: on an iOS host it is installed via apt; if git is still unavailable, `--clean-build` downloads the source archive instead of cloning, and the iOS patch is applied by a built-in diff applier (tag resolution falls back to the CHANGELOG)

## Requirements

- Python 3.9 or later (no extra modules)
- For source builds: Go, Node.js / npm, git
- Network access (upstream tag checks, release downloads, npm ci)
- To run the builder on a jailbroken iOS device itself, use the fixed Node.js package: the original nodejs-ios launcher script passes its V8 flags to node as a single argument under zsh, so node fails to start. [nodejs-ios-fix](https://github.com/CrossDarkrix/nodejs-ios-fix/releases/tag/0.0.1) — when node is missing entirely, the builder installs this package automatically if it runs as root (or via sudo), and then installs npm via apt (the package ships node only, and apt's npm needs nodejs present first).

## Usage

```sh
# Check the latest upstream release; package the official binary if new
python3 build_AdGuardHome_deb.py

# Build from a local source tree
python3 build_AdGuardHome_deb.py --src <AdGuardHome source tree>

# Package an official release zip
python3 build_AdGuardHome_deb.py --zip AdGuardHome_darwin_arm64.zip [--tag vX.Y.Z]

# Package a local tar.gz
python3 build_AdGuardHome_deb.py --tarball <file> [--tag vX.Y.Z]

# Move a dedicated clone to the newest tag, re-apply the patch, build from source (for cron)
python3 build_AdGuardHome_deb.py --update-src <clone dir>

# Wipe a dir, freshly clone upstream into it and build from source (the build.sh flow, built in; dir optional)
# Without a dir, the clone goes into ./build and the package lands in ./dist
python3 build_AdGuardHome_deb.py --clean-build [dir]
```

Built packages land in `dist/`.

## Options

### Build modes

| Option | Description |
|---|---|
| `--src <dir>` | Build with Go from the given source tree |
| `--update-src <dir>` | Move a dedicated clone to the newest tag, re-apply the patch, build from source |
| `--clean-build [dir]` | Wipe the dir (default: a `build/` folder in the current directory), freshly clone the upstream repo into it and build from source (`--src <dir> --frontend --force` in one option; only an empty dir or an existing clone is wiped). The .deb lands in `dist/` in the current directory |
| `--dist <dir>` | Write the .deb to this folder instead of the default output folder |
| `--zip <file>` | Package an official release zip |
| `--tarball <file>` | Package a local tar.gz |
| `--force` | Rebuild even if the tag is already recorded |
| `--tag vX.Y.Z` | Set the tag explicitly (when it cannot be detected from the tree or archive) |
| `--frontend` | With `--src`, always rebuild the web UI (normally only when assets are missing) |
| `--go <path>` | Go binary location (auto-detected normally) |
| `--patch <file>` | iOS patch location (normally `ios-fixes.patch` next to the script, else the embedded copy) |

### Packaging

| Option | Default | Description |
|---|---|---|
| `--jailbreak <layout>[,<layout>...]` | rootless | Package layout(s) (see below). A comma-separated list (e.g. `rootless,roothide`) assembles several layouts' .deb from the same binary in one run |
| `--package-id <id>` | com.crossdarkrix.adguardhome | Package field and daemon label |
| `--package-name <name>` | AdGuardHome (<layout>) | Name field |
| `--icon <png>` | built-in icon | Embed a different PNG icon |

### Layouts

| Layout | Prefix | Architecture |
|---|---|---|
| rootless | `/var/jb` | iphoneos-arm64 |
| roothide | `/var/jb` (contents identical to rootless) | iphoneos-arm64e |
| rootful | none | iphoneos-arm |

### About daemon arguments

The daemon's arguments live in `daemon.args`, shipped next to the supervisor at `<prefix>/opt/ADG/daemon.args` — one argument per line.
The supervisor reads it at every launch, so the arguments can be changed on the device (edit the file, restart the daemon) without rebuilding the package.
If the file is missing or empty, the defaults apply: `--no-check-update -w <prefix>/var/mobile/agh` — never self-update outside the package manager, and a fixed working directory so the configuration location never depends on how the daemon was started.

## State files

Kept next to the script.

- `last_tag.txt` — the last upstream tag that was packaged
- `dist/` — built .deb files
- `auto-src/` — dedicated clone used by `--update-src`
- `fetch-failures.log` — fetch failure log (cron operation)

## FAQ

**Can it block YouTube ads?**
No.
YouTube serves ads from the same domains as the videos themselves, so DNS filtering cannot tell them apart.
That is true for AdGuard Home on every platform, not just this iOS package.
For YouTube you still want a tweak such as uYou.

## Future idea: Settings app integration

A PreferenceLoader bundle built with theos could add Settings entries (daemon on/off, update checks, and so on).
That build needs theos and the iOS SDK, so it would be done on a Mac.
If it happens, it would arrive as a `--with-settings` option that bundles the settings into the package.
The daemon's arguments already live in the editable `daemon.args` file, which such a bundle could simply rewrite.
