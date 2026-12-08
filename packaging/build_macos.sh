#!/usr/bin/env bash
# Builds StellarHub.app for macOS on Apple Silicon (arm64, decision D4) from a clean environment, in one go (4.0.0):
#
#     bash packaging/build_macos.sh          the .app, its .zip (what the app updates from) and the .dmg
#     bash packaging/build_macos.sh app      the .app and its .zip only (the update test's older version)
#
# Result, in dist/: StellarHub-<version>-macos-arm64.dmg (the first install, from a browser) and
# StellarHub-<version>-macos-arm64.zip (the .app compressed with ditto, which keeps its links, signature and
# attributes: what StellarHub's own updates take), each with its .sha256. Nothing is installed system-wide: the Python
# packages go into build/venv-macos, with the exact versions below.
#
#   STELLARHUB_SKIP_TESTS=1   do not run the test suite first (the workflow's update test, which builds a second copy)
#
# Signing (decision D2, not taken yet):
#   * without a Developer ID (today): the bundle is signed ad hoc (what Apple Silicon needs to run anything) and not
#     notarized. Gatekeeper then stops the first opening of a downloaded copy: see "macOS" in the README.
#   * with one, the workflow provides these secrets and the same script signs with the hardened runtime, notarizes
#     the .app and the .dmg (notarytool) and staples the tickets, in the order Apple requires (sign, notarize, staple,
#     then zip; the Ed25519 .sig is made on the owner's PC afterwards, from the files this produces):
#       MACOS_CERT_P12_BASE64, MACOS_CERT_PASSWORD   the "Developer ID Application" certificate (.p12, base64)
#       MACOS_SIGN_IDENTITY                          its name, "Developer ID Application: <Name> (<TEAMID>)"
#       MACOS_NOTARY_KEY_BASE64, MACOS_NOTARY_KEY_ID, MACOS_NOTARY_ISSUER   an App Store Connect API key (.p8)
#     Any of them missing: that step is skipped with a warning, never a failed build.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
WHAT="${1:-all}"

PINS=(pyinstaller==6.22.3 pyinstaller-hooks-contrib==2026.9 pywebview==6.2.1 psutil==7.2.2 pillow==12.3.0
      pyobjc-core==13.1 pyobjc-framework-Cocoa==13.1 pyobjc-framework-WebKit==13.1 pyobjc-framework-Quartz==13.1)

warn() { if [ -n "${GITHUB_ACTIONS:-}" ]; then echo "::warning::$*"; else echo "WARNING: $*" >&2; fi; }

PY="${PYTHON:-python3}"
VERSION="$("$PY" -c 'import re; print(re.search(r"VERSION = \"(.+)\"", open("stellarhub/__init__.py").read()).group(1))')"
echo "StellarHub $VERSION (macOS arm64)"
[ "$(uname -m)" = "arm64" ] || { echo "Build on Apple Silicon (arm64)"; exit 1; }
mkdir -p build/logs dist
TMPD="$(mktemp -d)"
trap 'rm -rf "$TMPD"' EXIT

# 1. clean build environment
if [ ! -x build/venv-macos/bin/python ]; then
    "$PY" -m venv build/venv-macos
fi
VPY="$ROOT/build/venv-macos/bin/python"
"$VPY" -m pip install --disable-pip-version-check -q --upgrade pip
"$VPY" -m pip install --disable-pip-version-check -q "${PINS[@]}"
"$VPY" -m pip freeze > build/logs/macos-pip-freeze.txt

# 2. tests first: never package a broken engine
if [ "${STELLARHUB_SKIP_TESTS:-}" != "1" ]; then
    echo "  tests..."
    "$VPY" -m unittest discover -s tests -t . < /dev/null > build/logs/macos-tests.log 2>&1 \
        || { tail -60 build/logs/macos-tests.log; echo "tests failed (build/logs/macos-tests.log)"; exit 1; }
    tail -3 build/logs/macos-tests.log
fi

# 3. icon (.icns), code statistics
"$VPY" packaging/make_posix_assets.py

# 4. the signing identity, when there is one (a keychain of this build only)
IDENTITY=""
if [ -n "${MACOS_CERT_P12_BASE64:-}" ] && [ -n "${MACOS_CERT_PASSWORD:-}" ] && [ -n "${MACOS_SIGN_IDENTITY:-}" ]; then
    KC="$TMPD/stellarhub-signing.keychain-db"
    KCPW="$(uuidgen)"
    security create-keychain -p "$KCPW" "$KC"
    security set-keychain-settings -lut 21600 "$KC"
    security unlock-keychain -p "$KCPW" "$KC"
    printf '%s' "$MACOS_CERT_P12_BASE64" | base64 --decode > "$TMPD/cert.p12"
    security import "$TMPD/cert.p12" -k "$KC" -P "$MACOS_CERT_PASSWORD" -T /usr/bin/codesign
    rm -f "$TMPD/cert.p12"
    security set-key-partition-list -S apple-tool:,apple: -s -k "$KCPW" "$KC" > /dev/null
    # shellcheck disable=SC2046
    security list-keychains -d user -s "$KC" $(security list-keychains -d user | tr -d '"')
    IDENTITY="$MACOS_SIGN_IDENTITY"
    trap 'security delete-keychain "$KC" 2>/dev/null || true; rm -rf "$TMPD"' EXIT
    echo "  signing with: $IDENTITY (hardened runtime)"
else
    warn "No Developer ID certificate (decision D2): StellarHub.app is signed ad hoc and not notarized. macOS 15+ asks the user to allow it once in System Settings > Privacy & Security."
fi

# 5. the .app
echo "  pyinstaller..."
STELLARHUB_MACOS_IDENTITY="$IDENTITY" "$VPY" -m PyInstaller packaging/StellarHub-macos.spec --noconfirm --clean \
    --log-level WARN --distpath build/dist-macos --workpath build/work-macos
APP="$ROOT/build/dist-macos/StellarHub.app"
EXE="$APP/Contents/MacOS/StellarHub"
test -x "$EXE"
lipo -archs "$EXE" | grep -qw arm64 || { echo "StellarHub is not arm64: $(lipo -archs "$EXE")"; exit 1; }
if [ -z "$IDENTITY" ] && ! codesign --verify --deep --strict "$APP" 2> /dev/null; then
    codesign --force --deep --sign - "$APP"   # (PyInstaller signs ad hoc; this only seals what it may have left)
fi
codesign --verify --deep --strict --verbose=2 "$APP"
codesign -dv "$APP" 2>&1 | grep -E "^(Identifier|Format|Signature|TeamIdentifier|Runtime)" || true
echo "  app: $(du -sh "$APP" | cut -f1)"

# 6. notarization (only with a Developer ID and an API key), then the ticket stapled to the bundle
notarize() {  # file
    xcrun notarytool submit "$1" --key "$TMPD/notary.p8" --key-id "$MACOS_NOTARY_KEY_ID" \
        --issuer "$MACOS_NOTARY_ISSUER" --wait --timeout 30m
}
NOTARY=""
if [ -n "$IDENTITY" ] && [ -n "${MACOS_NOTARY_KEY_BASE64:-}" ] && [ -n "${MACOS_NOTARY_KEY_ID:-}" ] && [ -n "${MACOS_NOTARY_ISSUER:-}" ]; then
    printf '%s' "$MACOS_NOTARY_KEY_BASE64" | base64 --decode > "$TMPD/notary.p8"
    NOTARY=1
    ditto -c -k --keepParent "$APP" "$TMPD/notarize.zip"
    notarize "$TMPD/notarize.zip"
    xcrun stapler staple "$APP"
    xcrun stapler validate "$APP"
    spctl --assess --type execute -vv "$APP"
elif [ -n "$IDENTITY" ]; then
    warn "Signed with a Developer ID but no notarization key (MACOS_NOTARY_*): not notarized."
fi

# 7. the .zip the app updates from (after stapling: the ticket changes the bundle)
ZIP="dist/StellarHub-$VERSION-macos-arm64.zip"
rm -f "$ZIP"
ditto -c -k --keepParent "$APP" "$ZIP"
shasum -a 256 "$ZIP" | awk '{print toupper($1) "  " f}' f="$(basename "$ZIP")" > "$ZIP.sha256"
echo "  zip: $ZIP ($(du -h "$ZIP" | cut -f1))"

[ "$WHAT" = "app" ] && exit 0

# 8. the .dmg: the app and a link to /Applications to drag it onto
DMG="dist/StellarHub-$VERSION-macos-arm64.dmg"
STAGE="$TMPD/dmg"
mkdir -p "$STAGE"
ditto "$APP" "$STAGE/StellarHub.app"
ln -s /Applications "$STAGE/Applications"
rm -f "$DMG"
for i in 1 2 3; do  # hdiutil sometimes finds the image "busy" on CI machines
    if hdiutil create -volname "StellarHub $VERSION" -srcfolder "$STAGE" -ov -format UDZO "$DMG" > /dev/null; then break; fi
    [ "$i" = 3 ] && { echo "hdiutil failed"; exit 1; }
    sleep 5
done
if [ -n "$IDENTITY" ]; then
    codesign --force --sign "$IDENTITY" --timestamp "$DMG"
    if [ -n "$NOTARY" ]; then
        notarize "$DMG"
        xcrun stapler staple "$DMG"
    fi
fi
hdiutil verify "$DMG" > /dev/null
shasum -a 256 "$DMG" | awk '{print toupper($1) "  " f}' f="$(basename "$DMG")" > "$DMG.sha256"
echo "  dmg: $DMG ($(du -h "$DMG" | cut -f1))"
