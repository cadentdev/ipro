#!/usr/bin/env python3
"""Regenerate the small real-photo samples in tests/data/.

Sources are two unmodified iPhone 17 Pro Max photos, both taken in public
places, so their GPS is kept on purpose:

- IMG_0721.HEIC: landscape, 4032x3024, no rotation.
- IMG_0658.HEIC: portrait, stored sideways with an HEIF irot transform,
  displays 4284x5712.

Every derived sample keeps the full EXIF, GPS included, so tests can check
that ipro strips GPS by default and keeps other EXIF as expected.

Run from the repository root:

    python3 scripts/make_test_samples.py

The output is deterministic for a given Pillow/pillow-heif version, but
encoders may change byte-for-byte across versions. Tests should only rely on
the properties documented in tests/data/README.md, never on exact bytes.
"""
from pathlib import Path

from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

register_heif_opener()

DATA = Path(__file__).resolve().parent.parent / "tests" / "data"
SOURCE = DATA / "IMG_0721.HEIC"
PORTRAIT_SOURCE = DATA / "IMG_0658.HEIC"
LONG_EDGE = 320  # stored width; landscape samples are 320x240
ORIENTATION = 0x0112


def exif_with_orientation(img, orientation=1):
    exif = img.getexif()
    exif[ORIENTATION] = orientation
    return exif


def main():
    src = Image.open(SOURCE)
    src.load()
    icc = src.info.get("icc_profile")
    small = ImageOps.exif_transpose(src).convert("RGB")
    small.thumbnail((LONG_EDGE, LONG_EDGE), Image.Resampling.LANCZOS)
    assert small.size == (320, 240), small.size

    exif = exif_with_orientation(src).tobytes()
    common = {"icc_profile": icc} if icc else {}

    # Landscape, upright pixels, Orientation=1.
    small.save(DATA / "landscape.heic", format="HEIF", quality=60, exif=exif, **common)
    small.save(DATA / "landscape.jpg", format="JPEG", quality=80, exif=exif, **common)
    small.save(DATA / "landscape.png", format="PNG", exif=exif, **common)
    small.save(DATA / "landscape.webp", format="WEBP", quality=70, exif=exif, **common)

    # Portrait samples come from the real portrait photo. pillow-heif hands
    # Pillow upright pixels; rotate them back to how the iPhone stored them
    # (landscape) and tag Orientation=6.
    psrc = Image.open(PORTRAIT_SOURCE)
    psrc.load()
    picc = psrc.info.get("icc_profile")
    pcommon = {"icc_profile": picc} if picc else {}
    upright = psrc.convert("RGB")
    upright.thumbnail((LONG_EDGE, LONG_EDGE), Image.Resampling.LANCZOS)
    assert upright.size == (240, 320), upright.size
    stored = upright.transpose(Image.Transpose.ROTATE_90)  # 320x240, sideways
    pexif6 = exif_with_orientation(psrc, orientation=6).tobytes()

    # JPEG as an iPhone saves a portrait: sideways pixels + Orientation=6.
    stored.save(DATA / "portrait_orientation6.jpg", format="JPEG", quality=80,
                exif=pexif6, **pcommon)

    # HEIC as an iPhone saves a portrait: pillow-heif turns Orientation=6
    # into an irot container transform (angle 3, same as the original).
    stored.save(DATA / "portrait.heic", format="HEIF", quality=60,
                exif=pexif6, **pcommon)

    # MPO: two JPEG frames under a .JPG extension, like recent iPhones write.
    second = small.resize((160, 120), Image.Resampling.LANCZOS)
    small.save(DATA / "multi_frame_mpo.JPG", format="MPO", save_all=True,
               append_images=[second], quality=80, exif=exif)

    for p in sorted(DATA.iterdir()):
        if p.name in (SOURCE.name, PORTRAIT_SOURCE.name, "README.md"):
            continue
        with Image.open(p) as im:
            print(f"{p.name:28} {im.format:5} {im.size} "
                  f"frames={getattr(im, 'n_frames', 1)} {p.stat().st_size} B")


if __name__ == "__main__":
    main()
