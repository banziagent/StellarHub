"""What the macOS and Linux builds need, in build/assets (4.0.0, phase 3; packaging/make_assets.py does Windows'):

  * project_stats.json (Settings > About counts the code: the built app ships no .py files to count);
  * linux/stellarhub-<size>.png, 16 to 512 px, for the AppImage, the .deb's hicolor icon theme and the .desktop file;
  * StellarHub.iconset (the sizes macOS' iconutil wants) and, on macOS, StellarHub.icns made from it.

Every size is drawn from the same logo as the app's own icon (stellarhub/tray.py), so there are no binary files to keep
in sync.     python packaging/make_posix_assets.py   (packaging/build_macos.sh and build_linux.sh run it)"""
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import make_assets  # noqa: E402  (also puts the repository on sys.path)
from stellarhub.tray import make_icon_image  # noqa: E402

OUT = make_assets.OUT
LINUX_SIZES = (16, 24, 32, 48, 64, 128, 256, 512)
# iconutil's names: icon_<n>x<n>.png and icon_<n>x<n>@2x.png (the same picture at twice the pixels)
MAC_ICONSET = {f"icon_{n}x{n}.png": n for n in (16, 32, 128, 256, 512)}
MAC_ICONSET.update({f"icon_{n}x{n}@2x.png": 2 * n for n in (16, 32, 128, 256, 512)})


def main():
    os.makedirs(OUT, exist_ok=True)
    make_assets.project_stats()
    drawn = {}

    def draw(n):
        if n not in drawn:
            drawn[n] = make_icon_image(n)
        return drawn[n]
    lin = os.path.join(OUT, "linux")
    os.makedirs(lin, exist_ok=True)
    for n in LINUX_SIZES:
        draw(n).save(os.path.join(lin, f"stellarhub-{n}.png"), optimize=True)
    iconset = os.path.join(OUT, "StellarHub.iconset")
    shutil.rmtree(iconset, ignore_errors=True)
    os.makedirs(iconset)
    for name, n in MAC_ICONSET.items():
        draw(n).save(os.path.join(iconset, name), optimize=True)
    if sys.platform == "darwin":
        subprocess.run(["iconutil", "-c", "icns", "-o", os.path.join(OUT, "StellarHub.icns"), iconset], check=True)
    print("assets ->", OUT)


if __name__ == "__main__":
    main()
