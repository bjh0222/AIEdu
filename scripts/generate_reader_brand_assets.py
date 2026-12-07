from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
MASTER = ROOT / "packages" / "reader-ui" / "src" / "assets" / "reader-brand.png"
PUBLIC_BRAND = ROOT / "apps" / "reader" / "public" / "brand"
TAURI_ICONS = ROOT / "apps" / "reader" / "src-tauri" / "icons"
ANDROID_OVERLAY = ROOT / "apps" / "reader" / "src-tauri" / "gen" / "android-overlay" / "app" / "src" / "main" / "res"
IOS_OVERLAY = ROOT / "apps" / "reader" / "src-tauri" / "gen" / "ios-overlay"
AI_EDU_SPLASH_MARK = ROOT / "apps" / "web" / "public" / "icons" / "icon-512.png"


def load_master() -> Image.Image:
    if not MASTER.exists():
        raise SystemExit(f"Brand master not found: {MASTER}")
    image = Image.open(MASTER).convert("RGBA")
    if image.width != image.height:
        raise SystemExit("Reader brand master must be square")
    return image


def resize(image: Image.Image, size: int) -> Image.Image:
    return image.resize((size, size), Image.Resampling.LANCZOS)


def save_png(image: Image.Image, path: Path, size: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    output = resize(image, size) if size and image.size != (size, size) else image
    output.save(path, "PNG", optimize=True)


def opaque_variant(master: Image.Image, size: int = 1024) -> Image.Image:
    tile_size = 256
    start = (184, 236, 255)
    end = (8, 115, 210)
    background = Image.new("RGB", (tile_size, tile_size))
    pixels = background.load()
    denominator = 2 * (tile_size - 1)
    for y in range(tile_size):
        for x in range(tile_size):
            t = (x + y) / denominator
            pixels[x, y] = tuple(round(start[index] + (end[index] - start[index]) * t) for index in range(3))
    background = background.resize((size, size), Image.Resampling.BICUBIC).convert("RGBA")
    background.alpha_composite(resize(master, size))
    return background.convert("RGB")


def circular_variant(master: Image.Image, size: int) -> Image.Image:
    resized = resize(master, size)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    resized.putalpha(ImageChops.multiply(resized.getchannel("A"), mask))
    return resized


def white_mark(master: Image.Image) -> Image.Image:
    rgba = master.convert("RGBA")
    alpha = rgba.getchannel("A")
    output = Image.new("RGBA", rgba.size, (255, 255, 255, 0))
    source_pixels = rgba.load()
    alpha_pixels = alpha.load()
    target_pixels = output.load()
    for y in range(rgba.height):
        for x in range(rgba.width):
            r, g, b, source_alpha = source_pixels[x, y]
            if source_alpha <= 0 or alpha_pixels[x, y] <= 0:
                continue
            maximum = max(r, g, b)
            minimum = min(r, g, b)
            saturation = 0.0 if maximum == 0 else (maximum - minimum) / maximum
            if saturation >= 0.20 or minimum < 185:
                continue
            whiteness = min(1.0, max(0.0, (minimum - 185) / 70.0))
            edge_whiteness = min(1.0, max(0.0, (0.20 - saturation) / 0.12))
            value = int(round(source_alpha * whiteness * edge_whiteness))
            if value >= 16:
                target_pixels[x, y] = (255, 255, 255, value)
    bbox = output.getbbox()
    if bbox is None:
        raise SystemExit("Could not extract the white Reader mark from the brand master")
    return output.crop(bbox)


def adaptive_foreground(mark: Image.Image, size: int) -> Image.Image:
    canvas = Image.new("RGBA", (size, size), (255, 255, 255, 0))
    safe = max(1, int(round(size * 0.62)))
    ratio = min(safe / mark.width, safe / mark.height)
    fitted = mark.resize((max(1, int(mark.width * ratio)), max(1, int(mark.height * ratio))), Image.Resampling.LANCZOS)
    canvas.alpha_composite(fitted, ((size - fitted.width) // 2, (size - fitted.height) // 2))
    return canvas


def write_icons(master: Image.Image) -> None:
    save_png(master, TAURI_ICONS / "icon.png", 1024)
    save_png(master, TAURI_ICONS / "icon-512.png", 512)
    save_png(master, TAURI_ICONS / "128x128@2x.png", 256)
    save_png(master, TAURI_ICONS / "128x128.png", 128)
    save_png(master, TAURI_ICONS / "32x32.png", 32)
    ico_sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    resize(master, 256).save(TAURI_ICONS / "icon.ico", format="ICO", sizes=ico_sizes)

    PUBLIC_BRAND.mkdir(parents=True, exist_ok=True)
    for size in (180, 192, 512):
        save_png(master, PUBLIC_BRAND / f"reader-icon-{size}.png", size)
    save_png(master, PUBLIC_BRAND / "reader-brand.png", 512)
    resize(master, 64).save(PUBLIC_BRAND / "favicon.ico", format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])


def write_android(master: Image.Image) -> None:
    legacy_sizes = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}
    foreground_sizes = {"mdpi": 108, "hdpi": 162, "xhdpi": 216, "xxhdpi": 324, "xxxhdpi": 432}
    mark = white_mark(master)
    for density, size in legacy_sizes.items():
        directory = ANDROID_OVERLAY / f"mipmap-{density}"
        save_png(master, directory / "ic_launcher.png", size)
        save_png(circular_variant(master, size), directory / "ic_launcher_round.png", size)
    for density, size in foreground_sizes.items():
        directory = ANDROID_OVERLAY / f"mipmap-{density}"
        save_png(adaptive_foreground(mark, size), directory / "ic_launcher_foreground.png", size)

    drawable = ANDROID_OVERLAY / "drawable" / "ic_launcher_background.xml"
    drawable.parent.mkdir(parents=True, exist_ok=True)
    drawable.write_text('''<?xml version="1.0" encoding="utf-8"?>\n<vector xmlns:android="http://schemas.android.com/apk/res/android" xmlns:aapt="http://schemas.android.com/aapt" android:width="108dp" android:height="108dp" android:viewportWidth="108" android:viewportHeight="108">\n    <path android:pathData="M0,0h108v108h-108z">\n        <aapt:attr name="android:fillColor">\n            <gradient android:type="linear" android:startX="0" android:startY="0" android:endX="108" android:endY="108">\n                <item android:color="#B8ECFF" android:offset="0.0" />\n                <item android:color="#4AB4F6" android:offset="0.52" />\n                <item android:color="#0873D2" android:offset="1.0" />\n            </gradient>\n        </aapt:attr>\n    </path>\n</vector>\n''', encoding="utf-8")

    anydpi = ANDROID_OVERLAY / "mipmap-anydpi-v26"
    anydpi.mkdir(parents=True, exist_ok=True)
    for name in ("ic_launcher.xml", "ic_launcher_round.xml"):
        (anydpi / name).write_text('''<?xml version="1.0" encoding="utf-8"?>\n<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">\n    <background android:drawable="@drawable/ic_launcher_background" />\n    <foreground android:drawable="@mipmap/ic_launcher_foreground" />\n</adaptive-icon>\n''', encoding="utf-8")

    (ANDROID_OVERLAY / "values" / "colors.xml").write_text('<resources>\n    <color name="reader_window_background">#EEF8FF</color>\n</resources>\n', encoding="utf-8")
    (ANDROID_OVERLAY / "values-night" / "colors.xml").write_text('<resources>\n    <color name="reader_window_background">#07131E</color>\n</resources>\n', encoding="utf-8")


def write_ios(master: Image.Image) -> None:
    catalog = IOS_OVERLAY / "Assets.xcassets"
    app_icon = catalog / "AppIcon.appiconset"
    app_icon.mkdir(parents=True, exist_ok=True)
    opaque = opaque_variant(master, 1024)
    icons = [
        ("Icon-20@2x.png", 40, "iphone", "20x20", "2x"),
        ("Icon-20@3x.png", 60, "iphone", "20x20", "3x"),
        ("Icon-29@2x.png", 58, "iphone", "29x29", "2x"),
        ("Icon-29@3x.png", 87, "iphone", "29x29", "3x"),
        ("Icon-40@2x.png", 80, "iphone", "40x40", "2x"),
        ("Icon-40@3x.png", 120, "iphone", "40x40", "3x"),
        ("Icon-60@2x.png", 120, "iphone", "60x60", "2x"),
        ("Icon-60@3x.png", 180, "iphone", "60x60", "3x"),
        ("Icon-20@1x-ipad.png", 20, "ipad", "20x20", "1x"),
        ("Icon-20@2x-ipad.png", 40, "ipad", "20x20", "2x"),
        ("Icon-29@1x-ipad.png", 29, "ipad", "29x29", "1x"),
        ("Icon-29@2x-ipad.png", 58, "ipad", "29x29", "2x"),
        ("Icon-40@1x-ipad.png", 40, "ipad", "40x40", "1x"),
        ("Icon-40@2x-ipad.png", 80, "ipad", "40x40", "2x"),
        ("Icon-76@1x-ipad.png", 76, "ipad", "76x76", "1x"),
        ("Icon-76@2x-ipad.png", 152, "ipad", "76x76", "2x"),
        ("Icon-83.5@2x-ipad.png", 167, "ipad", "83.5x83.5", "2x"),
        ("Icon-1024.png", 1024, "ios-marketing", "1024x1024", "1x"),
    ]
    contents = {"images": [], "info": {"author": "xcode", "version": 1}}
    for filename, size, idiom, points, scale in icons:
        opaque.resize((size, size), Image.Resampling.LANCZOS).save(app_icon / filename, "PNG", optimize=True)
        contents["images"].append({"filename": filename, "idiom": idiom, "scale": scale, "size": points})
    (app_icon / "Contents.json").write_text(json.dumps(contents, indent=2) + "\n", encoding="utf-8")

    brand_set = catalog / "ReaderBrand.imageset"
    brand_set.mkdir(parents=True, exist_ok=True)
    for filename, size, scale in (("reader-brand.png", 128, "1x"), ("reader-brand@2x.png", 256, "2x"), ("reader-brand@3x.png", 384, "3x")):
        resize(master, size).save(brand_set / filename, "PNG", optimize=True)
    (brand_set / "Contents.json").write_text(json.dumps({"images": [
        {"filename": "reader-brand.png", "idiom": "universal", "scale": "1x"},
        {"filename": "reader-brand@2x.png", "idiom": "universal", "scale": "2x"},
        {"filename": "reader-brand@3x.png", "idiom": "universal", "scale": "3x"},
    ], "info": {"author": "xcode", "version": 1}}, indent=2) + "\n", encoding="utf-8")
    (catalog / "Contents.json").write_text(json.dumps({"info": {"author": "xcode", "version": 1}}, indent=2) + "\n", encoding="utf-8")

    # The native launch screen keeps the original AI Edu mark. The animated
    # in-app splash also uses this legacy mark per the 2026-12-06 decision.
    legacy = Image.open(AI_EDU_SPLASH_MARK).convert("RGBA")
    splash_set = catalog / "AIEduMark.imageset"
    splash_set.mkdir(parents=True, exist_ok=True)
    for filename, size, scale in (("ai-edu-mark.png", 128, "1x"), ("ai-edu-mark@2x.png", 256, "2x"), ("ai-edu-mark@3x.png", 384, "3x")):
        resize(legacy, size).save(splash_set / filename, "PNG", optimize=True)
    (splash_set / "Contents.json").write_text(json.dumps({"images": [
        {"filename": "ai-edu-mark.png", "idiom": "universal", "scale": "1x"},
        {"filename": "ai-edu-mark@2x.png", "idiom": "universal", "scale": "2x"},
        {"filename": "ai-edu-mark@3x.png", "idiom": "universal", "scale": "3x"},
    ], "info": {"author": "xcode", "version": 1}}, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    master = load_master()
    save_png(master, PUBLIC_BRAND / "reader-brand.png", 512)
    save_png(master, ROOT / "packages" / "reader-ui" / "src" / "assets" / "reader-brand.png")
    write_icons(master)
    write_android(master)
    write_ios(master)
    print(f"Generated Reader brand assets from {MASTER}")


if __name__ == "__main__":
    main()
