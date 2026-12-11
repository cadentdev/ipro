#!/usr/bin/env python3
"""Regenerate the small real-photo samples in tests/data/ from IMG_0721.HEIC.

The source is an unmodified iPhone 17 Pro Max photo (4032x3024, landscape,
EXIF Orientation=1, with GPS). The photo was taken in a public place, so its
GPS is kept on purpose: every derived sample keeps the full EXIF, GPS
included, so tests can check that ipro strips GPS by default and keeps
other EXIF as expected.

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
    exif6 = exif_with_orientation(src, orientation=6).tobytes()
    common = {"icc_profile": icc} if icc else {}

    # Landscape, upright pixels, Orientation=1.
    small.save(DATA / "landscape.heic", format="HEIF", quality=60, exif=exif, **common)
    small.save(DATA / "landscape.jpg", format="JPEG", quality=80, exif=exif, **common)
    small.save(DATA / "landscape.png", format="PNG", exif=exif, **common)
    small.save(DATA / "landscape.webp", format="WEBP", quality=70, exif=exif, **common)

    # Portrait as an iPhone stores it: landscape pixels + Orientation=6.
    # Displays as 240x320 once the orientation is applied.
    small.save(DATA / "portrait_orientation6.jpg", format="JPEG", quality=80,
               exif=exif6, **common)

    # SYNTHETIC portrait HEIC: the pixels are rotated and re-encoded, so it has
    # no irot container transform like a real portrait iPhone shot would.
    portrait = small.transpose(Image.Transpose.ROTATE_270)
    portrait.save(DATA / "portrait.heic", format="HEIF", quality=60, exif=exif, **common)

    # MPO: two JPEG frames under a .JPG extension, like recent iPhones write.
    second = small.resize((160, 120), Image.Resampling.LANCZOS)
    small.save(DATA / "multi_frame_mpo.JPG", format="MPO", save_all=True,
               append_images=[second], quality=80, exif=exif)

    for p in sorted(DATA.iterdir()):
        if p.name in (SOURCE.name, "README.md"):
            continue
        with Image.open(p) as im:
            print(f"{p.name:28} {im.format:5} {im.size} "
                  f"frames={getattr(im, 'n_frames', 1)} {p.stat().st_size} B")


if __name__ == "__main__":
    main()
