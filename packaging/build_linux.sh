#!/usr/bin/env bash
# Builds StellarHub for Linux (x86_64) from a clean environment, in one go (4.0.0, phase 3):
#
#     bash packaging/build_linux.sh            the AppImage and the .deb
#     bash packaging/build_linux.sh appimage   the AppImage only (the update test's older version)
#
# Result, in dist/: StellarHub-<version>-x86_64.AppImage and stellarhub_<version>_amd64.deb, each with its .sha256.
# Built on Ubuntu 22.04 (glibc 2.35, decision D3; .github/workflows/build-posix.yml): what is built there runs on
# that and every newer distribution. Needs python3 (3.12+), squashfs-tools (mksquashfs), dpkg-deb, curl, and the
# system libraries Qt's xcb plugin and Chromium link to (the workflow installs them). Nothing is installed
# system-wide: the Python packages go into build/venv-linux, with the exact versions below.
#
#   STELLARHUB_SKIP_TESTS=1   do not run the test suite first (the workflow's update test, which builds a second copy)
#
# AppImage: the AppImage project's type-2 runtime (static: needs no libfuse2 on the user's system), pinned by its
# SHA-256, followed by a squashfs image of the AppDir (AppRun, the .desktop file, the icon, usr/lib/stellarhub).
# .deb: the program in /opt/stellarhub (with the marker .package = "deb" that tells StellarHub how it was installed),
# /usr/bin/stellarhub, the menu entry and icons, and the AppArmor profile that keeps Chromium's sandbox on where user
# namespaces are restricted (packaging/linux/apparmor-profile, postinst).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
WHAT="${1:-all}"

PINS=(pyinstaller==6.22.3 pyinstaller-hooks-contrib==2026.9 pywebview==6.2.1 psutil==7.2.2 pillow==12.3.0
      PySide6==6.12.1 QtPy==2.4.3)
RUNTIME_URL="https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64"
RUNTIME_SHA256="2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d"

PY="${PYTHON:-python3}"
VERSION="$("$PY" -c 'import re; print(re.search(r"VERSION = \"(.+)\"", open("stellarhub/__init__.py").read()).group(1))')"
echo "StellarHub $VERSION (Linux x86_64)"
mkdir -p build/logs dist

# 1. clean build environment (only what StellarHub needs, so only that ends up in the program)
if [ ! -x build/venv-linux/bin/python ]; then
    "$PY" -m venv build/venv-linux
fi
VPY="$ROOT/build/venv-linux/bin/python"
"$VPY" -m pip install --disable-pip-version-check -q --upgrade pip
"$VPY" -m pip install --disable-pip-version-check -q "${PINS[@]}"
"$VPY" -m pip freeze > build/logs/linux-pip-freeze.txt

# 2. tests first: never package a broken engine (the portable suite; Windows-only modules are skipped and counted)
if [ "${STELLARHUB_SKIP_TESTS:-}" != "1" ]; then
    echo "  tests..."
    "$VPY" -m unittest discover -s tests -t . < /dev/null > build/logs/linux-tests.log 2>&1 \
        || { tail -60 build/logs/linux-tests.log; echo "tests failed (build/logs/linux-tests.log)"; exit 1; }
    tail -3 build/logs/linux-tests.log
fi

# 3. icons, code statistics
"$VPY" packaging/make_posix_assets.py

# 4. the program (one folder: build/dist-linux/StellarHub)
echo "  pyinstaller..."
"$VPY" -m PyInstaller packaging/StellarHub-linux.spec --noconfirm --clean --log-level WARN \
    --distpath build/dist-linux --workpath build/work-linux
APP="$ROOT/build/dist-linux/StellarHub"
test -x "$APP/StellarHub"
WEP="$(cd "$APP" && find . -type f -name QtWebEngineProcess | head -1)"
test -n "$WEP" || { echo "QtWebEngineProcess is not in the build"; exit 1; }
WEP="${WEP#./}"
echo "  program: $(du -sh "$APP" | cut -f1), QtWebEngineProcess at $WEP"
ICONS="$ROOT/build/assets/linux"

sha() {  # "HASH  name" (upper case, as the Windows files) next to the file
    (cd "$(dirname "$1")" && printf '%s  %s\n' "$(sha256sum "$(basename "$1")" | cut -d' ' -f1 | tr a-f A-F)" \
        "$(basename "$1")" > "$(basename "$1").sha256")
}

# 5. the AppImage
RUNTIME=build/appimage-runtime-x86_64
if [ ! -f "$RUNTIME" ] || ! echo "$RUNTIME_SHA256  $RUNTIME" | sha256sum -c --status -; then
    curl -fsSL --retry 3 -o "$RUNTIME" "$RUNTIME_URL"
fi
echo "$RUNTIME_SHA256  $RUNTIME" | sha256sum -c --quiet - || { echo "The AppImage runtime does not match its pinned SHA-256"; exit 1; }
APPDIR=build/AppDir
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/lib" "$APPDIR/usr/share/applications" "$APPDIR/usr/share/icons/hicolor/256x256/apps"
cp -a "$APP" "$APPDIR/usr/lib/stellarhub"
install -m 0755 packaging/linux/AppRun "$APPDIR/AppRun"
install -m 0644 packaging/linux/stellarhub.desktop "$APPDIR/stellarhub.desktop"
install -m 0644 packaging/linux/stellarhub.desktop "$APPDIR/usr/share/applications/stellarhub.desktop"
install -m 0644 "$ICONS/stellarhub-256.png" "$APPDIR/stellarhub.png"
install -m 0644 "$ICONS/stellarhub-256.png" "$APPDIR/usr/share/icons/hicolor/256x256/apps/stellarhub.png"
ln -s stellarhub.png "$APPDIR/.DirIcon"
OUT_AI="dist/StellarHub-$VERSION-x86_64.AppImage"
rm -f build/stellarhub.squashfs "$OUT_AI"
mksquashfs "$APPDIR" build/stellarhub.squashfs -root-owned -noappend -comp zstd -Xcompression-level 19 -b 1M -quiet
cat "$RUNTIME" build/stellarhub.squashfs > "$OUT_AI"
chmod 0755 "$OUT_AI"
sha "$OUT_AI"
echo "  AppImage: $OUT_AI ($(du -h "$OUT_AI" | cut -f1))"

[ "$WHAT" = "appimage" ] && exit 0

# 6. the .deb
PKG=build/deb/stellarhub
rm -rf build/deb
mkdir -p "$PKG/DEBIAN" "$PKG/opt" "$PKG/usr/bin" "$PKG/usr/share/applications" "$PKG/usr/share/stellarhub/apparmor" \
    "$PKG/usr/share/doc/stellarhub"
cp -a "$APP" "$PKG/opt/stellarhub"
printf 'deb\n' > "$PKG/opt/stellarhub/.package"
ln -s /opt/stellarhub/StellarHub "$PKG/usr/bin/stellarhub"
install -m 0644 packaging/linux/stellarhub.desktop "$PKG/usr/share/applications/stellarhub.desktop"
for s in 16 24 32 48 64 128 256 512; do
    install -D -m 0644 "$ICONS/stellarhub-$s.png" "$PKG/usr/share/icons/hicolor/${s}x${s}/apps/stellarhub.png"
done
sed "s|@PROGRAMS@|/opt/stellarhub/{StellarHub,$WEP}|" packaging/linux/apparmor-profile \
    > "$PKG/usr/share/stellarhub/apparmor/stellarhub"
{
    echo "Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/"
    echo "Upstream-Name: StellarHub"
    echo "Source: https://github.com/estebanarosemena/StellarHub"
    echo
    echo "Files: *"
    echo "Copyright: Esteban Arosemena"
    echo "License: GPL-3.0-only"
    echo " The full text is in /usr/share/common-licenses/GPL-3. The program bundles Python, Qt (PySide6,"
    echo " LGPL-3.0) with QtWebEngine (Chromium) and pywebview, psutil and Pillow under their own licenses."
} > "$PKG/usr/share/doc/stellarhub/copyright"
install -m 0755 packaging/linux/postinst "$PKG/DEBIAN/postinst"
install -m 0755 packaging/linux/prerm "$PKG/DEBIAN/prerm"
SIZE="$(du -sk --exclude=DEBIAN "$PKG" | cut -f1)"
cat > "$PKG/DEBIAN/control" <<EOF
Package: stellarhub
Version: $VERSION
Architecture: amd64
Maintainer: Esteban Arosemena <69443735+estebanarosemena@users.noreply.github.com>
Installed-Size: $SIZE
Depends: libc6 (>= 2.35), libstdc++6 (>= 12), libgcc-s1, libgl1, libegl1, libopengl0, libxcb1, libwayland-client0, libwayland-cursor0, libwayland-egl1, libwayland-server0, libfontconfig1, libdbus-1-3, libxkbcommon0, libxkbcommon-x11-0, libx11-xcb1, libxcb-cursor0, libxcb-icccm4, libxcb-keysyms1, libxcb-image0, libxcb-render-util0, libxcb-shape0, libxcb-randr0, libxcb-xfixes0, libxcb-sync1, libxcb-xkb1, libxcb-xinerama0, libnss3, libnspr4, libxcomposite1, libxdamage1, libxrandr2, libxtst6, libxshmfence1, libxkbfile1, libgbm1, libdrm2, libasound2t64 | libasound2
Recommends: pkexec | policykit-1, libgl1-mesa-dri, libglx-mesa0
Section: utils
Priority: optional
Homepage: https://github.com/estebanarosemena/StellarHub
Description: PC hub: live monitor, storage checker, benchmark and device tester
 StellarHub shows what your computer is doing (processor, memory, disks, network,
 temperatures where the system reports them), finds what fills your disks, measures
 your processor, memory and disks, and tests keyboards, mice, gamepads, screens,
 speakers, cameras and microphones. It updates itself from its GitHub releases,
 checking each update's Ed25519 signature before installing it.
EOF
find "$PKG" -type d -exec chmod 0755 {} +
OUT_DEB="dist/stellarhub_${VERSION}_amd64.deb"
rm -f "$OUT_DEB"
dpkg-deb --root-owner-group -Zxz --build "$PKG" "$OUT_DEB" > /dev/null
sha "$OUT_DEB"
echo "  .deb: $OUT_DEB ($(du -h "$OUT_DEB" | cut -f1))"
dpkg-deb --info "$OUT_DEB" | sed -n '1,12p'
