#!/usr/bin/env python3
"""AdGuard Home (rootless iOS) auto deb builder -- single-file edition.

Checks the latest upstream AdGuardHome release; when a new tag appears,
downloads the official darwin/arm64 build, retargets it to iOS and
assembles the rootless .deb. Everything the package needs is generated
here in code -- the Mach-O patch (formerly patch_macho.py), the
LaunchDaemon plist (plistlib; it starts a small Python
supervisor that spawns the binary through zsh -- a direct spawn
lands in the 6 MB daemon jetsam band and is killed within a
minute, see make_supervisor),
the maintainer scripts and the control file -- and the .deb itself is written as a
pure-Python ar archive, so neither dpkg-deb nor a template tree is
required, and the package icon is embedded below as base64:
this file is fully self-contained.

Usage:
  build_AdGuardHome_deb.py              check + build if a new tag exists
  build_AdGuardHome_deb.py --force      rebuild the latest tag even if built
  build_AdGuardHome_deb.py --zip <AdGuardHome_darwin_arm64.zip> --tag vX.Y.Z
  build_AdGuardHome_deb.py --src <AdGuardHome source tree> [--go <go binary>]
  build_AdGuardHome_deb.py --update-src <clone dir> [--patch <file>]
                   cron mode: resolve the newest upstream tag,
                   move the clone to it, re-apply the iOS patch
                   (default: ios-fixes.patch next to this script)
                   and build from source.
                   build the binary from a (patched) source tree
                   instead of using the official release binary:
                   the route that carries the local iOS fixes.
  build_AdGuardHome_deb.py --tarball <archive.tar.gz> --tag vX.Y.Z
  build_AdGuardHome_deb.py --clean-build [dir]
                   wipe dir (default: a build/ folder in the
                   current directory), freshly clone the upstream
                   repo into it and build from source: the build.sh
                   flow (--src <dir> --frontend --force) in one
                   option. The .deb lands in dist/ in the current
                   directory.
  build_AdGuardHome_deb.py --jailbreak layout[,layout,...]
                   package layout(s) for any mode: a single layout
                   name, or a comma-separated list to assemble
                   several layouts' .deb from the same binary in
                   one run (rootless and roothide are identical
                   except for the deb Architecture label; rootful
                   differs by its path prefix). One DEB_BUILT line
                   is printed per package.

Output (stdout):
  NO_UPDATE            latest tag already built
  FETCH_FAILED         GitHub could not be reached; state untouched
  DEB_BUILT: <path>    a new .deb was assembled (state updated);
                       with several layouts, one line per package
Exit codes: 0 ok / no update, 2 fetch failed, 3 build failed.
"""

import argparse
import base64
import gzip
import hashlib
import io
import json
import os
import plistlib
import re
import shlex
import shutil
import subprocess
import tempfile
import struct
import sys
import tarfile
import time
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "last_tag.txt")
DIST = os.path.join(HERE, "dist")
REPO = "AdguardTeam/AdGuardHome"

# The iOS fixes (executable-path fallback for jailbroken iOS), embedded
# so this script stays a single file. An ios-fixes.patch placed next to
# the script takes precedence over this copy.
IOS_PATCH = r'''diff --git a/internal/home/home.go b/internal/home/home.go
index 20ea7d1..f7edac7 100644
--- a/internal/home/home.go
+++ b/internal/home/home.go
@@ -995,6 +995,29 @@ func newTLSManager(
 	return tlsMgr, nil
 }
 
+// executablePath returns the path of the current executable.  On jailbroken
+// iOS, dyld does not provide the executable path to the Go runtime, so
+// os.Executable fails there.  In that case, fall back to resolving os.Args[0]
+// against the current working directory.
+func executablePath() (path string, err error) {
+	path, err = os.Executable()
+	if err == nil {
+		return path, nil
+	}
+
+	a0 := os.Args[0]
+	if filepath.IsAbs(a0) {
+		return a0, nil
+	}
+
+	wd, wdErr := os.Getwd()
+	if wdErr != nil {
+		return "", err
+	}
+
+	return filepath.Join(wd, a0), nil
+}
+
 // initUpdate configures and runs update of this application.  logger and tlsMgr
 // must not be nil.
 func initUpdate(
@@ -1007,7 +1030,7 @@ func initUpdate(
 	workDir string,
 	confPath string,
 ) (upd *updater.Updater, isCustomURL bool) {
-	execPath, err := os.Executable()
+	execPath, err := executablePath()
 	fatalOnError(ctx, baseLogger, errors.Annotate(err, "getting executable path: %w"))
 
 	updLogger := baseLogger.With(slogutil.KeyPrefix, "updater")
@@ -1245,7 +1268,7 @@ func initWorkingDir(opts options) (workDir string, err error) {
 		workDir = opts.workDir
 	} else {
 		var execPath string
-		execPath, err = os.Executable()
+		execPath, err = executablePath()
 		if err != nil {
 			// Don't wrap the error, because it's informative enough as is.
 			return "", err
'''

_embedded_patch = None

def default_patch_path() -> str:
    """Where git apply should read the iOS fixes from: the patch file
    next to this script when there is one, otherwise a temp file
    written from the embedded copy."""
    global _embedded_patch
    beside = os.path.join(HERE, "ios-fixes.patch")
    if os.path.exists(beside):
        return beside
    if _embedded_patch is None:
        fd, _embedded_patch = tempfile.mkstemp(prefix="ios-fixes-",
                                               suffix=".patch")
        with os.fdopen(fd, "w") as f:
            f.write(IOS_PATCH)
    return _embedded_patch

# The package icon (512x512 PNG), embedded so this file is self-contained.
ICON_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAgAAAAIAEAYAAACk6Ai5AAAAAXNSR0IArs4c6QAAAMJlWElmTU0AKgAAAAgABgESAAMAAAABAAEA"
    "AAEaAAUAAAABAAAAVgEbAAUAAAABAAAAXgEoAAMAAAABAAIAAAExAAIAAAASAAAAZodpAAQAAAABAAAAeAAAAAAAAABIAAAAAQAA"
    "AEgAAAABUGl4ZWxtYXRvciAzLjEuMTgAAASQBAACAAAAFAAAAK6gAQADAAAAAQABAACgAgAEAAAAAQAAAgCgAwAEAAAAAQAAAgAA"
    "AAAAMjAyNjoxMjowNyAyMDozODozNADgmpx5AAAACXBIWXMAAAsTAAALEwEAmpwYAAADr2lUWHRYTUw6Y29tLmFkb2JlLnhtcAAA"
    "AAAAPHg6eG1wbWV0YSB4bWxuczp4PSJhZG9iZTpuczptZXRhLyIgeDp4bXB0az0iWE1QIENvcmUgNi4wLjAiPgogICA8cmRmOlJE"
    "RiB4bWxuczpyZGY9Imh0dHA6Ly93d3cudzMub3JnLzE5OTkvMDIvMjItcmRmLXN5bnRheC1ucyMiPgogICAgICA8cmRmOkRlc2Ny"
    "aXB0aW9uIHJkZjphYm91dD0iIgogICAgICAgICAgICB4bWxuczp0aWZmPSJodHRwOi8vbnMuYWRvYmUuY29tL3RpZmYvMS4wLyIK"
    "ICAgICAgICAgICAgeG1sbnM6ZXhpZj0iaHR0cDovL25zLmFkb2JlLmNvbS9leGlmLzEuMC8iCiAgICAgICAgICAgIHhtbG5zOnht"
    "cD0iaHR0cDovL25zLmFkb2JlLmNvbS94YXAvMS4wLyI+CiAgICAgICAgIDx0aWZmOllSZXNvbHV0aW9uPjcyMDAwMC8xMDAwMDwv"
    "dGlmZjpZUmVzb2x1dGlvbj4KICAgICAgICAgPHRpZmY6WFJlc29sdXRpb24+NzIwMDAwLzEwMDAwPC90aWZmOlhSZXNvbHV0aW9u"
    "PgogICAgICAgICA8dGlmZjpSZXNvbHV0aW9uVW5pdD4yPC90aWZmOlJlc29sdXRpb25Vbml0PgogICAgICAgICA8dGlmZjpPcmll"
    "bnRhdGlvbj4xPC90aWZmOk9yaWVudGF0aW9uPgogICAgICAgICA8ZXhpZjpQaXhlbFlEaW1lbnNpb24+NTEyPC9leGlmOlBpeGVs"
    "WURpbWVuc2lvbj4KICAgICAgICAgPGV4aWY6UGl4ZWxYRGltZW5zaW9uPjUxMjwvZXhpZjpQaXhlbFhEaW1lbnNpb24+CiAgICAg"
    "ICAgIDx4bXA6TWV0YWRhdGFEYXRlPjIwMjYtMTItMDdUMjA6NDA6MzYrMDk6MDA8L3htcDpNZXRhZGF0YURhdGU+CiAgICAgICAg"
    "IDx4bXA6Q3JlYXRlRGF0ZT4yMDI2LTEyLTA3VDIwOjM4OjM0KzA5OjAwPC94bXA6Q3JlYXRlRGF0ZT4KICAgICAgICAgPHhtcDpD"
    "cmVhdG9yVG9vbD5QaXhlbG1hdG9yIDMuMS4xODwveG1wOkNyZWF0b3JUb29sPgogICAgICA8L3JkZjpEZXNjcmlwdGlvbj4KICAg"
    "PC9yZGY6UkRGPgo8L3g6eG1wbWV0YT4KaSlG+wAAQABJREFUeAHs3Qd4VMXawPH3bEkvlEBoIl1ABCkiqAgIIoqFq0YQSCgJoSii"
    "FNu9KterfgoICCIdKVZQxBawYUEB+7VfC6gICCQgSSA9e75dsydYKJtsO+W/z5OHsHtm5n1/szk7M3uKCA8EEEAAAQQQQAABBBBA"
    "AAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBA"
    "AAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBA"
    "AAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBA"
    "AAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBA"
    "AAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBA"
    "AAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBAAAEEEEAAAQQQQAABBBBA"
    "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"
)

# ---------------------------------------------------------------- package --

JAILBREAKS = {
    # name: (path prefix, deb Architecture). roothide is the rootless
    # layout under the arm64e label, exactly how RootHide packages ship.
    "rootless": ("/var/jb", "iphoneos-arm64"),
    "roothide": ("/var/jb", "iphoneos-arm64e"),
    "rootful": ("", "iphoneos-arm"),
}

def default_daemon_args(prefix: str):
    """The daemon's built-in default arguments: never self-update
    (the package manager owns updates) and a fixed working
    directory under the mobile home. Shipped as daemon.args and
    also the supervisor's fallback when that file is missing or
    empty."""
    return ["--no-check-update", "-w", prefix + "/var/mobile/agh"]


def make_daemon_args_file(prefix: str) -> str:
    """The daemon.args file shipped next to the supervisor: the
    single home of the daemon's arguments. The supervisor reads it
    at every launch, so arguments can be changed on the device
    (edit the file, restart the daemon) without rebuilding the
    package -- which is why the builder has no --daemon-args
    option anymore."""
    args = "\n".join(default_daemon_args(prefix))
    return f"""# AdGuard Home daemon arguments, one per line.
# Read by adguard_serv.py at every launch: edit this file and
# restart the daemon to change them. Blank lines and lines
# starting with # are ignored.
# If this file is missing or empty, the supervisor falls back
# to the defaults shown below.
{args}
"""

def make_postinst(prefix: str, pkg_id: str) -> str:
    shebang = "#!/var/jb/bin/bash" if prefix else "#!/bin/bash"
    plist = f"{prefix}/Library/LaunchDaemons/{pkg_id}.plist"
    return f"""{shebang}
mkdir -p {prefix}/var/mobile/agh 2>/dev/null
echo Killing AdGuardHome...
killall -9 AdGuardHome
echo old AdGuardHome killed.
echo Starting AdGuardHome daemon...
chown root:wheel {plist}
launchctl bootstrap system {plist}
echo AdGuardHome Service Started!
"""

def make_prerm(prefix: str, pkg_id: str) -> str:
    shebang = "#!/var/jb/bin/bash" if prefix else "#!/bin/bash"
    plist = f"{prefix}/Library/LaunchDaemons/{pkg_id}.plist"
    return f"""{shebang}
echo Stopping AdGuardHome daemon...
launchctl unload {plist}
killall -9 AdGuardHome
echo AdGuardHome daemon stopped.
"""

def make_supervisor(prefix: str) -> str:
    """The launchd-facing entry point shipped in the package.

    A Go daemon spawned directly by launchd lands in the daemon
    jetsam band, whose per-process limit in Dopamine's user domain
    is 6 MB -- AdGuard Home was killed about once a minute
    (JETSAM_REASON_MEMORY_PERPROCESSLIMIT, launchctl runs climbing).
    Spawning it through a shell from this small supervisor escapes
    that band (verified on device: runs = 1, never exited).

    The daemon's arguments are not baked in: the supervisor reads
    them from daemon.args next to itself at every launch, falling
    back to the built-in defaults when the file is missing or
    empty. The command is passed as one pre-quoted string on
    purpose: with shell=True and a list, Python hands only the
    first element to the shell as the command and the rest become
    the shell's positional parameters, silently dropping the
    daemon's flags (also verified on device)."""
    zsh = prefix + "/bin/zsh"
    return f"""#!{prefix}/usr/bin/python3
# Launch AdGuard Home through zsh: a direct launchd spawn lands in
# the 6 MB daemon jetsam band and is killed within a minute, while
# the shell-mediated spawn is not (see make_supervisor in the
# builder that generated this file).
#
# The daemon's arguments live in daemon.args, in this same
# directory: one argument per line, read at every launch. Edit
# that file and restart the daemon to change them.
import os
import shlex
import signal
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BINARY = os.path.join(HERE, "bin", "AdGuardHome")
ARGS_FILE = os.path.join(HERE, "daemon.args")
PREFIX = os.path.dirname(os.path.dirname(HERE))
DEFAULT_ARGS = ["--no-check-update", "-w",
                PREFIX + "/var/mobile/agh"]


def load_args():
    # One argument per line; blank lines and lines starting
    # with # are ignored. A line is one argument even when it
    # contains spaces.
    try:
        with open(ARGS_FILE) as f:
            text = f.read()
    except Exception:
        return list(DEFAULT_ARGS)
    args = []
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            args.append(line)
    return args if args else list(DEFAULT_ARGS)


proc = subprocess.Popen(shlex.join([BINARY] + load_args()),
                        shell=True, executable={zsh!r})


def _forward(signum, frame):
    try:
        os.killpg(os.getpgid(proc.pid), signum)
    except Exception:
        pass


signal.signal(signal.SIGTERM, _forward)
signal.signal(signal.SIGINT, _forward)
sys.exit(proc.wait())
"""


def make_plist(prefix: str, pkg_id: str) -> dict:
    workdir = prefix + "/var/mobile/agh"
    return {
        "Label": pkg_id,
        # Via the Python supervisor, not the binary directly: see
        # make_supervisor for the jetsam band this escapes.
        "ProgramArguments": [prefix + "/usr/bin/python3",
                             prefix + "/opt/ADG/adguard_serv.py"],
        "RunAtLoad": True,
        "KeepAlive": True,
        "StandardOutPath": workdir + "/daemon.log",
        "StandardErrorPath": workdir + "/daemon.log",
        # Go processes inflate their jetsam footprint on iOS: freed
        # heap pages stay counted (MADV_FREE) unless the runtime is
        # told to really release them, and on Dopamine the daemon
        # runs in the user domain with a low per-process limit -- the
        # result was a jetsam kill every minute or so (23 restarts,
        # JETSAM_REASON_MEMORY_PERPROCESSLIMIT, 2026-12-08).
        # madvdontneed makes the runtime return pages for real, and
        # GOMEMLIMIT keeps the heap from growing into the limit.
        "EnvironmentVariables": {
            "GODEBUG": "madvdontneed=1",
            "GOMEMLIMIT": "256MiB",
        },
        # Ask launchd for a roomier per-process limit as well
        # (megabytes; ignored where unsupported).
        "JetsamProperties": {"JetsamMemoryLimit": 1024},
    }

def make_control(prefix: str, arch: str, pkg_id: str, pkg_name: str,
                 version: str) -> str:
    return f"""Package: {pkg_id}
Name: {pkg_name}
Description: Network-wide ads & trackers blocking DNS server
Section: Utilities
Architecture: {arch}
Author: CrossDarkrix <crossdark1111@boxfi.uk>
Homepage: https://crossdarkrix.f5.si/
Depiction: https://crossdarkrix.f5.si/guard.png
Maintainer: CrossDarkrix <crossdark1111@boxfi.uk>
Icon: file://{prefix}/opt/ADG/com.crossdarkrix.adguard.png
Version: {version}
Depends: python3, zsh, network-cmds
"""

# ------------------------------------------------------------- mach-o patch --

def patch_macho(data: bytes) -> bytes:
    """Retarget a darwin/arm64 Go binary to jailbroken iOS:
    LC_BUILD_VERSION platform macOS(1) -> iOS(2), and the
    CoreFoundation / Security framework paths to their iOS forms."""
    data = bytearray(data)
    ncmds = struct.unpack("<I", data[16:20])[0]
    off = 32
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack("<II", data[off:off + 8])
        if cmd == 0x32:  # LC_BUILD_VERSION
            struct.pack_into("<I", data, off + 8, 2)
        off += cmdsize
    for old, new in [
        (b"/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation",
         b"/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"),
        (b"/System/Library/Frameworks/Security.framework/Versions/A/Security",
         b"/System/Library/Frameworks/Security.framework/Security"),
    ]:
        idx = data.find(old)
        if idx >= 0:
            data[idx:idx + len(old)] = new + b"\x00" * (len(old) - len(new))
    return bytes(data)


def resign_adhoc(data: bytes) -> bytes:
    """Refresh the ad-hoc CodeDirectory page hashes in place.

    patch_macho edits bytes the existing signature covers, so without
    this step the hashes no longer match and iOS kills the daemon --
    the original package was re-signed with ldid after patching for
    exactly this reason. The blob layout (offsets, sizes, flags) is
    left untouched; only the per-page hashes are recomputed, which is
    the part of ldid -S that matters here."""
    data = bytearray(data)
    ncmds = struct.unpack("<I", data[16:20])[0]
    off = 32
    sig = None
    for _ in range(ncmds):
        cmd, size = struct.unpack("<II", data[off:off + 8])
        if cmd == 0x1d:  # LC_CODE_SIGNATURE
            sig = struct.unpack("<II", data[off + 8:off + 16])
        off += size
    if not sig:
        return bytes(data)
    doff = sig[0]
    if struct.unpack(">I", data[doff:doff + 4])[0] != 0xfade0cc0:
        return bytes(data)
    count = struct.unpack(">I", data[doff + 8:doff + 12])[0]
    algos = {1: "sha1", 2: "sha256", 3: "sha256", 4: "sha384"}
    for i in range(count):
        typ, boff = struct.unpack(">II", data[doff + 12 + i * 8:doff + 20 + i * 8])
        if typ not in (0x0, 0x1000):  # primary / alternate CodeDirectory
            continue
        cd = doff + boff
        if struct.unpack(">I", data[cd:cd + 4])[0] != 0xfade0c02:
            continue
        hoff = struct.unpack(">I", data[cd + 16:cd + 20])[0]
        ncode = struct.unpack(">I", data[cd + 28:cd + 32])[0]
        climit = struct.unpack(">I", data[cd + 32:cd + 36])[0]
        hsize, htype, plog = data[cd + 36], data[cd + 37], data[cd + 39]
        if htype not in algos:
            continue
        for j in range(ncode):
            page = bytes(data[j << plog:min((j + 1) << plog, climit)])
            digest = hashlib.new(algos[htype], page).digest()[:hsize]
            data[cd + hoff + j * hsize:cd + hoff + (j + 1) * hsize] = digest
    return bytes(data)

# -------------------------------------------------------------------- deb --

def _tar_xz(entries) -> bytes:
    """entries: (name, data|None for dirs, mode, uid, gid, uname, gname).
    xz, like dpkg-deb's default; the format embeds no timestamp and all
    TarInfo mtimes are 0, so the output is reproducible."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:xz", preset=6) as tf:
        _fill_tar(tf, entries)
    return raw.getvalue()

def _tar_gz(entries) -> bytes:
    """gzip fallback for Python builds without the lzma module."""
    raw = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w") as tf:
            _fill_tar(tf, entries)
    return raw.getvalue()

def _fill_tar(tf, entries) -> None:
    for name, data, mode, uid, gid, uname, gname in entries:
        info = tarfile.TarInfo(name)
        info.mode = mode
        info.uid, info.gid = uid, gid
        info.uname, info.gname = uname, gname
        info.mtime = 0
        if data is None:
            info.type = tarfile.DIRTYPE
            tf.addfile(info)
        else:
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))

def _tar_auto(entries):
    """(bytes, "xz"|"gz") -- xz when the lzma module is available."""
    try:
        return _tar_xz(entries), "xz"
    except Exception:
        return _tar_gz(entries), "gz"

def _ar_member(name: str, data: bytes) -> bytes:
    header = "{:<16}{:<12}{:<6}{:<6}{:<8}{:<10}`\n".format(
        name + "/", 0, 0, 0, "100644", len(data)).encode()
    out = header + data
    if len(data) % 2:
        out += b"\n"
    return out

def build_deb(binary: bytes, icon: bytes, version: str, *,
              prefix: str = "/var/jb", arch: str = "iphoneos-arm64",
              pkg_id: str = "com.crossdarkrix.adguardhome",
              pkg_name: str = "AdGuardHome (rootless)") -> bytes:
    plist = plistlib.dumps(make_plist(prefix, pkg_id))
    supervisor = make_supervisor(prefix).encode()
    daemon_args_file = make_daemon_args_file(prefix).encode()
    control, cfmt = _tar_auto([
        ("./control", make_control(prefix, arch, pkg_id, pkg_name,
                                   version).encode(),
         0o644, 0, 0, "root", "root"),
        ("./postinst", make_postinst(prefix, pkg_id).encode(),
         0o755, 0, 0, "root", "root"),
        ("./prerm", make_prerm(prefix, pkg_id).encode(),
         0o755, 0, 0, "root", "root"),
    ])
    m = ("mobile", "mobile")
    entries = [("./", None, 0o755, 501, 501, *m)]
    # Directory chain for the prefix itself ("./var", "./var/jb" for
    # rootless; nothing extra for rootful).
    parts = [q for q in prefix.split("/") if q]
    for i in range(len(parts)):
        entries.append(("./" + "/".join(parts[:i + 1]), None,
                        0o755, 501, 501, *m))
    entries += [
        (f".{prefix}/Library", None, 0o755, 501, 501, *m),
        (f".{prefix}/Library/LaunchDaemons", None, 0o755, 501, 501, *m),
        (f".{prefix}/Library/LaunchDaemons/{pkg_id}.plist",
         plist, 0o644, 501, 501, *m),
        (f".{prefix}/opt", None, 0o755, 501, 501, *m),
        (f".{prefix}/opt/ADG", None, 0o755, 501, 501, *m),
        (f".{prefix}/opt/ADG/bin", None, 0o755, 501, 501, *m),
        (f".{prefix}/opt/ADG/bin/AdGuardHome", binary, 0o755, 501, 501, *m),
        (f".{prefix}/opt/ADG/adguard_serv.py", supervisor,
         0o755, 501, 501, *m),
        (f".{prefix}/opt/ADG/daemon.args", daemon_args_file,
         0o644, 501, 501, *m),
        (f".{prefix}/opt/ADG/com.crossdarkrix.adguard.png", icon,
         0o644, 501, 501, *m),
    ]
    data, dfmt = _tar_auto(entries)
    return (b"!<arch>\n"
            + _ar_member("debian-binary", b"2.0\n")
            + _ar_member("control.tar." + cfmt, control)
            + _ar_member("data.tar." + dfmt, data))

# ---------------------------------------------------------------- network --

def _opener():
    # Use the environment proxy as-is. Measured on this VM: GitHub's
    # API/Atom answer on the default :3128 proxy and die on :3130, so
    # the rewrite that used to live here made every tag check fail.
    # (git subprocesses keep their own rewrite in _proxy_env below,
    # based on a separate observed git-only failure.)
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or ""
    if proxy:
        return urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    return urllib.request.build_opener()

def _proxy_env():
    """Environment for network subprocesses (git clone/fetch): use the
    environment proxy as-is. The 3128 -> 3130 rewrite that used to live
    here now breaks git (2026-12-08: :3130 gives "Connection reset by
    peer" for github.com while the default :3128 works), the same
    reversal already applied to _opener above. On machines without
    these proxy vars set (e.g. the Mac) this is a no-op: the
    environment is returned unchanged."""
    return dict(os.environ)

def _fetch(url: str, timeout=40) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "agh-deb-auto"})
    with _opener().open(req, timeout=timeout) as r:
        return r.read()

def latest_tag() -> str:
    try:  # Atom feed first (no API quota)
        xml = _fetch(f"https://github.com/{REPO}/releases.atom").decode("utf-8", "replace")
        hit = re.search(r"releases/tag/([^\"<]+)", xml)
        if hit:
            return hit.group(1)
    except Exception:
        pass
    try:
        meta = json.loads(_fetch(f"https://api.github.com/repos/{REPO}/releases/latest"))
        return meta.get("tag_name", "")
    except Exception:
        return ""

def download(url: str) -> bytes:
    last = None
    for _ in range(3):
        try:
            return _fetch(url, timeout=600)
        except Exception as e:  # retry transient egress failures
            last = e
            time.sleep(10)
    raise last


def extract_binary(blob: bytes, fmt: str = None) -> bytes:
    """Pull the AdGuardHome executable out of a release archive
    (.zip as upstream ships for darwin, or .tar.gz). fmt forces the
    format ("zip"); with fmt=None the magic bytes decide."""
    if fmt == "zip" or (fmt is None and blob[:2] == b"PK"):
        with zipfile.ZipFile(io.BytesIO(blob)) as zf:
            name = next(n for n in zf.namelist()
                        if os.path.basename(n) == "AdGuardHome"
                        and not n.endswith("/"))
            return zf.read(name)
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tf:
        member = next(m for m in tf.getmembers()
                      if os.path.basename(m.name) == "AdGuardHome" and m.isfile())
        return tf.extractfile(member).read()


def find_go(explicit: str) -> str:
    if explicit:
        return explicit
    found = shutil.which("go")
    if found:
        return found
    for cand in ("/usr/local/go/bin/go", "/opt/homebrew/bin/go", "~/go/bin/go", "/usr/local/bin/go"):
        path = os.path.expanduser(cand)
        if os.path.exists(path):
            return path
    return ""

def _ensure_git() -> bool:
    """Make sure a git command exists, installing it with apt on a
    jailbroken iOS host when it does not (the same pattern as npm
    and ldid). True when git is usable afterwards."""
    if shutil.which("git"):
        return True
    if not _looks_like_ios_host():
        return False
    print("iOS host: git not found; installing it with apt",
          file=sys.stderr)
    if _apt_install(["git"]) == 0 and shutil.which("git"):
        print("iOS host: git installed", file=sys.stderr)
        return True
    print("iOS host: git install failed", file=sys.stderr)
    return False


def _zip_clone(dest_abs: str) -> bool:
    """git-less clone substitute (the twfb/GitClone approach):
    download the repo's branch archive from GitHub and unpack it
    into dest_abs, stripping the archive's top folder. The result
    has no .git history, so tag resolution falls back to the
    CHANGELOG and the commit time to the build time -- both of
    which the builder already handles."""
    url = f"https://github.com/{REPO}/archive/refs/heads/master.zip"
    print(f"clean build: downloading {url}", file=sys.stderr)
    try:
        blob = _fetch(url, timeout=900)
        zf = zipfile.ZipFile(io.BytesIO(blob))
        names = zf.namelist()
        if not names:
            return False
        top = names[0].split("/")[0] + "/"
        os.makedirs(dest_abs, exist_ok=True)
        for info in zf.infolist():
            if not info.filename.startswith(top):
                continue
            rel = info.filename[len(top):]
            if not rel or rel.startswith("../") or \
                    os.path.isabs(rel):
                continue
            target = os.path.join(dest_abs, rel)
            if info.is_dir():
                os.makedirs(target, exist_ok=True)
                continue
            parent = os.path.dirname(target)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with zf.open(info) as f_in, open(target, "wb") as f_out:
                shutil.copyfileobj(f_in, f_out)
            mode = (info.external_attr >> 16) & 0o777
            if mode:
                os.chmod(target, mode)
        return os.path.exists(os.path.join(dest_abs, "go.mod"))
    except Exception as e:
        print(f"clean build: source archive download failed: {e}",
              file=sys.stderr)
        return False


def fresh_clone(dest: str):
    """Wipe dest and freshly clone the upstream repo into it: the
    build.sh flow (rm -rf ADG_HOME && git clone ...) as a built-in
    step. Returns "" on success, "unsafe" when dest does not look
    like a disposable clone dir, "fetch" when the clone fails.
    Only a missing dir, an empty dir, or a dir holding a .git is
    wiped; anything else is refused, so a mistyped path cannot take
    unrelated files with it. An existing dir is emptied rather than
    removed, so dest may be the current directory itself."""
    dest_abs = os.path.abspath(os.path.expanduser(dest))
    if dest_abs in (os.path.abspath(os.sep),
                     os.path.expanduser("~")):
        return "unsafe"
    if os.path.isdir(dest_abs):
        entries = os.listdir(dest_abs)
        if entries and ".git" not in entries:
            return "unsafe"
        for name in entries:
            p = os.path.join(dest_abs, name)
            if os.path.isdir(p) and not os.path.islink(p):
                shutil.rmtree(p)
            else:
                os.unlink(p)
    elif os.path.exists(dest_abs):
        return "unsafe"
    else:
        parent = os.path.dirname(dest_abs)
        if parent:
            os.makedirs(parent, exist_ok=True)
    if _ensure_git():
        print(f"clean build: cloning https://github.com/{REPO} "
              f"into {dest_abs}", file=sys.stderr)
        r = subprocess.run(["git", "clone",
                            f"https://github.com/{REPO}", dest_abs],
                           env=_proxy_env())
        if r.returncode == 0 and os.path.isdir(
                os.path.join(dest_abs, ".git")):
            return ""
        return "fetch"
    print("clean build: no git available; downloading the source "
          "archive instead", file=sys.stderr)
    return "" if _zip_clone(dest_abs) else "fetch"


def git_tag(src: str):
    """(tag, detail): the newest release tag for a source tree. Tries
    git describe first, then the CHANGELOG's newest released heading
    (a downloaded source archive has no .git to describe). detail
    carries the git error so failures can be told apart."""
    detail = ""
    try:
        r = subprocess.run(["git", "-C", src, "describe", "--tags",
                            "--abbrev=0"], capture_output=True, text=True,
                           timeout=30)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip(), ""
        detail = r.stderr.strip()
        r = subprocess.run(["git", "-C", src, "describe", "--tags"],
                           capture_output=True, text=True, timeout=30)
        if r.returncode == 0 and r.stdout.strip():
            return re.sub(r"-\d+-g[0-9a-f]+$", "", r.stdout.strip()), ""
        if r.stderr.strip():
            detail = r.stderr.strip()
    except Exception as e:
        detail = str(e)
    try:
        text = open(os.path.join(src, "CHANGELOG.md")).read()
        text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
        hit = re.search(r"^## \[(v\d+\.\d+\.\d+)\]", text, re.M)
        if hit:
            return hit.group(1), ""
    except Exception:
        pass
    return "", detail

def _apply_patch_py(root: str, patch_text: str) -> bool:
    """Minimal unified-diff applier, for git-less hosts. Handles
    the shape the iOS patch uses: one or more files, hunks of
    context / '-' / '+' lines. Each hunk's old block must match the
    target file exactly -- at the stated position, or anywhere in
    the file (uniquely) when it has drifted. Anything else fails,
    so a patch that no longer fits fails loudly instead of
    applying halfway."""
    files = []
    cur = None
    hunk = None
    for line in patch_text.splitlines():
        if line.startswith("diff --git "):
            m = re.match(r"diff --git a/(.*) b/(.*)$", line)
            if not m:
                return False
            cur = (m.group(2), [])
            files.append(cur)
            hunk = None
        elif line.startswith("@@ ") and cur is not None:
            m = re.match(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@",
                         line)
            if not m:
                return False
            hunk = {"old_start": int(m.group(1)), "lines": []}
            cur[1].append(hunk)
        elif hunk is not None and line[:1] in (" ", "-", "+"):
            hunk["lines"].append(line)
        # '---' / '+++' / 'index' / '\ No newline' lines need no
        # handling for this patch shape.
    if not files:
        return False
    for rel, hunks in files:
        path = os.path.join(root, rel)
        try:
            with open(path, newline="") as f:
                text = f.read()
        except Exception:
            return False
        trailing = text.endswith("\n")
        lines = text.split("\n")
        if trailing:
            lines = lines[:-1]
        offset = 0
        for h in hunks:
            old_block = [l[1:] for l in h["lines"] if l[0] in " -"]
            new_block = [l[1:] for l in h["lines"] if l[0] in " +"]
            pos = h["old_start"] - 1 + offset
            if lines[pos:pos + len(old_block)] != old_block:
                hits = [i for i in
                        range(len(lines) - len(old_block) + 1)
                        if lines[i:i + len(old_block)] == old_block]
                if len(hits) != 1:
                    return False
                pos = hits[0]
            lines[pos:pos + len(old_block)] = new_block
            offset += len(new_block) - len(old_block)
        out = "\n".join(lines) + ("\n" if trailing else "")
        with open(path, "w", newline="") as f:
            f.write(out)
    return True


def ensure_patch(src: str, patch_path: str) -> bool:
    """Apply the iOS fixes to a source tree that does not have them
    yet (a fresh clone never does -- the fixes live only in the patch
    file). Trees already carrying them are left alone. Uses
    git apply when git is available; on a git-less host the patch
    is applied by the built-in minimal applier instead."""
    try:
        home_go = open(os.path.join(src, "internal", "home", "home.go")).read()
    except Exception:
        return False
    if "func executablePath()" in home_go:
        return True
    if not os.path.exists(patch_path):
        print("BUILD_ERROR: patch file not found: " + patch_path,
              file=sys.stderr)
        return False
    if shutil.which("git") or _ensure_git():
        ok = subprocess.run(["git", "apply", patch_path],
                            cwd=src).returncode == 0
    else:
        try:
            ok = _apply_patch_py(src, open(patch_path).read())
        except Exception:
            ok = False
    if not ok:
        print("BUILD_ERROR: iOS patch does not apply to this tree",
              file=sys.stderr)
        return False
    print("applied iOS patch: " + patch_path, file=sys.stderr)
    return True

_SPOOF_JS = r"""
// Injected into every node process of the frontend build on an iOS
// host (via NODE_OPTIONS=--require). Two jobs:
//  1. Report platform 'darwin' so npm / esbuild / rollup select the
//     darwin-arm64 pieces (their catalogs have no 'ios' entry).
//  2. Reroute spawns of node-shebang scripts (the node_modules/.bin
//     shims) through this node binary. From a shell the shims run
//     fine, but a node process spawning one on iOS gets ENOENT --
//     the kernel's shebang step (#!/usr/bin/env node) does not
//     resolve in that context. Spawning process.execPath with the
//     script as its argument skips the shebang entirely.
Object.defineProperty(process, 'platform', { value: 'darwin' });
try { const os = require('os'); os.platform = () => 'darwin'; }
catch (e) {}
// Polyfills: the iOS node is 18.x, whose V8 predates the ES2023/2024
// builtins the current frontend dependencies use (copy-webpack-plugin
// calls Array.prototype.toSorted, for one). Fill the gaps before any
// build code runs; every child process inherits this via NODE_OPTIONS.
try {
  const def = (obj, name, fn) => {
    if (typeof obj[name] !== 'function') {
      Object.defineProperty(obj, name,
        { value: fn, writable: true, configurable: true });
    }
  };
  def(Array.prototype, 'toSorted', function (cmp) {
    const a = Array.from(this); a.sort(cmp); return a;
  });
  def(Array.prototype, 'toReversed', function () {
    const a = Array.from(this); a.reverse(); return a;
  });
  def(Array.prototype, 'toSpliced', function (start, deleteCount) {
    const a = Array.from(this);
    if (arguments.length === 0) return a;
    if (arguments.length === 1) { a.splice(start); return a; }
    a.splice(start, deleteCount,
             ...Array.prototype.slice.call(arguments, 2));
    return a;
  });
  def(Array.prototype, 'with', function (index, value) {
    const a = Array.from(this);
    const i = index < 0 ? a.length + index : index;
    if (i < 0 || i >= a.length) {
      throw new RangeError('Invalid index: ' + index);
    }
    a[i] = value; return a;
  });
  def(Object, 'groupBy', function (items, cb) {
    const out = Object.create(null);
    let k = 0;
    for (const item of items) {
      const key = String(cb(item, k++));
      if (!out[key]) out[key] = [];
      out[key].push(item);
    }
    return out;
  });
  def(Map, 'groupBy', function (items, cb) {
    const out = new Map();
    let k = 0;
    for (const item of items) {
      const key = cb(item, k++);
      if (!out.has(key)) out.set(key, []);
      out.get(key).push(item);
    }
    return out;
  });
  if (typeof Promise.withResolvers !== 'function') {
    Promise.withResolvers = function () {
      let resolve, reject;
      const promise = new Promise((res, rej) => {
        resolve = res; reject = rej;
      });
      return { promise, resolve, reject };
    };
  }
} catch (e) {}
try {
  const cp = require('child_process');
  const fs = require('fs');
  const path = require('path');

  function resolveCmd(cmd, env) {
    if (cmd.indexOf('/') !== -1) return cmd;
    const PATH = (env && env.PATH) || process.env.PATH || '';
    for (const dir of PATH.split(path.delimiter)) {
      if (!dir) continue;
      const p = path.join(dir, cmd);
      try { fs.accessSync(p, fs.constants.X_OK); return p; }
      catch (e) {}
    }
    return null;
  }

  function isNodeScript(p) {
    try {
      const fd = fs.openSync(p, 'r');
      const buf = Buffer.alloc(64);
      const n = fs.readSync(fd, buf, 0, 64, 0);
      fs.closeSync(fd);
      return /^#!.*\b(node|nodejs)\b/.test(buf.toString('utf8', 0, n));
    } catch (e) { return false; }
  }

  function reroute(a) {
    const cmd = a[0];
    if (typeof cmd !== 'string') return a;
    let opts = {};
    if (Array.isArray(a[1])) {
      if (a[2] && typeof a[2] === 'object') opts = a[2];
    } else if (a[1] && typeof a[1] === 'object') {
      opts = a[1];
    }
    if (opts.shell) return a;
    const found = resolveCmd(cmd, opts.env);
    if (!found || !isNodeScript(found)) return a;
    if (Array.isArray(a[1])) {
      return [process.execPath, [found].concat(a[1])].concat(a.slice(2));
    }
    return [process.execPath, [found]].concat(a.slice(1));
  }

  const origSpawn = cp.spawn;
  cp.spawn = function () {
    return origSpawn.apply(this, reroute(Array.from(arguments)));
  };
  const origExecFile = cp.execFile;
  cp.execFile = function () {
    return origExecFile.apply(this, reroute(Array.from(arguments)));
  };
} catch (e) {}
// Cap parallelism at 1: at the minify stage the build fans out into
// parallel workers, and each worker makes V8 reserve a fresh
// CodeRange. iOS refuses once a few of those reservations pile up
// ("Fatal process OOM in Failed to reserve virtual memory for
// CodeRange", exit 133). Serial is slow but finishes -- verified on
// an iPhone 8 Plus.
try {
  const os = require('os');
  const c = os.cpus();
  if (Array.isArray(c) && c.length > 1) os.cpus = () => c.slice(0, 1);
  if (typeof os.availableParallelism === 'function') {
    os.availableParallelism = () => 1;
  }
} catch (e) {}
"""


_ios_host_cache = None


def _host_is_ios() -> bool:
    """True when running on a jailbroken iOS device (cached)."""
    global _ios_host_cache
    if _ios_host_cache is None:
        _ios_host_cache = _node_platform() == "ios"
    return _ios_host_cache


def _node_platform() -> str:
    """What the node on PATH reports as process.platform ('' if node
    cannot be run). Used to detect an iOS host: a node built for
    jailbroken iOS reports 'ios', which the frontend toolchain does
    not know."""
    try:
        r = subprocess.run(["node", "-p", "process.platform"],
                           capture_output=True, text=True, timeout=15)
        return r.stdout.strip()
    except Exception:
        return ""


_NODE_FIX_API = ("https://api.github.com/repos/CrossDarkrix/"
                 "nodejs-ios-fix/releases/tags/0.0.1")


def _looks_like_ios_host() -> bool:
    """Jailbroken-iOS heuristic that works without node: a darwin
    Python with the rootless prefix present. (_host_is_ios asks node
    itself, which is exactly what is missing in the case this is
    for.)"""
    return sys.platform == "darwin" and os.path.isdir("/var/jb")


def _root_run(cmd, env=None):
    """Run cmd with root privileges: directly when the builder
    already runs as root, else through `sudo -n`. Returns the exit
    code, or None when no route to root is available."""
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return subprocess.run(cmd, env=env).returncode
    if shutil.which("sudo"):
        return subprocess.run(["sudo", "-n"] + cmd,
                              env=env).returncode
    return None


def _apt_install(packages):
    """Install Debian packages with apt, non-interactively, as
    root directly or via `sudo -n`. Returns the apt exit code, or
    None when no route to root is available."""
    env = dict(os.environ)
    env["DEBIAN_FRONTEND"] = "noninteractive"
    return _root_run(["apt-get", "install", "-y"] + list(packages),
                     env=env)


def _ensure_ios_node() -> bool:
    """Install Node.js (and npm) when they are missing on a
    jailbroken iOS host, so a frontend build can proceed.

    Two steps, in this order:
      1. node itself comes from the fixed package,
         CrossDarkrix/nodejs-ios-fix -- the stock nodejs-ios
         package cannot start under zsh (its launcher passes the
         V8 flags as a single argument). The fixed package ships
         node only, no npm.
      2. npm is then installed with apt. The order matters: the
         apt npm package only installs once nodejs is already
         present, so apt cannot be the first step.
    Installing needs root (see _root_run); when no route to root
    is available, the downloaded .deb is left in place and the
    manual commands are printed. On non-iOS hosts a missing node
    stays a plain build error, as before."""
    global _ios_host_cache
    if shutil.which("node") and shutil.which("npm"):
        return True
    if not _looks_like_ios_host():
        return False
    if shutil.which("node") is None:
        print("iOS host: node not found; fetching the fixed "
              "Node.js package (nodejs-ios-fix)", file=sys.stderr)
        try:
            rel = json.loads(_fetch(_NODE_FIX_API).decode())
        except Exception as e:
            print("iOS host: nodejs-ios-fix release lookup "
                  f"failed: {e}", file=sys.stderr)
            return False
        asset = None
        for a in rel.get("assets", []):
            name = a.get("name", "")
            if name.endswith(".deb") and "arm64" in name:
                asset = a
                break
        if asset is None:
            print("iOS host: no .deb asset in the nodejs-ios-fix "
                  "release", file=sys.stderr)
            return False
        print(f"iOS host: downloading {asset['name']} "
              f"({asset.get('size', 0)} bytes)", file=sys.stderr)
        try:
            blob = download(asset["browser_download_url"])
        except Exception as e:
            print(f"iOS host: Node.js package download failed: {e}",
                  file=sys.stderr)
            return False
        fd, deb_path = tempfile.mkstemp(prefix="agh-node-",
                                        suffix=".deb")
        with os.fdopen(fd, "wb") as f:
            f.write(blob)
        rc = _root_run(["dpkg", "-i", deb_path])
        if rc is None:
            print("iOS host: installing needs root; install the "
                  "downloaded package by hand: "
                  f"sudo dpkg -i {deb_path}", file=sys.stderr)
            return False
        if rc != 0:
            print("iOS host: dpkg install failed; the package is "
                  f"kept at {deb_path} -- if dpkg reports missing "
                  "dependencies, `sudo apt-get install -f` "
                  "resolves them", file=sys.stderr)
            return False
        os.unlink(deb_path)
        _ios_host_cache = None  # node exists now; re-detect host
        print(f"iOS host: Node.js installed ({asset['name']})",
              file=sys.stderr)
    if shutil.which("npm") is None:
        print("iOS host: npm not found; installing it with apt "
              "(nodejs is present now, so apt can)", file=sys.stderr)
        rc = _apt_install(["npm"])
        if rc is None:
            print("iOS host: installing npm needs root; run by "
                  "hand: sudo apt-get install -y npm",
                  file=sys.stderr)
            return False
        if rc != 0:
            print("iOS host: apt install of npm failed; try "
                  "`sudo apt-get update` first, then "
                  "`sudo apt-get install -y npm`", file=sys.stderr)
            return False
    if shutil.which("node") and shutil.which("npm"):
        return True
    print("iOS host: node/npm still not on PATH after install",
          file=sys.stderr)
    return False


def _patch_node_modules_binaries(root: str) -> int:
    """Retarget every thin arm64 Mach-O under a node_modules tree to
    iOS (same patch_macho + resign_adhoc treatment as the AGH binary
    itself). After a platform-spoofed npm ci, the tree holds darwin
    builds of the native pieces (esbuild's Go binary, rollup's .node,
    ...); they only run on iOS once their platform byte and framework
    paths are rewritten. Returns how many files were changed."""
    changed = 0
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            path = os.path.join(dirpath, name)
            if os.path.islink(path):
                continue
            try:
                with open(path, "rb") as f:
                    head = f.read(8)
                if len(head) < 8:
                    continue
                magic, cputype = struct.unpack("<II", head)
                if magic != 0xFEEDFACF or cputype != 0x0100000C:
                    continue
                with open(path, "rb") as f:
                    data = f.read()
                patched = resign_adhoc(patch_macho(data))
                if patched != data:
                    mode = os.stat(path).st_mode
                    with open(path, "wb") as f:
                        f.write(patched)
                    os.chmod(path, mode)
                    changed += 1
            except OSError:
                continue
    return changed


def _run_build_prod(src: str, env) -> bool:
    """Execute client_v2's build-prod script on an iOS host, without
    going through `npm run`: npm's own spawn chain (npm -> sh ->
    cross-env -> webpack) dies silently on iOS before webpack prints
    anything, while the same steps run fine from a shell. The script
    text is honored: leading `cross-env` KEY=VAL assignments become
    environment variables, and a `webpack ...` command is invoked as
    `node node_modules/webpack/bin/webpack.js ...` -- the exact form
    verified to complete on device. Anything else falls back to
    running the script text through sh, as npm would."""
    # node resolves a relative script path against its own cwd, so
    # everything here must be absolute (`--src ADG_HOME` is relative).
    cv2 = os.path.abspath(os.path.join(src, "client_v2"))
    script = ""
    try:
        with open(os.path.join(cv2, "package.json")) as f:
            script = json.load(f).get("scripts", {}).get("build-prod", "")
    except Exception:
        pass
    tokens = shlex.split(script) if script else []
    extra_env = {}
    if tokens and tokens[0] == "cross-env":
        tokens = tokens[1:]
        while tokens and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[0]):
            key, val = tokens.pop(0).split("=", 1)
            extra_env[key] = val
    if tokens and tokens[0] == "webpack":
        target = os.path.join(cv2, "node_modules", "webpack", "bin",
                              "webpack.js")
        if os.path.exists(target):
            run_env = dict(env)
            run_env.update(extra_env)
            return subprocess.run(["node", target] + tokens[1:],
                                  cwd=cv2, env=run_env).returncode == 0
    if script:
        return subprocess.run(["sh", "-c", script],
                              cwd=cv2, env=env).returncode == 0
    return False


def build_frontend(src: str) -> bool:
    """npm ci + build-prod for client_v2. On a normal host this is the
    plain upstream flow. On iOS (node reports platform 'ios') three
    adaptations are needed, because the frontend's native dependencies
    only ship per-platform binaries for desktop OSes:
      1. node is told process.platform is 'darwin' (a --require spoof
         injected through NODE_OPTIONS, inherited by every child
         process), so npm, esbuild and rollup all select the
         darwin-arm64 pieces;
      2. npm ci runs with --ignore-scripts, because esbuild's install
         script validates its binary by executing it -- before it is
         patched for iOS, that execution cannot succeed;
      3. after the install, every darwin Mach-O in node_modules is
         retargeted to iOS with the same patcher the AGH binary gets;
      4. the same injected script also reroutes spawns of the
         node_modules/.bin shims through the node binary itself,
         because spawning a #!/usr/bin/env node script from a node
         process fails with ENOENT on iOS (it works from a shell);
      5. it polyfills the ES2023/2024 builtins the current
         dependencies use but Node 18's V8 lacks (Array.prototype.
         toSorted and friends, Object/Map.groupBy, Promise.
         withResolvers); and
      6. it caps the parallelism the toolchain can see at 1, because
         parallel minify workers each make V8 reserve a CodeRange
         and iOS refuses the pile-up (fatal OOM, exit 133); and
      7. build-prod is executed without `npm run` (see
         _run_build_prod): npm's spawn chain dies silently on iOS.
    When node/npm are missing entirely, an iOS host first tries to
    install the fixed Node.js package (see _ensure_ios_node).
    """
    if shutil.which("node") is None or shutil.which("npm") is None:
        if not _ensure_ios_node():
            return False
    prefix = ["npm", "--prefix", "client_v2"]
    if _node_platform() != "ios":
        for cmd in (prefix + ["--quiet", "--no-progress", "ci"],
                    prefix + ["run", "build-prod"]):
            if subprocess.run(cmd, cwd=src).returncode != 0:
                return False
        return True
    spoof = os.path.join(tempfile.gettempdir(), "agh-spoof-darwin.js")
    with open(spoof, "w") as f:
        f.write(_SPOOF_JS)
    env = dict(os.environ)
    env["NODE_OPTIONS"] = (env.get("NODE_OPTIONS", "")
                           + " --require " + spoof).strip()
    # The spoof file is kept (not deleted) so a failed step can be
    # reproduced by hand with the same NODE_OPTIONS.
    print(f"iOS host: spoof file: {spoof}", file=sys.stderr)
    if subprocess.run(prefix + ["--quiet", "--no-progress", "ci",
                                "--ignore-scripts"],
                      cwd=src, env=env).returncode != 0:
        return False
    n = _patch_node_modules_binaries(
        os.path.join(src, "client_v2", "node_modules"))
    print(f"iOS host: retargeted {n} native binary(ies) in "
          "node_modules", file=sys.stderr)
    if not _run_build_prod(src, env):
        return False
    return True


def _go_version_of(go_path: str):
    """(major, minor, patch) of a go binary, or None if unusable."""
    try:
        r = subprocess.run([go_path, "version"], capture_output=True,
                           text=True, timeout=30)
    except Exception:
        return None
    m = re.search(r"go version go(\d+)\.(\d+)(?:\.(\d+))?", r.stdout or "")
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))


def _required_go_version(src: str):
    """The Go version src/go.mod demands: (tuple, "X.Y.Z") or None.
    A toolchain directive wins over the go directive."""
    try:
        with open(os.path.join(src, "go.mod")) as f:
            text = f.read()
    except Exception:
        return None
    m = re.search(r"^toolchain\s+go(\d+)\.(\d+)\.(\d+)", text, re.M)
    if not m:
        m = re.search(r"^go\s+(\d+)\.(\d+)(?:\.(\d+))?", text, re.M)
    if not m:
        return None
    ver = (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))
    return ver, "%d.%d.%d" % ver


def _ensure_ios_ldid() -> None:
    """Best-effort: when a fresh-from-zero iOS host has no ldid
    yet, install it with apt -- together with libplist3, which
    ldid needs. _ensure_ios_go gives patched toolchain binaries a
    fresh ldid signature when ldid is available; without it they
    get the in-place hash refresh only. Failure only warns: the
    build continues either way."""
    if shutil.which("ldid"):
        return
    print("iOS host: ldid not found; installing libplist3 + ldid "
          "with apt", file=sys.stderr)
    if _apt_install(["libplist3", "ldid"]) == 0 and \
            shutil.which("ldid"):
        print("iOS host: ldid installed", file=sys.stderr)
    else:
        print("iOS host: ldid unavailable; toolchain binaries get "
              "the in-place hash refresh only", file=sys.stderr)


def _ensure_ios_go(src: str, go_path: str):
    """On an iOS host, make sure a usable Go toolchain exists.

    The go command found on a jailbroken device is often too old for
    the source tree's go.mod, and toolchain auto-download can never
    fix that (no toolchain builds are published for ios/arm64). When
    the selected toolchain is missing or too old, download the
    official darwin/arm64 distribution of the required version,
    retarget its binaries to iOS with the same Mach-O treatment the
    app binary gets, and cache the tree at HERE/go-tc/go<X.Y.Z>/ so
    a fresh environment costs one download, once. Returns the go
    binary path to use, or None when provisioning failed."""
    req = _required_go_version(src)
    if req is None:
        return go_path
    req_ver, req_str = req
    cur = _go_version_of(go_path)
    if cur is not None and cur >= req_ver:
        return go_path
    cache = os.path.join(HERE, "go-tc", "go" + req_str)
    cached_go = os.path.join(cache, "go", "bin", "go")
    cached_ver = _go_version_of(cached_go)
    if cached_ver is not None and cached_ver >= req_ver:
        print(f"iOS host: using cached Go {req_str} toolchain",
              file=sys.stderr)
        return cached_go
    url = f"https://go.dev/dl/go{req_str}.darwin-arm64.tar.gz"
    print(f"iOS host: Go {req_str} required but "
          f"{'none found' if cur is None else 'only %d.%d.%d present' % cur}; "
          f"downloading {url}", file=sys.stderr)
    staging = None
    try:
        blob = _fetch(url, timeout=900)
        if len(blob) < 10_000_000:
            raise ValueError("download too small (%d bytes)" % len(blob))
        staging = tempfile.mkdtemp(prefix="agh-gotc-", dir=HERE)
        tar_path = os.path.join(staging, "go.tar.gz")
        with open(tar_path, "wb") as f:
            f.write(blob)
        with tarfile.open(tar_path) as tf:
            tf.extractall(staging)
        os.unlink(tar_path)
        tree = os.path.join(staging, "go")
        # The in-place hash refresh keeps the original CodeDirectory;
        # foreign binaries on device are proven with a fresh ldid
        # signature, so apply `ldid -S` too when ldid is available.
        # A fresh-from-zero device may not have it yet: try apt
        # first (best-effort; the hash refresh still applies).
        _ensure_ios_ldid()
        ldid = shutil.which("ldid")
        n = 0
        for root, _dirs, files in os.walk(tree):
            for name in files:
                path = os.path.join(root, name)
                try:
                    with open(path, "rb") as f:
                        data = f.read()
                except Exception:
                    continue
                if len(data) < 4 or \
                        struct.unpack("<I", data[0:4])[0] != 0xFEEDFACF:
                    continue
                patched = resign_adhoc(patch_macho(data))
                if patched != data:
                    with open(path, "wb") as f:
                        f.write(patched)
                    n += 1
                    if ldid:
                        subprocess.run([ldid, "-S", path],
                                       capture_output=True)
        if ldid:
            print("iOS host: re-signed toolchain binaries with ldid -S",
                  file=sys.stderr)
        print(f"iOS host: retargeted {n} toolchain binary(ies)",
              file=sys.stderr)
        if not os.path.exists(os.path.join(tree, "bin", "go")):
            raise ValueError("extracted tree has no bin/go")
        if os.path.exists(cache):
            shutil.rmtree(cache)
        os.makedirs(cache)
        os.rename(tree, os.path.join(cache, "go"))
        print(f"iOS host: Go {req_str} toolchain ready at {cached_go}",
              file=sys.stderr)
        return cached_go
    except Exception as e:
        print(f"iOS host: Go toolchain provisioning failed: {e}",
              file=sys.stderr)
        return None
    finally:
        if staging and os.path.exists(staging):
            shutil.rmtree(staging, ignore_errors=True)


def build_from_source(src: str, go_path: str, frontend: bool, tag: str):
    """Build the darwin/arm64 binary from an AdGuardHome source tree,
    following the recipe the shipped package was built with: npm
    client_v2 build (the embedded web UI), then the Go build with the
    version stamped via ldflags like scripts/make/go-build.sh does
    (without it the binary reports an empty version).
    Returns the binary bytes, or None on failure."""
    install_html = os.path.join(src, "build", "static", "install.html")
    if frontend or not os.path.exists(install_html):
        if not build_frontend(src):
            return None
    if _host_is_ios() or _looks_like_ios_host():
        # Also covers "no Go at all": _ensure_ios_go downloads the
        # required toolchain and patches it for iOS in that case.
        go_path = _ensure_ios_go(src, go_path)
        if go_path is None:
            return None
    committime = ""
    try:
        r = subprocess.run(["git", "-C", src, "log", "-1", "--pretty=%ct"],
                           capture_output=True, text=True, timeout=30)
        committime = r.stdout.strip()
    except Exception:
        pass
    if not committime:
        committime = str(int(time.time()))
    pkg = "github.com/AdguardTeam/AdGuardHome/internal/version"
    ldflags = (f"-X {pkg}.version={tag} -X {pkg}.channel=release "
               f"-X {pkg}.committime={committime}")
    fd, out_path = tempfile.mkstemp(prefix="agh-bin-")
    os.close(fd)
    # Keep the Go work directory on the same disk as this script:
    # /tmp can be a small tmpfs that a full build overflows.
    gotmp = tempfile.mkdtemp(prefix="agh-gotmp-", dir=HERE)
    env = dict(os.environ, CGO_ENABLED="0", GOOS="darwin", GOARCH="arm64",
               GOTMPDIR=gotmp, TMPDIR=gotmp)
    if _host_is_ios():
        # Toolchain downloads are not published for ios/arm64, so the
        # go command's auto-download ("downloading goX.Y (ios/arm64):
        # toolchain not available") can never succeed on device.
        # Always use the installed toolchain there.
        env["GOTOOLCHAIN"] = "local"
    # Pin GOROOT to the selected toolchain's own tree. A stray GOROOT
    # inherited from the environment (e.g. a distro Go 1.22 package
    # exporting its own root) silently redirects a newer toolchain to
    # the old tree's standard library: the version gate passes, then
    # the compile fails on every package newer than the old tree
    # (iter, crypto/hkdf, ...). Observed on device, 2026-12-08.
    _resolved_go = shutil.which(go_path) if not os.path.isabs(go_path) \
        else go_path
    if _resolved_go:
        env["GOROOT"] = os.path.dirname(os.path.dirname(
            os.path.realpath(_resolved_go)))
    try:
        r = subprocess.run([go_path, "build", "-trimpath", "-ldflags", ldflags,
                            "-o", out_path, "."], cwd=src, env=env)
        if r.returncode != 0:
            return None
        return open(out_path, "rb").read()
    finally:
        if os.path.exists(out_path):
            os.unlink(out_path)
        shutil.rmtree(gotmp, ignore_errors=True)

def prepare_update_tree(tree: str, tag: str, patch_path: str) -> str:
    """Move a dedicated clone to <tag> and re-apply the iOS patch.
    Returns "ok", "fetch" (the tag could not be obtained) or
    "patch" (the local fixes no longer apply to the new tag)."""
    if not os.path.exists(os.path.join(tree, ".git")):
        r = subprocess.run(["git", "clone", "--depth", "1", "--branch", tag,
                            f"https://github.com/{REPO}.git", tree],
                           env=_proxy_env())
        if r.returncode != 0:
            return "fetch"
    else:
        subprocess.run(["git", "-C", tree, "fetch", "--tags", "origin"],
                       capture_output=True, env=_proxy_env())
        if subprocess.run(["git", "-C", tree, "rev-parse", "--verify", tag],
                          capture_output=True).returncode != 0:
            subprocess.run(["git", "-C", tree, "fetch", "--depth", "1",
                            "origin", "tag", tag], capture_output=True,
                           env=_proxy_env())
        if subprocess.run(["git", "-C", tree, "checkout", "-f", tag],
                          capture_output=True).returncode != 0:
            return "fetch"
    # Never embed a previous tag's web UI in a new binary.
    shutil.rmtree(os.path.join(tree, "build", "static"), ignore_errors=True)
    if subprocess.run(["git", "-C", tree, "apply", "--check", patch_path],
                      capture_output=True).returncode != 0:
        return "patch"
    if subprocess.run(["git", "-C", tree, "apply", patch_path]).returncode != 0:
        return "patch"
    return "ok"

# -------------------------------------------------------------------- main --

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--src", help="AdGuardHome source tree to build from")
    ap.add_argument("--update-src", dest="update_src",
                    help="clone dir to move to the newest tag and build")
    ap.add_argument("--patch",
                    help="iOS fixes patch (default: ios-fixes.patch here)")
    ap.add_argument("--jailbreak", default="rootless",
                    metavar="LAYOUT[,LAYOUT,...]",
                    help="package layout(s): one layout name or a "
                         "comma-separated list of them (rootless, "
                         "roothide, rootful); several layouts are "
                         "assembled from the same binary in one run "
                         "(default: rootless)")
    ap.add_argument("--package-id", default="com.crossdarkrix.adguardhome",
                    help="deb Package id / daemon label")
    ap.add_argument("--package-name",
                    help="deb Name (default: AdGuardHome (<jailbreak>))")
    ap.add_argument("--icon",
                    help="PNG icon to embed (default: the built-in icon)")
    ap.add_argument("--clean-build", dest="clean_build",
                    nargs="?", const="build", default=None,
                    metavar="DIR",
                    help="wipe DIR, freshly clone the upstream repo "
                         "into it and build from source (the "
                         "build.sh flow: --src DIR --frontend "
                         "--force). Without DIR, a build/ folder in "
                         "the current directory is used; either way "
                         "the .deb lands in a dist/ folder in the "
                         "current directory")
    ap.add_argument("--dist", dest="dist", metavar="DIR",
                    help="folder the .deb is written to (default: "
                         "dist/ next to this script; in --clean-build "
                         "mode, dist/ in the current directory)")
    ap.add_argument("--go", dest="go_path", help="go binary (default: PATH)")
    ap.add_argument("--frontend", action="store_true",
                    help="with --src: rebuild the web UI even if present")
    ap.add_argument("--zip", dest="zip_path",
                    help="local release .zip to build from (with --tag)")
    ap.add_argument("--tarball")
    ap.add_argument("--tag")
    args = ap.parse_args()

    jailbreak_targets = []
    for name in args.jailbreak.split(","):
        name = name.strip()
        if name not in JAILBREAKS:
            print("BUILD_ERROR: --jailbreak layout must be one "
                  f"of {', '.join(sorted(JAILBREAKS))}: {name!r}",
                  file=sys.stderr)
            return 3
        if name not in jailbreak_targets:
            jailbreak_targets.append(name)
    if not jailbreak_targets:
        print("BUILD_ERROR: --jailbreak needs at least one layout",
              file=sys.stderr)
        return 3

    dist_dir = DIST
    if args.clean_build:
        if args.update_src:
            print("BUILD_ERROR: --clean-build cannot be combined "
                  "with --update-src", file=sys.stderr)
            return 3
        wipe = fresh_clone(args.clean_build)
        if wipe == "unsafe":
            print("BUILD_ERROR: --clean-build refuses to wipe "
                  f"{args.clean_build} (not an empty dir or a git "
                  "clone)", file=sys.stderr)
            return 3
        if wipe == "fetch":
            print("FETCH_FAILED")
            return 2
        # From here on it is exactly build.sh's invocation:
        # --src <dir> --frontend --force.
        args.src = args.clean_build
        args.frontend = True
        args.force = True
        # Clean-build is a workspace flow: the clone sits in
        # build/ (or DIR) and the package lands in dist/, both
        # relative to where the user is standing.
        dist_dir = os.path.join(os.getcwd(), "dist")
    if args.dist:
        dist_dir = args.dist

    tag = args.tag or ""
    if not tag and args.src and not args.update_src:
        tag, why = git_tag(args.src)
        if not tag:
            print("BUILD_ERROR: cannot determine tag from source tree"
                  + (f" ({why})" if why else ""), file=sys.stderr)
            print("hint: pass --tag vX.Y.Z, or point --src at a git clone",
                  file=sys.stderr)
            return 3
    if not tag:
        # A local archive alone does not say which version it is, so
        # resolve the version from upstream; --tag skips the network.
        tag = latest_tag()
        if not tag:
            if args.tarball or args.zip_path:
                print("hint: pass --tag vX.Y.Z to build without network",
                      file=sys.stderr)
            print("FETCH_FAILED")
            return 2

    last = ""
    if os.path.exists(STATE):
        last = open(STATE).read().strip()
    if not args.force and tag == last:
        print("NO_UPDATE")
        return 0

    binary = None
    if args.update_src:
        patch_path = args.patch or default_patch_path()
        prep = prepare_update_tree(args.update_src, tag, patch_path)
        if prep == "fetch":
            print("FETCH_FAILED")
            return 2
        if prep == "patch":
            print("BUILD_ERROR: ios-fixes.patch does not apply to " + tag,
                  file=sys.stderr)
            return 3
        go_path = find_go(args.go_path)
        if not go_path and not _looks_like_ios_host():
            print("BUILD_ERROR: go toolchain not found", file=sys.stderr)
            return 3
        binary = build_from_source(args.update_src, go_path, True, tag)
        if binary is None:
            print("BUILD_ERROR: source build", file=sys.stderr)
            return 3
    elif args.src:
        go_path = find_go(args.go_path)
        if not go_path and not _looks_like_ios_host():
            print("BUILD_ERROR: go toolchain not found", file=sys.stderr)
            return 3
        patch_path = args.patch or default_patch_path()
        if not ensure_patch(args.src, patch_path):
            return 3
        binary = build_from_source(args.src, go_path, args.frontend, tag)
        if binary is None:
            print("BUILD_ERROR: source build", file=sys.stderr)
            return 3
    elif args.zip_path:
        blob, fmt = open(args.zip_path, "rb").read(), "zip"
    elif args.tarball:
        blob, fmt = open(args.tarball, "rb").read(), None
    else:
        try:  # upstream ships the darwin builds as .zip (tar.gz is unix-only)
            blob = download(f"https://github.com/{REPO}/releases/download/"
                            f"{tag}/AdGuardHome_darwin_arm64.zip")
            fmt = "zip"
        except Exception:
            print("FETCH_FAILED")
            return 2

    if binary is None:
        try:
            binary = extract_binary(blob, fmt)
        except Exception:
            print("BUILD_ERROR: archive extract", file=sys.stderr)
            return 3

    if args.icon:
        try:
            icon = open(args.icon, "rb").read()
        except Exception:
            print("BUILD_ERROR: cannot read --icon file", file=sys.stderr)
            return 3
    else:
        icon = base64.b64decode(ICON_B64)

    version = "2." + tag.lstrip("v")
    patched = resign_adhoc(patch_macho(binary))

    # --jailbreak may name several layouts: one binary build can
    # emit all of their packages (rootless and roothide share the
    # same layout and differ only in the deb Architecture label,
    # and rootful only in its path prefix), so packaging is the
    # only repeated step.
    targets = jailbreak_targets

    os.makedirs(dist_dir, exist_ok=True)
    outs = []
    for jb in targets:
        prefix, arch = JAILBREAKS[jb]
        pkg_name = args.package_name or f"AdGuardHome ({jb})"
        deb = build_deb(patched, icon, version,
                        prefix=prefix, arch=arch, pkg_id=args.package_id,
                        pkg_name=pkg_name)
        out = os.path.join(dist_dir,
                           f"{args.package_id}_{version}_{arch}.deb")
        with open(out, "wb") as f:
            f.write(deb)
        outs.append(out)
    with open(STATE, "w") as f:
        f.write(tag)
    print(f"AGH {tag} -> package {version}")
    for out in outs:
        print(f"DEB_BUILT: {out}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
