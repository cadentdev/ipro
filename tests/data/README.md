# Real-photo test samples

`IMG_0721.HEIC` is an unmodified photo from an iPhone 17 Pro Max (iOS 26.6),
taken 2026-07-31 in a public place. Its GPS location is kept on purpose so
tests can check GPS handling against real data.

The other files are derived from it by `scripts/make_test_samples.py`
(run from the repo root to regenerate). They are shrunk to 320 px on the long
edge and keep the full EXIF of the original, GPS included (Make `Apple`,
Model `iPhone 17 Pro Max`, DateTime `2026:07:31 15:36:18`).

| File | Format | Stored size | Orientation tag | Upright size | Notes |
|---|---|---|---|---|---|
| `IMG_0721.HEIC` | HEIF | 4032x3024 | 1 | 4032x3024 | Original, 1.4 MB |
| `landscape.heic` | HEIF | 320x240 | 1 | 320x240 | |
| `landscape.jpg` | JPEG | 320x240 | 1 | 320x240 | |
| `landscape.png` | PNG | 320x240 | 1 | 320x240 | EXIF in `eXIf` chunk |
| `landscape.webp` | WebP | 320x240 | 1 | 320x240 | |
| `portrait_orientation6.jpg` | JPEG | 320x240 | 6 | 240x320 | Sideways pixels, as iPhones save portrait JPGs |
| `portrait.heic` | HEIF | 240x320 | 1 | 240x320 | **Synthetic**: pixels rotated and re-encoded, no `irot` transform. Not a substitute for a real portrait iPhone HEIC (#32) |
| `multi_frame_mpo.JPG` | MPO | 320x240 | 1 | 320x240 | 2 frames (320x240, 160x120), `.JPG` extension like recent iPhones |

Tests should rely only on the properties in this table, not on exact bytes:
encoders can change output between Pillow / pillow-heif versions.
