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
- Package layout (rootless / RootHide / rootful), package ID and name, icon, and daemon arguments are all configurable
- Package versions are `2.<upstream tag>` (e.g. AGH v1.0.1 → 2.1.0.1)

## Requirements

- Python 3.9 or later (no extra modules)
- For source builds: Go, Node.js / npm, git
- Network access (upstream tag checks, release downloads, npm ci)
- To run the builder on a jailbroken iOS device itself, use the fixed Node.js package: the original nodejs-ios launcher script passes its V8 flags to node as a single argument under zsh, so node fails to start. [nodejs-ios-fix](https://github.com/CrossDarkrix/nodejs-ios-fix/releases/tag/0.0.1)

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
```

On a Mac, the usual entry point is a small `build.sh` wrapper (fresh clone → `--src ADG_HOME --frontend --force`).
Built packages land in `dist/`.

## Options

### Build modes

| Option | Description |
|---|---|
| `--src <dir>` | Build with Go from the given source tree |
| `--update-src <dir>` | Move a dedicated clone to the newest tag, re-apply the patch, build from source |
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
| `--jailbreak rootless\|roothide\|rootful` | rootless | Package layout (see below) |
| `--package-id <id>` | com.crossdarkrix.adguardhome | Package field and daemon label |
| `--package-name <name>` | AdGuardHome (`<layout>`) | Name field |
| `--icon <png>` | built-in icon | Embed a different PNG icon |
| `--daemon-args "<args>"` | `--no-check-update -w <workdir>` | Arguments baked into the daemon plist |
| `--no-daemon-args` | — | Ship a binary-only daemon plist (no arguments) |

### Layouts

| Layout | Prefix | Architecture |
|---|---|---|
| rootless | `/var/jb` | iphoneos-arm64 |
| roothide | `/var/jb` (contents identical to rootless) | iphoneos-arm64e |
| rootful | none | iphoneos-arm |

### About daemon arguments

- **On iOS 16 and earlier (Dopamine etc.), keep the arguments embedded in the plist (the default).** Without an explicit working directory, where the configuration lives can become ambiguous depending on how the daemon is started.
- The default arguments include `--no-check-update`, so the daemon never updates itself outside the package manager.
- The binary-only form is for experimenting on iOS 17 and later.

## State files

Kept next to the script.

- `last_tag.txt` — the last upstream tag that was packaged
- `dist/` — built .deb files
- `auto-src/` — dedicated clone used by `--update-src`
- `fetch-failures.log` — fetch failure log (cron operation)