# Changelog

All notable changes to ipro will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [Unreleased]

### Planned
- Custom field selection for `ipro info` command
- AVIF output format support
- `--no-srgb` flag for convert command
- `--verbose` and `--quiet` modes

---

## [1.9.0] - 2026-12-25

### Added
- **`--grayscale`** for `convert` and `resize` (#40): write a black-and-white
  version. The embedded color profile is applied first, so brightness matches
  the original. JPEG and PNG outputs are true single-channel files; PNG and
  WebP keep transparency, and JPEG flattens it onto white. File names don't
  change, so add `--suffix -gray` to keep a color version beside it

### Fixed
- **`resize` made iPhone photos look dull** (#42): it dropped the Display P3
  color profile without converting the colors. `resize` now converts to sRGB
  and embeds an sRGB profile, as `convert` does. Photos without a profile are
  unchanged
- `convert` no longer fails on an image with a damaged color profile; the
  profile is ignored

---

## [1.8.0] - 2026-12-20

### Upgrade notes
- **Python 3.11 or newer is required** (was 3.8+).
- **`--output` no longer silently replaces files.** In a folder you name with
  `--output`, `resize`, `convert` and `rotate` stop with an error if an output
  file already exists. Add `--force` to overwrite. Re-runs into ipro's own
  default folders (`converted/`, `resized-*/`, `rotated/`) overwrite as before.
- **`resize` into the source's own folder now adds `_{size}`**, e.g.
  `resize photo.jpg --width 400 --output .` writes `photo_400.jpg` instead of
  replacing `photo.jpg`.

### Added
- **`resize --long-edge`** (#28): size the longer side, portrait or landscape,
  measured after EXIF orientation. One value fits a mixed batch. Never
  upscales; default folder `resized-{N}long/`
- **`resize --max-size` / `--min-quality`** (#29): pick the highest JPEG
  quality (between `--min-quality`, default 70, and `--quality`) that fits a
  file-size budget such as `500KB`. Encodes in memory and writes once; the
  chosen quality is shown (`q74`). If the floor still doesn't fit, the file is
  written at the floor with a warning
- **HEIC input for `resize`** (#32): HEIF/HEIC files are accepted alongside
  JPEG and MPO, and written as `.jpg`
- **`--prefix` / `--suffix`** for `resize` and `convert` (#31), e.g.
  `--suffix -web` gives `photo-web.jpg`
- **`--force`** for `resize`, `convert` and `rotate`
- **`--keep-gps`** for `convert` and `rotate`: keep the GPS location that is
  stripped by default. `convert` already told users to use this flag, but it
  did not exist
- **Real-photo tests** (#32): iPhone HEIC samples in `tests/data/`, including a
  portrait with a container rotation, run through resize, convert and chains

### Fixed
- **`resize --output .` destroyed the source image** (#25). No command writes
  over its own source any more without `--force`
- **A failed write could leave a partial file or, with `--force`, delete the
  source**: `convert` and `rotate` now write to a temp file and move it into
  place only on success

### Changed
- CI tests Python 3.11 to 3.15 on Linux, plus the newest Python on macOS and
  Windows (#20)

### Removed
- **"Output path is outside the input file's directory tree" warning** (#30):
  writing to a separate folder is the safe pattern and no longer warns

---

## [1.7.0] - 2026-11-09

### Added
- **`rotate` subcommand** (closes #23):
  - `ipro rotate <file> --degrees {90,180,270}` rotates clockwise
  - Applies EXIF orientation first, so rotation is relative to the displayed image
  - Supports JPEG, MPO (written as JPEG), PNG, WebP; preserves format and filename
  - Output to `rotated/` by default; `--output`, `--quality`, `--strip-exif` options
  - EXIF preserved by default (Orientation reset, GPS stripped)
  - Chainable via `+` (e.g. `resize photo.jpg --width 1080 + rotate --degrees 90`)

### Fixed
- **EXIF orientation discarded, producing sideways images** (fixes #24):
  - `resize`, `convert` (including `--strip-exif`) and `extract` now bake the EXIF
    Orientation tag into the pixel data before writing (like `-auto-orient`)
  - `resize --width/--height` now constrain the displayed axis, not the stored one
  - `convert` drops the Orientation tag when preserving EXIF, preventing double rotation
  - `info` and `resize` report displayed dimensions and orientation

---

## [1.4.0] - 2026-02-27

### Added
- **First-class MPO format support** (fixes #17):
  - MPO files recognized as distinct format (not silently treated as JPEG)
  - `info` command shows `Format: MPO` and `Frames: N` for multi-frame images
  - `resize` command accepts MPO files alongside JPEG
  - `convert` command warns about dropped frames and suggests `extract`
  - `rename --ext` maps MPO to `.jpg` extension (correct output format)
  - JSON and CSV output include `format` and `frames` fields
- **`extract` subcommand** for multi-frame images (closes #18):
  - Exports individual frames from MPO, animated GIF, APNG, WebP, and TIFF
  - Output naming: `{basename}_{NNN}.{ext}` with zero-padded numbering
  - Chainable with other commands via `+` (e.g., `extract + resize --width 400`)
  - Symlink protection on output paths
  - Informational note when extracting from single-frame images

### Changed
- `info --short` (CSV) field order updated: format and frames fields added at positions 2-3
- Updated version to 1.4.0

---

## [1.3.1] - 2026-02-12

### Changed
- **Refactored** codebase for improved maintainability:
  - Named constants for all exit codes, quality defaults, and output directory name
  - All imports moved to module top level
  - Context managers on all `Image.open()` calls (fixed 3 resource leaks)
  - `sys.exit()` removed from helper functions (raise exceptions instead)
  - Shared helpers extracted: `resolve_output_dir()`, `validate_input_file()`, `ensure_rgb_for_jpeg()`
  - `validate_jpeg()` (extension-only) eliminated in favor of content-based `get_image_format()`
  - Parser construction modularized into per-command functions
  - `cmd_info` output formatters extracted into dedicated functions
- **Security hardening** (13 findings from adversarial red-team review):
  - Path traversal protection on `--output` flag (rejects `..` components and null bytes)
  - Decompression bomb limit: 100 megapixel cap + 500MB file size cap
  - Symlink detection on input (warn) and output directories (reject)
  - Resize size count capped at 20
  - Overwrite warning in rename command
  - Bare `except:` replaced with `except Exception:` in `serialize_exif_value()`
  - Specific `PyCMSError` catch in `convert_to_srgb()`
  - Partial output file cleanup on conversion failure
  - Chain integrity verification for intermediate files
  - GPS metadata stripped by default when EXIF is preserved in convert
  - Secure temp files via `tempfile.mkstemp()` in case-insensitive rename
  - ASCII-only validation for EXIF date prefix digits

### Added
- `tests/test_security.py` - 25 security-focused tests covering path traversal, decompression bombs, symlinks, size limits, GPS stripping, and more

---

## [1.3.0] - 2026-02-12

### Added
- **Command chaining** with `+` separator: output of each command feeds into the next
  - `ipro convert photo.heic --format jpeg + resize --width 1080`
  - Multi-file fan-out: resize with multiple widths chains each output individually
- **Source-relative output directory**: default `output/` is created next to the source file, not CWD
  - Chained commands reuse the output directory when input is already in `output/`

### Changed
- Updated version to 1.3.0
- Documentation updated for command chaining and source-relative output

---

## [1.2.1] - 2026-01-12

### Changed
- **BREAKING**: Resize command now uses positional `<file>` argument instead of `--input` flag
  - Before: `ipro resize --input photo.jpg --width 300`
  - After: `ipro resize photo.jpg --width 300`
  - Aligns resize command with other commands (info, rename, convert) per PRD specification

### Added
- `scripts/prepare-instagram.sh` - Automated workflow for Instagram image preparation (convert, resize, organize)
- `scripts/README.md` - Comprehensive documentation for batch processing scripts
- `DONE.md` - Archive file for completed development tasks

### Fixed
- Renamed project from `imagepro` to `ipro` for consistency

### Documentation
- Updated README with improved formatting and consistency
- Updated all resize command examples to use positional file argument
- Cleaned up CLAUDE.md and removed outdated CLI discrepancy section
- Reorganized task tracking (TASKS.md cleaned up, completed tasks moved to DONE.md)

---

## [1.2.0] - 2025-12-06

### Added
- **WebP output format support** for `ipro convert` command
- **Batch processing scripts** in `scripts/` directory:
  - `rename-all.sh` - Add EXIF date prefix and correct extensions
  - `convert-all.sh` - Convert images to JPEG with sRGB profile
  - `resize-all.sh` - Resize images to specified width(s)
  - `organize-by-orientation.sh` - Organize by orientation or aspect ratio
- `scripts/README.md` with comprehensive usage examples
- sRGB color profile conversion (automatic) for convert command
- EXIF preservation by default in convert command
- `--strip-exif` flag for convert command

### Fixed
- Case-insensitive filesystem handling for rename command (macOS/Windows)

### Changed
- Default JPEG quality changed from 90 to 80 for convert command
- Updated documentation (README, TASKS, PRD) to reflect v1.2.0 features

---

## [1.1.0] - 2025-12-06

### Added
- HEIF/HEIC format support via `pillow-heif` package
- Comprehensive documentation updates (README, PRD, TASKS, CLAUDE.md)
- Test coverage improvements toward 100%
- Bash error handling patterns documented in README

### Changed
- Updated version to 1.1.0
- Improved test fixtures with synthetic EXIF data

---

## [1.0.0] - 2025-11-12

### Added
- Initial release of ipro CLI tool
- `ipro info` subcommand for image metadata inspection
  - Pixel dimensions with EXIF orientation handling
  - Orientation classification (portrait, landscape, square)
  - Aspect ratio calculation using GCD
  - Common ratio matching (1:1, 4:3, 3:2, 16:9, 5:4, 4:5, 9:16, 1.91:1)
  - File metadata (name, path, size in KB)
  - EXIF extraction with curated subset (date taken, camera make/model, DPI)
  - Three output formats: default (human-readable), `--json`, `--short` (CSV)
  - `--exif` and `--exif-all` flags for EXIF data display
- `ipro resize` subcommand for responsive image generation
  - Width-based resizing with `--width` option
  - Height-based resizing with `--height` option
  - Aspect ratio preservation
  - Upscaling prevention with warnings
  - JPEG quality control (1-100, default: 90)
  - Custom output directory with `--output`
  - Automatic output directory creation
  - EXIF stripping for web-optimized output
  - Lanczos resampling for high-quality results
- Comprehensive test suite (124 tests)
  - Unit tests for helper functions
  - CLI integration tests
  - Synthetic EXIF test fixtures
- GitHub Actions CI/CD pipeline
  - Automated testing on PRs
  - Multi-version Python support (3.8, 3.9, 3.10, 3.11)
- Error handling with specific exit codes
  - 0: Success
  - 1: Unsupported/unreadable format
  - 2: Invalid arguments
  - 3: File not found
  - 4: Cannot read/process image

### Technical Details
- Single-file architecture (`ipro.py`)
- Python 3.8+ requirement
- Pillow dependency for image processing
- argparse subcommand pattern for CLI routing

---

## Document History

| Version | Date | Description |
|---------|------|-------------|
| 1.9.0 | 2026-12-25 | --grayscale for convert and resize, resize color fix |
| 1.8.0 | 2026-12-20 | Safe output naming, resize --long-edge/--max-size, HEIC resize, Python 3.11+ |
| 1.4.0 | 2026-02-27 | First-class MPO format support, extract subcommand for multi-frame images |
| 1.3.1 | 2026-02-12 | Refactoring and security hardening (13 findings fixed, 25 security tests) |
| 1.3.0 | 2026-02-12 | Command chaining with `+`, source-relative output directory |
| 1.2.1 | 2026-01-12 | Breaking: resize uses positional file arg, Instagram script, project rename |
| 1.2.0 | 2025-12-06 | WebP support, batch scripts, sRGB conversion |
| 1.1.0 | 2025-12-06 | Added HEIF/HEIC support, rename/convert commands |
| 1.0.0 | 2025-11-12 | Initial release with info and resize commands |
