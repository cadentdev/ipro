# Real-photo test samples

Two unmodified photos from an iPhone 17 Pro Max, both taken in public places.
Their GPS location is kept on purpose so tests can check GPS handling against
real data.

- `IMG_0721.HEIC`: landscape, taken 2026-07-31, no rotation.
- `IMG_0658.HEIC`: portrait, taken 2026-07-16. Stored sideways with an HEIF
  `irot` transform (angle 3); pillow-heif reports `original_orientation` 6.

The other files are derived from them by `scripts/make_test_samples.py`
(run from the repo root to regenerate). They are shrunk to 320 px on the long
edge and keep the full EXIF of their source, GPS included (Make `Apple`,
Model `iPhone 17 Pro Max`). `landscape.*` and the MPO come from IMG_0721,
`portrait*` from IMG_0658.

| File | Format | Stored size | Orientation tag | Upright size | Notes |
|---|---|---|---|---|---|
| `IMG_0721.HEIC` | HEIF | 4032x3024 | 1 | 4032x3024 | Original, 1.4 MB |
| `IMG_0658.HEIC` | HEIF | sideways + `irot` | 1 (applied) | 4284x5712 | Original, 4.0 MB |
| `landscape.heic` | HEIF | 320x240 | 1 | 320x240 | |
| `landscape.jpg` | JPEG | 320x240 | 1 | 320x240 | |
| `landscape.png` | PNG | 320x240 | 1 | 320x240 | EXIF in `eXIf` chunk |
| `landscape.webp` | WebP | 320x240 | 1 | 320x240 | |
| `portrait_orientation6.jpg` | JPEG | 320x240 | 6 | 240x320 | Sideways pixels, as iPhones save portrait JPGs |
| `portrait.heic` | HEIF | 320x240 + `irot` | 1 (applied) | 240x320 | Sideways pixels with an `irot` transform, like the original; `original_orientation` 6 |
| `multi_frame_mpo.JPG` | MPO | 320x240 | 1 | 320x240 | 2 frames (320x240, 160x120), `.JPG` extension like recent iPhones |

Tests should rely only on the properties in this table, not on exact bytes:
encoders can change output between Pillow / pillow-heif versions.
