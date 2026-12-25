#!/usr/bin/env python3
"""
ipro - Command-line tool for responsive image processing
"""

import argparse
import sys
from pathlib import Path
from PIL import Image
from PIL import ImageCms
from PIL import ImageOps
from PIL.ExifTags import TAGS
from PIL.TiffImagePlugin import IFDRational
import os
import re
import json
import math
import io
import shutil
import tempfile

# Register HEIF opener if pillow-heif is available
try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
except ImportError:
    pass  # pillow-heif not installed, HEIF support unavailable


__version__ = "1.9.0"

# Exit codes
EXIT_SUCCESS = 0
EXIT_UNSUPPORTED_FORMAT = 1
EXIT_INVALID_ARGS = 2
EXIT_FILE_NOT_FOUND = 3
EXIT_READ_ERROR = 4

# Security limits
MAX_IMAGE_PIXELS = 100_000_000  # 100 megapixels — generous but safe
MAX_INPUT_FILE_SIZE = 500 * 1024 * 1024  # 500 MB
MAX_SIZES_COUNT = 20  # Maximum number of sizes in a single resize operation

# Apply decompression bomb protection globally
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS

# Quality defaults
DEFAULT_RESIZE_QUALITY = 90
DEFAULT_CONVERT_QUALITY = 80
DEFAULT_ROTATE_QUALITY = 90

# Rotation: clockwise degrees -> Pillow transpose method
ROTATION_TRANSPOSE = {
    90: Image.Transpose.ROTATE_270,   # Pillow's ROTATE_* are counter-clockwise
    180: Image.Transpose.ROTATE_180,
    270: Image.Transpose.ROTATE_90,
}

# Input formats rotate can write back in place (MPO is saved as JPEG)
ROTATE_SAVE_FORMATS = {'JPEG': 'JPEG', 'MPO': 'JPEG', 'PNG': 'PNG', 'WEBP': 'WEBP'}

# Known ipro output directory names for chain detection
IPRO_OUTPUT_DIRS = {'converted', 'renamed', 'extracted', 'rotated', 'output'}


def is_ipro_output_dir(dirname):
    """Check if a directory name is a known ipro output directory."""
    return dirname in IPRO_OUTPUT_DIRS or dirname.startswith('resized')


def get_resize_dir_name(sizes, dimension):
    """Compute the default output directory name for resize.

    Single size: resized-{size}w or resized-{size}h
    Multiple sizes: resized
    """
    if len(sizes) == 1:
        suffix = {'width': 'w', 'height': 'h', 'long': 'long'}[dimension]
        return f"resized-{sizes[0]}{suffix}"
    return "resized"

# Input formats (content-detected) that resize accepts. Output is always JPEG.
RESIZE_INPUT_FORMATS = ('JPEG', 'MPO', 'HEIF')

# Supported output formats for convert command
SUPPORTED_OUTPUT_FORMATS = {
    'jpeg': '.jpg',
    'jpg': '.jpg',
    'png': '.png',
    'webp': '.webp',
}


def split_chain(argv):
    """Split command-line arguments at '+' separators into command segments.

    Args:
        argv: List of command-line arguments (without the program name).

    Returns:
        List of argument segments, each a list of strings representing
        one command invocation. Empty segments (from leading, trailing,
        or consecutive '+' tokens) are discarded.
    """
    segments = []
    current = []
    for arg in argv:
        if arg == '+':
            if current:
                segments.append(current)
            current = []
        else:
            current.append(arg)
    if current:
        segments.append(current)
    return segments


def is_supported_output_format(format_str):
    """
    Check if a format is supported for output conversion.

    Args:
        format_str: Format name (e.g., "jpeg", "png")

    Returns:
        bool: True if supported, False otherwise
    """
    return format_str.lower() in SUPPORTED_OUTPUT_FORMATS


def get_target_extension(format_str):
    """
    Get the file extension for a target format.

    Args:
        format_str: Format name (e.g., "jpeg", "png")

    Returns:
        String: Extension with dot (e.g., ".jpg") or None if unsupported
    """
    return SUPPORTED_OUTPUT_FORMATS.get(format_str.lower())


# EXIF Orientation tag ID and the values that swap width/height when applied
EXIF_ORIENTATION_TAG = 0x0112
_ORIENTATIONS_SWAPPING_AXES = {5, 6, 7, 8}


def _get_exif_orientation(img):
    """Return the EXIF Orientation value of an image, or 1 if absent/invalid."""
    try:
        value = img.getexif().get(EXIF_ORIENTATION_TAG, 1)
        return int(value) if value else 1
    except Exception:
        return 1


def get_oriented_size(img):
    """Return (width, height) as the image is displayed, honoring EXIF Orientation.

    Cheap: does not decode or transpose the pixel data.
    """
    width, height = img.size
    if _get_exif_orientation(img) in _ORIENTATIONS_SWAPPING_AXES:
        return height, width
    return width, height


def apply_exif_orientation(img):
    """Bake the EXIF Orientation tag into the pixel data.

    Equivalent to ImageMagick's -auto-orient. The returned image is upright
    and its EXIF no longer carries an Orientation other than 1, so stripping
    metadata afterwards is lossless. Must run before measuring dimensions or
    discarding EXIF, otherwise outputs are silently written sideways (#24).

    Args:
        img: PIL Image

    Returns:
        PIL Image (a transposed copy, or the original if no change applies)
    """
    if _get_exif_orientation(img) == 1:
        return img
    try:
        transposed = ImageOps.exif_transpose(img)
    except Exception:
        return img
    return transposed if transposed is not None else img


def ensure_rgb_for_jpeg(img):
    """
    Convert image to RGB mode suitable for JPEG output.

    Handles RGBA, LA, and P (palette) modes by compositing onto a white
    background. Other non-RGB modes are converted directly.

    Args:
        img: PIL Image object

    Returns:
        PIL Image object in RGB mode
    """
    if img.mode in ('RGBA', 'LA', 'P'):
        if img.mode == 'P':
            img = img.convert('RGBA')
        background = Image.new('RGB', img.size, (255, 255, 255))
        if img.mode in ('RGBA', 'LA'):
            if img.mode == 'LA':
                img = img.convert('RGBA')
            background.paste(img, mask=img.split()[-1])
        img = background
    elif img.mode != 'RGB':
        img = img.convert('RGB')
    return img


def validate_output_path(output_str, input_path):
    """
    Validate an output path for security concerns.

    Checks for path traversal components, null bytes, and warns if the
    resolved output is outside the input file's parent tree.

    Args:
        output_str: The raw --output argument string
        input_path: Path object of the input file

    Returns:
        Path object for the validated output

    Raises:
        SystemExit if the path contains null bytes or '..' components
    """
    # Reject null bytes
    if '\x00' in output_str:
        print("Error: Output path contains null bytes", file=sys.stderr)
        sys.exit(EXIT_INVALID_ARGS)

    # Reject path traversal components in the original string
    # Check each component of the path for literal '..'
    raw_path = Path(output_str)
    for part in raw_path.parts:
        if part == '..':
            print("Error: Output path contains '..' traversal components", file=sys.stderr)
            sys.exit(EXIT_INVALID_ARGS)

    # Writing outside the input's folder is allowed without comment: it is
    # the safe pattern that keeps outputs away from sources (#30)
    return raw_path.resolve()


def save_image_atomically(img, output_path, **save_kwargs):
    """Save img to a temp file beside output_path, then move it into place.

    A failed save never leaves a partial file at output_path, and never
    destroys what was there before. That matters when output_path is the
    source itself (--force).
    """
    output_path = Path(output_path)
    fd, temp_name = tempfile.mkstemp(dir=str(output_path.parent),
                                     prefix='.ipro_tmp_',
                                     suffix=output_path.suffix)
    os.close(fd)
    temp_path = Path(temp_name)
    try:
        img.save(temp_path, **save_kwargs)
        os.replace(temp_path, output_path)
    except BaseException:
        try:
            temp_path.unlink()
        except OSError:
            pass
        raise


def _same_path(a, b):
    """True if two paths name the same file or directory.

    Compares resolved paths, then falls back to os.path.samefile so that
    case-only differences on case-insensitive filesystems still match.
    """
    a, b = Path(a), Path(b)
    if a.resolve() == b.resolve():
        return True
    try:
        return a.exists() and b.exists() and os.path.samefile(a, b)
    except OSError:
        return False


def is_beside_source(output_dir, input_path):
    """True if output_dir is the folder that holds input_path."""
    return _same_path(output_dir, Path(input_path).parent)


def refuse_existing_overwrite(output_paths, explicit_output, force=False):
    """Exit if an output in a user-chosen --output folder already exists (#31).

    ipro's own default folders (converted/, resized-*/, rotated/) are
    overwritten on re-runs as before; a folder the user named may hold
    unrelated files, so overwriting there needs --force.
    """
    if force or not explicit_output:
        return
    existing = [Path(p) for p in output_paths if Path(p).exists()]
    if not existing:
        return
    for path in existing:
        print(f"Error: Output file already exists: {path}", file=sys.stderr)
    print("Choose another --output folder, add --prefix/--suffix, "
          "or pass --force to overwrite.", file=sys.stderr)
    sys.exit(EXIT_INVALID_ARGS)


def refuse_source_overwrite(output_path, input_path, force=False):
    """Exit with an error if output_path is the input file itself (#25).

    Writing a derivative over its own source destroys the original, so this
    is refused unless the user passes --force.
    """
    if force or not _same_path(output_path, input_path):
        return
    print(f"Error: Output path is the same as the input ({Path(input_path).name}).",
          file=sys.stderr)
    print("Use a different --output directory, add --prefix/--suffix, "
          "or pass --force to overwrite the original.", file=sys.stderr)
    sys.exit(EXIT_INVALID_ARGS)


def validate_name_affix(value, option):
    """Validate a --prefix/--suffix value and return it ('' when unset).

    Affixes become part of a filename, so path separators, null bytes and
    '.'/'..' are rejected.
    """
    if not value:
        return ''
    if any(c in value for c in ('/', '\\', '\x00')) or value in ('.', '..'):
        print(f"Error: --{option} must be plain filename text "
              f"(no '/', '\\', '..' or null bytes): {value!r}", file=sys.stderr)
        sys.exit(EXIT_INVALID_ARGS)
    return value


def resolve_output_dir(args_output, input_path, default_dir_name):
    """
    Resolve the output directory from CLI args, input path, and subcommand default.

    If args_output is provided, use it (with security validation).
    If the input is already in an ipro output directory (chaining), go up one
    level and create default_dir_name as a sibling.
    Otherwise, create default_dir_name next to the source file.

    Args:
        args_output: The --output argument value (str or None)
        input_path: Path object of the input file
        default_dir_name: Subcommand-specific default dir name (e.g., "converted")

    Returns:
        Path object for the output directory
    """
    if args_output:
        output_path = validate_output_path(args_output, input_path)
        # Reject if the original output path is a symlink (check before resolution)
        original_path = Path(args_output)
        if original_path.is_symlink():
            print("Error: Output directory is a symlink — refusing to write", file=sys.stderr)
            sys.exit(EXIT_INVALID_ARGS)
        return output_path
    elif is_ipro_output_dir(input_path.parent.name):
        # Chaining: place output as sibling of previous output dir
        return input_path.parent.parent / default_dir_name
    else:
        return input_path.parent / default_dir_name


def validate_input_file(filepath):
    """
    Validate that an input file exists, is within size limits, and return it as a Path.

    Checks: existence, symlink warning, file size limit.

    Args:
        filepath: String or Path to the input file

    Returns:
        Path object if file exists and passes validation

    Raises:
        SystemExit with EXIT_FILE_NOT_FOUND if file doesn't exist
        SystemExit with EXIT_INVALID_ARGS if file exceeds size limit
    """
    path = Path(filepath)
    if not path.exists():
        print(f"Error: File not found: {filepath}", file=sys.stderr)
        sys.exit(EXIT_FILE_NOT_FOUND)

    # Warn if input is a symlink (don't block — may be legitimate)
    if path.is_symlink():
        print(f"Warning: Input file is a symlink: {filepath}", file=sys.stderr)

    # Reject files exceeding size limit
    try:
        file_size = os.path.getsize(path)
        if file_size > MAX_INPUT_FILE_SIZE:
            size_mb = file_size / (1024 * 1024)
            limit_mb = MAX_INPUT_FILE_SIZE / (1024 * 1024)
            print(f"Error: File size ({size_mb:.0f} MB) exceeds limit ({limit_mb:.0f} MB): {filepath}",
                  file=sys.stderr)
            sys.exit(EXIT_INVALID_ARGS)
    except OSError:
        pass  # If we can't stat the file, let later operations handle it

    return path


def convert_to_srgb(img, output_mode=None):
    """
    Convert image to sRGB color profile if it has a different profile.

    Args:
        img: PIL Image object
        output_mode: Mode of the result (default: same mode as img)

    Returns:
        PIL Image object in sRGB color space
    """
    try:
        # Check if image has an ICC profile
        icc_profile = img.info.get('icc_profile')
        if icc_profile:
            # Create profile objects
            try:
                src_profile = ImageCms.ImageCmsProfile(io.BytesIO(icc_profile))
            except OSError:
                return img  # damaged profile: treat the image as untagged
            srgb_profile = ImageCms.createProfile('sRGB')

            # Convert to sRGB
            img = ImageCms.profileToProfile(
                img, src_profile, srgb_profile,
                outputMode=output_mode or img.mode
            )
    except ImageCms.PyCMSError:
        # If color management conversion fails, return the original image
        pass
    return img


def to_grayscale(img, keep_alpha=False):
    """
    Convert an image to 8-bit grayscale (#40).

    The embedded color profile is applied first, so brightness matches how
    the original is displayed. The result carries no ICC profile: an RGB
    profile is not valid in a single-channel file.

    Args:
        img: PIL Image object, already auto-oriented
        keep_alpha: Keep transparency (mode LA) instead of flattening it
            onto white

    Returns:
        PIL Image object in mode L, or LA if transparent and keep_alpha
    """
    alpha = None
    if 'A' in img.getbands() or 'transparency' in img.info:
        alpha = img.convert('RGBA').getchannel('A')

    # Drop alpha and palettes: color management needs plain channels
    if img.mode.startswith('I'):
        # 16-bit gray: Pillow would clip to 255 instead of scaling
        img = img.convert('I').point(lambda value: value * (1 / 256)).convert('L')
    elif img.mode in ('LA', '1'):
        img = img.convert('L')
    elif img.mode not in ('L', 'RGB', 'CMYK'):
        img = img.convert('RGB')

    gray = convert_to_srgb(img, output_mode='RGB').convert('L')
    # The PNG writer falls back to these if they are left in place
    gray.info.pop('icc_profile', None)
    gray.info.pop('transparency', None)

    if alpha is None:
        return gray
    if keep_alpha:
        gray.putalpha(alpha)
        return gray
    background = Image.new('L', gray.size, 255)
    background.paste(gray, mask=alpha)
    return background


def _strip_gps_from_exif(exif_data):
    """
    Remove GPS metadata (tag 34853/0x8825) from EXIF data.

    GPS data contains location information that is a privacy risk.
    This is stripped by default when EXIF is preserved during conversion.

    Args:
        exif_data: PIL Exif object

    Returns:
        PIL Exif object with GPS data removed, or original if no GPS present
    """
    GPS_IFD_TAG = 0x8825  # GPSInfo tag
    if exif_data and GPS_IFD_TAG in exif_data:
        del exif_data[GPS_IFD_TAG]
        return exif_data, True
    return exif_data, False


def convert_image(source_path, output_path, target_format, quality=DEFAULT_CONVERT_QUALITY, strip_exif=False, convert_to_srgb_profile=True,
                  keep_gps=False, grayscale=False):
    """
    Convert an image to a different format.

    Args:
        source_path: Path to source image
        output_path: Path for output image
        target_format: Target format (e.g., "jpeg", "png")
        quality: JPEG quality 1-100 (default: 80)
        strip_exif: If True, strip EXIF metadata from output
        convert_to_srgb_profile: If True, convert to sRGB color profile (default: True)
        keep_gps: If True, keep GPS data in preserved EXIF
        grayscale: If True, write a grayscale image (always color-managed)

    Returns:
        bool: True if successful, False otherwise
    """
    try:
        source_path = Path(source_path)
        output_path = Path(output_path)

        # Refuse to write through a symlink output path
        if output_path.exists() and output_path.is_symlink():
            print(f"Error: Output path is a symlink — refusing to write: {output_path}",
                  file=sys.stderr)
            return False

        with Image.open(source_path) as source_img:
            # Bake EXIF orientation into pixels before metadata can be lost (#24).
            # This must happen before the EXIF below is touched, since it reads
            # the Orientation tag from the same EXIF object.
            img = apply_exif_orientation(source_img)

            # Get EXIF data if we need to preserve it
            exif_data = None
            if not strip_exif:
                try:
                    exif_data = source_img.getexif()
                except Exception:
                    exif_data = None

                # Pixels are auto-oriented below, so the tag must not be kept
                # or viewers would rotate the image a second time
                if exif_data and EXIF_ORIENTATION_TAG in exif_data:
                    del exif_data[EXIF_ORIENTATION_TAG]

                # Strip GPS data by default when preserving EXIF (privacy protection)
                if exif_data and not keep_gps:
                    exif_data, gps_stripped = _strip_gps_from_exif(exif_data)
                    if gps_stripped:
                        print("Note: GPS metadata stripped from output (use --keep-gps to preserve)",
                              file=sys.stderr)

            is_jpeg = target_format.lower() in ('jpeg', 'jpg')
            if grayscale:
                img = to_grayscale(img, keep_alpha=not is_jpeg)
            else:
                # Convert to sRGB if requested
                if convert_to_srgb_profile:
                    img = convert_to_srgb(img)

                # Handle color mode conversion for JPEG output
                if is_jpeg:
                    img = ensure_rgb_for_jpeg(img)

            # Prepare save arguments
            save_kwargs = {}
            if target_format.lower() in ('jpeg', 'jpg'):
                save_kwargs['quality'] = quality
                save_kwargs['format'] = 'JPEG'
            elif target_format.lower() == 'png':
                save_kwargs['format'] = 'PNG'
            elif target_format.lower() == 'webp':
                save_kwargs['quality'] = quality
                save_kwargs['format'] = 'WEBP'

            # Add EXIF if preserving
            if exif_data and not strip_exif and target_format.lower() in ('jpeg', 'jpg'):
                save_kwargs['exif'] = exif_data

            # Embed sRGB ICC profile for better compatibility. Not in
            # single-channel files, where an RGB profile is invalid; WebP
            # always stores RGB
            single_channel = grayscale and target_format.lower() != 'webp'
            if convert_to_srgb_profile and not single_channel:
                srgb_profile = ImageCms.createProfile('sRGB')
                save_kwargs['icc_profile'] = ImageCms.ImageCmsProfile(srgb_profile).tobytes()

            # Ensure output directory exists
            output_path.parent.mkdir(parents=True, exist_ok=True)

            # Save the image
            save_image_atomically(img, output_path, **save_kwargs)

        return True

    except Image.DecompressionBombError:
        print(f"Error: Image exceeds pixel limit ({MAX_IMAGE_PIXELS:,} pixels) — "
              "possible decompression bomb", file=sys.stderr)
        return False
    except Exception:
        # save_image_atomically never leaves a partial output behind, and a
        # failed write over the source (--force) leaves the source intact
        return False


def rotate_image(source_path, output_path, degrees, quality=DEFAULT_ROTATE_QUALITY,
                 strip_exif=False, keep_gps=False):
    """
    Rotate an image clockwise by 90, 180 or 270 degrees.

    The image is auto-oriented from its EXIF Orientation tag first, so the
    rotation is relative to how the image is displayed. The output keeps the
    source format (MPO is written as JPEG). EXIF is preserved by default with
    the Orientation tag removed and GPS data stripped (as with convert).

    Args:
        source_path: Path to source image
        output_path: Path for output image
        degrees: Clockwise rotation: 90, 180 or 270
        quality: JPEG/WebP quality 1-100
        strip_exif: If True, write no EXIF metadata

    Returns:
        tuple: (width, height) of the rotated image

    Raises:
        ValueError: If degrees is not 90, 180 or 270, or the format is unsupported
        OSError: If the image cannot be read or written
    """
    if degrees not in ROTATION_TRANSPOSE:
        raise ValueError(f"Rotation must be 90, 180 or 270 degrees, got {degrees}")

    source_path = Path(source_path)
    output_path = Path(output_path)

    if output_path.exists() and output_path.is_symlink():
        raise OSError(f"Output path is a symlink — refusing to write: {output_path}")

    try:
        source_img = Image.open(source_path)
    except Image.DecompressionBombError:
        raise OSError(
            f"Image exceeds pixel limit ({MAX_IMAGE_PIXELS:,} pixels) — "
            "possible decompression bomb"
        )
    except Exception as e:
        raise OSError(f"Cannot read image: {source_path} ({e})") from e

    with source_img:
        save_format = ROTATE_SAVE_FORMATS.get(source_img.format)
        if save_format is None:
            raise ValueError(f"Unsupported format for rotate: {source_img.format}")

        # Auto-orient first (reads the Orientation tag), then rotate
        img = apply_exif_orientation(source_img)
        img = img.transpose(ROTATION_TRANSPOSE[degrees])

        save_kwargs = {'format': save_format}
        if save_format in ('JPEG', 'WEBP'):
            save_kwargs['quality'] = quality
        if save_format == 'JPEG':
            img = ensure_rgb_for_jpeg(img)

        icc_profile = source_img.info.get('icc_profile')
        if icc_profile:
            save_kwargs['icc_profile'] = icc_profile

        if not strip_exif:
            try:
                exif_data = source_img.getexif()
            except Exception:
                exif_data = None
            if exif_data:
                if EXIF_ORIENTATION_TAG in exif_data:
                    del exif_data[EXIF_ORIENTATION_TAG]
                if not keep_gps:
                    exif_data, gps_stripped = _strip_gps_from_exif(exif_data)
                    if gps_stripped:
                        print("Note: GPS metadata stripped from output "
                              "(use --keep-gps to preserve)", file=sys.stderr)
                if len(exif_data):
                    save_kwargs['exif'] = exif_data

        output_path.parent.mkdir(parents=True, exist_ok=True)
        save_image_atomically(img, output_path, **save_kwargs)

        return img.size


def parse_sizes(size_str):
    """Parse comma-separated list of sizes into integers.

    Enforces MAX_SIZES_COUNT to prevent unbounded resize operations.
    """
    try:
        sizes = [int(s.strip()) for s in size_str.split(',')]
        if any(s <= 0 for s in sizes):
            raise ValueError("Sizes must be positive integers")
        if len(sizes) > MAX_SIZES_COUNT:
            raise ValueError(
                f"Too many sizes ({len(sizes)}). Maximum is {MAX_SIZES_COUNT}"
            )
        return sizes
    except ValueError as e:
        raise argparse.ArgumentTypeError(f"Invalid size format: {e}")



DEFAULT_MIN_QUALITY = 70  # --max-size quality floor (#29)

_SIZE_UNITS = {'': 1, 'B': 1, 'K': 1024, 'KB': 1024, 'M': 1024 ** 2, 'MB': 1024 ** 2}


def parse_file_size(text):
    """Parse a file-size budget such as '500KB', '1.5MB' or '250000' to bytes.

    KB and MB are binary (1024), matching the KB that ipro reports.
    Raises ValueError for anything else, or for a size that is not positive.
    """
    match = re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*([A-Za-z]*)\s*', text or '')
    if not match:
        raise ValueError(f"invalid size: {text!r} (use e.g. 500KB or 1.5MB)")
    number, unit = match.groups()
    unit = unit.upper()
    if unit not in _SIZE_UNITS:
        raise ValueError(f"invalid size unit in {text!r} (use B, KB or MB)")
    size = int(float(number) * _SIZE_UNITS[unit])
    if size <= 0:
        raise ValueError(f"size must be greater than zero: {text!r}")
    return size


def _encode_jpeg(img, quality, icc_profile=None):
    buf = io.BytesIO()
    img.save(buf, 'JPEG', quality=quality, optimize=True, icc_profile=icc_profile)
    return buf.getvalue()


def encode_jpeg_within_budget(img, max_bytes, max_quality, min_quality,
                              icc_profile=None):
    """Encode img as JPEG at the highest quality whose size fits max_bytes.

    Searches qualities between min_quality and max_quality in memory
    (binary search, about log2(range) encodes). If even min_quality does
    not fit, returns the min_quality encoding.

    Returns:
        (data, quality, fits): JPEG bytes, the quality used, and whether
        the result is within max_bytes.
    """
    best = _encode_jpeg(img, max_quality, icc_profile)
    if len(best) <= max_bytes:
        return best, max_quality, True
    floor = _encode_jpeg(img, min_quality, icc_profile)
    if len(floor) > max_bytes:
        return floor, min_quality, False

    lo, lo_data, hi = min_quality, floor, max_quality  # lo fits, hi does not
    while hi - lo > 1:
        mid = (lo + hi) // 2
        data = _encode_jpeg(img, mid, icc_profile)
        if len(data) <= max_bytes:
            lo, lo_data = mid, data
        else:
            hi = mid
    return lo_data, lo, True


def write_bytes_atomically(data, output_path):
    """Write bytes to a temp file beside output_path, then move into place."""
    output_path = Path(output_path)
    fd, temp_name = tempfile.mkstemp(dir=str(output_path.parent),
                                     prefix='.ipro_tmp_',
                                     suffix=output_path.suffix)
    try:
        with os.fdopen(fd, 'wb') as fh:
            fh.write(data)
        os.replace(temp_name, output_path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def get_file_size_kb(filepath):
    """Get file size in KB."""
    return os.path.getsize(filepath) / 1024


def calculate_aspect_ratio(width, height):
    """
    Calculate aspect ratio as a reduced integer ratio string.

    Args:
        width: Image width in pixels
        height: Image height in pixels

    Returns:
        String in format "W:H" (e.g., "16:9", "4:3")
    """
    gcd = math.gcd(width, height)
    ratio_w = width // gcd
    ratio_h = height // gcd
    return f"{ratio_w}:{ratio_h}"


def classify_orientation(width, height):
    """
    Classify image orientation based on dimensions.

    Args:
        width: Image width in pixels
        height: Image height in pixels

    Returns:
        String: "square", "landscape", or "portrait"
    """
    if width == height:
        return "square"
    elif width > height:
        return "landscape"
    else:
        return "portrait"


def match_common_ratio(ratio_str):
    """
    Match a ratio string against common aspect ratios.

    Args:
        ratio_str: Ratio string in format "W:H" (e.g., "16:9")

    Returns:
        String: matched common ratio name or "none"
    """
    # Define common ratios with their standard names
    common_ratios = {
        "1:1": "1:1",
        "4:3": "4:3",
        "3:4": "3:4",
        "3:2": "3:2",
        "2:3": "2:3",
        "16:9": "16:9",
        "9:16": "9:16",
        "5:4": "5:4",
        "4:5": "4:5",
        "191:100": "1.91:1",  # Instagram landscape
    }

    return common_ratios.get(ratio_str, "none")


def extract_exif_data(filepath):
    """
    Extract EXIF metadata from an image file.

    Args:
        filepath: Path to image file

    Returns:
        Dictionary of EXIF data or None if no EXIF present
    """
    try:
        with Image.open(filepath) as img:
            exif = img.getexif()

            if not exif:
                return None

            # Convert to dictionary with tag names
            exif_dict = {}
            for tag_id, value in exif.items():
                tag_name = TAGS.get(tag_id, tag_id)
                exif_dict[tag_name] = value

            return exif_dict if exif_dict else None

    except Exception:
        return None


def format_exif_curated(exif_dict):
    """
    Format curated subset of EXIF data.

    Args:
        exif_dict: Dictionary of EXIF data

    Returns:
        Dictionary with curated EXIF fields using friendly names
    """
    if not exif_dict:
        return {}

    curated = {}

    # Date taken (prefer DateTimeOriginal, fall back to DateTime)
    if 'DateTimeOriginal' in exif_dict:
        curated['date_taken'] = exif_dict['DateTimeOriginal']
    elif 'DateTime' in exif_dict:
        curated['date_taken'] = exif_dict['DateTime']

    # Camera make and model
    if 'Make' in exif_dict:
        curated['camera_make'] = exif_dict['Make']
    if 'Model' in exif_dict:
        curated['camera_model'] = exif_dict['Model']

    # Orientation
    if 'Orientation' in exif_dict:
        curated['orientation'] = exif_dict['Orientation']

    # DPI/Resolution
    if 'XResolution' in exif_dict:
        curated['dpi_x'] = exif_dict['XResolution']
    if 'YResolution' in exif_dict:
        curated['dpi_y'] = exif_dict['YResolution']
    if 'ResolutionUnit' in exif_dict:
        curated['resolution_unit'] = exif_dict['ResolutionUnit']

    return curated


def get_format_extension(format_str):
    """
    Map Pillow format name to lowercase file extension.

    Args:
        format_str: Pillow format string (e.g., "JPEG", "PNG", "HEIF")

    Returns:
        String: lowercase extension with dot (e.g., ".jpg", ".png", ".heic")
    """
    # Normalize input to uppercase
    format_upper = format_str.upper()

    # Map common formats to preferred extensions
    format_map = {
        "JPEG": ".jpg",
        "MPO": ".jpg",
        "PNG": ".png",
        "HEIF": ".heic",
        "GIF": ".gif",
        "WEBP": ".webp",
        "TIFF": ".tiff",
        "BMP": ".bmp",
        "ICO": ".ico",
        "PPM": ".ppm",
        "DNG": ".dng",
    }

    return format_map.get(format_upper, f".{format_str.lower()}")


def format_exif_date_prefix(exif_date_str):
    """
    Convert EXIF date string to filename-safe prefix.

    Args:
        exif_date_str: EXIF format date string "YYYY:MM:DD HH:MM:SS"

    Returns:
        String: Filename prefix "YYYY-MM-DDTHHMMSS_" or None if invalid
    """
    if not exif_date_str:
        return None

    try:
        # EXIF format: "YYYY:MM:DD HH:MM:SS"
        # Target format: "YYYY-MM-DDTHHMMSS_"
        parts = exif_date_str.split(' ')
        if len(parts) != 2:
            return None

        date_part = parts[0]
        time_part = parts[1]

        # Validate date format: must be YYYY:MM:DD
        date_components = date_part.split(':')
        if len(date_components) != 3:
            return None
        # Check that all components are ASCII numeric (reject Unicode digits)
        for comp in date_components:
            if not comp.isascii() or not comp.isdigit():
                return None

        # Validate time format: must be HH:MM:SS
        time_components = time_part.split(':')
        if len(time_components) != 3:
            return None
        for comp in time_components:
            if not comp.isascii() or not comp.isdigit():
                return None

        formatted_date = date_part.replace(':', '-')  # YYYY:MM:DD -> YYYY-MM-DD
        formatted_time = time_part.replace(':', '')   # HH:MM:SS -> HHMMSS

        return f"{formatted_date}T{formatted_time}_"
    except Exception:
        return None


def build_renamed_filename(original, ext=None, date_prefix=None):
    """
    Build a new filename with optional extension change and date prefix.

    Args:
        original: Original filename (string or Path)
        ext: New extension (e.g., ".jpg") or None to keep original
        date_prefix: Date prefix to prepend (e.g., "2024-11-12T143000_") or None

    Returns:
        String: New filename
    """
    # Handle Path objects
    if isinstance(original, Path):
        original = original.name

    # Get basename without extension
    path = Path(original)
    stem = path.stem
    original_ext = path.suffix

    # Use new extension or keep original
    new_ext = ext if ext is not None else original_ext

    # Build new filename
    new_name = stem + new_ext

    # Add date prefix if provided
    if date_prefix:
        new_name = date_prefix + new_name

    return new_name


def get_image_format(filepath):
    """
    Get the actual image format from file content (not extension).

    Args:
        filepath: Path to image file

    Returns:
        String: Pillow format name (e.g., "JPEG", "PNG") or None if can't read
    """
    try:
        with Image.open(filepath) as img:
            return img.format
    except Exception:
        return None


def get_image_info(filepath):
    """
    Get comprehensive information about an image file.

    Args:
        filepath: Path to image file

    Returns:
        Dictionary containing image metadata
    """
    filepath = Path(filepath)

    # Open image
    with Image.open(filepath) as img:
        # Report displayed dimensions, honoring the EXIF Orientation tag
        width, height = get_oriented_size(img)
        image_format = img.format
        n_frames = getattr(img, 'n_frames', 1)

    # Calculate ratios and orientation
    ratio_raw = calculate_aspect_ratio(width, height)
    common_ratio = match_common_ratio(ratio_raw)
    orientation = classify_orientation(width, height)

    # Extract EXIF
    exif_data = extract_exif_data(filepath)
    has_exif = exif_data is not None and len(exif_data) > 0

    # Format curated EXIF
    exif_curated = format_exif_curated(exif_data) if has_exif else None

    # Get file metadata
    size_kb = get_file_size_kb(filepath)

    # Get creation date from EXIF if available
    creation_date = None
    if exif_curated and 'date_taken' in exif_curated:
        creation_date = exif_curated['date_taken']

    # Note: Full path disclosure in info output is intentional — this is a CLI tool
    # where the user already knows the file path. Not a security concern.
    return {
        'filename': filepath.name,
        'path': str(filepath.absolute()),
        'format': image_format,
        'frames': n_frames,
        'width': width,
        'height': height,
        'orientation': orientation,
        'ratio_raw': ratio_raw,
        'common_ratio': common_ratio,
        'size_kb': size_kb,
        'has_exif': has_exif,
        'exif': exif_curated,
        'exif_all': exif_data,
        'creation_date': creation_date,
    }


def resize_name_parts(input_path, source_format, prefix='', suffix=''):
    """Return (base_name, extension) for resize outputs.

    Output is always JPEG, so the source extension is kept only when the
    source is already JPEG-based (.JPG, .jpeg, .MPO); HEIC gets .jpg (#32).
    """
    input_path = Path(input_path)
    base_name = f"{prefix}{input_path.stem}{suffix}"
    if source_format in ('JPEG', 'MPO'):
        return base_name, input_path.suffix
    return base_name, '.jpg'


def resize_output_filename(base_name, extension, size, preserve_filename):
    """Filename for one resize output: {base}{ext} or {base}_{size}{ext}."""
    if preserve_filename:
        return f"{base_name}{extension}"
    return f"{base_name}_{size}{extension}"


def resize_image(input_path, output_dir, sizes, dimension='width', quality=DEFAULT_RESIZE_QUALITY,
                 preserve_filename=False, prefix='', suffix='',
                 max_size=None, min_quality=DEFAULT_MIN_QUALITY,
                 grayscale=False):
    """
    Resize an image to multiple sizes.

    Args:
        input_path: Path to input image
        output_dir: Directory for output images
        sizes: List of target sizes
        dimension: 'width' or 'height'
        quality: JPEG quality (1-100)
        preserve_filename: Omit the _{size} suffix (single size, own folder)
        prefix: Text to put before the basename (#31)
        suffix: Text to put after the basename, before any _{size} (#31)
        max_size: Optional byte budget; picks the highest quality between
            min_quality and quality that fits (#29)
        min_quality: Quality floor for max_size
        grayscale: If True, write single-channel grayscale JPEGs (#40)

    Returns:
        List of created files with metadata
    """
    # Open and validate image
    try:
        img = Image.open(input_path)
    except Image.DecompressionBombError:
        raise OSError(
            f"Image exceeds pixel limit ({MAX_IMAGE_PIXELS:,} pixels) — "
            "possible decompression bomb"
        )
    except Exception as e:
        raise OSError(f"Cannot read image: {input_path} ({e})") from e

    with img:
        # Remember the source format: exif_transpose returns a new image
        # whose .format is None
        source_format = img.format

        # Bake EXIF orientation into pixels before measuring or stripping
        # metadata, so outputs are upright and the size constraint lands on
        # the displayed axis (#24)
        img = apply_exif_orientation(img)

        # Get original (displayed) dimensions
        orig_width, orig_height = img.size

        # Once, before scaling: every size then works on a single channel
        icc_profile = None
        if grayscale:
            img = to_grayscale(img)
        else:
            # Outputs were read as sRGB but kept e.g. Display P3 values (#42).
            # Tag them only if a profile was really applied
            has_alpha = 'A' in img.getbands()
            converted = convert_to_srgb(img, None if has_alpha else 'RGB')
            if converted is not img:
                img = converted
                icc_profile = ImageCms.ImageCmsProfile(
                    ImageCms.createProfile('sRGB')).tobytes()

        # Prepare output
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)

        # Get base name and extension. Output is always JPEG, so keep the
        # source extension only when the source is already JPEG-based
        # (e.g. .JPG, .jpeg, .MPO); a HEIC source gets .jpg (#32)
        base_name, extension = resize_name_parts(input_path, source_format,
                                                 prefix, suffix)

        created_files = []
        skipped_sizes = []

        # Process each size
        for size in sizes:
            # Calculate new dimensions
            if dimension == 'width':
                if size > orig_width:
                    skipped_sizes.append((size, f"original is only {orig_width}px wide"))
                    continue
                new_width = size
                new_height = int((size / orig_width) * orig_height)
            elif dimension == 'height':
                if size > orig_height:
                    skipped_sizes.append((size, f"original is only {orig_height}px tall"))
                    continue
                new_height = size
                new_width = int((size / orig_height) * orig_width)
            else:  # long edge (#28): scale whichever displayed side is longer
                long_edge = max(orig_width, orig_height)
                if size > long_edge:
                    skipped_sizes.append((size, f"original's long edge is only {long_edge}px"))
                    continue
                if orig_width >= orig_height:
                    new_width = size
                    new_height = int((size / orig_width) * orig_height)
                else:
                    new_height = size
                    new_width = int((size / orig_height) * orig_width)

            # Resize image using high-quality Lanczos resampling
            resized_img = img.resize((new_width, new_height), Image.Resampling.LANCZOS)

            # Prepare output filename
            output_filename = resize_output_filename(
                base_name, extension, size, preserve_filename)
            output_path = output_dir / output_filename

            # Refuse to write through a symlink output path
            if output_path.exists() and output_path.is_symlink():
                print(f"Error: Output path is a symlink — refusing to write: {output_path}",
                      file=sys.stderr)
                continue

            # Strip EXIF by converting to RGB if needed and not saving exif
            if not grayscale:
                resized_img = ensure_rgb_for_jpeg(resized_img)

            # Save without EXIF data
            file_info = {}
            if max_size:
                data, used_quality, fits = encode_jpeg_within_budget(
                    resized_img, max_size, max_quality=quality,
                    min_quality=min_quality, icc_profile=icc_profile)
                write_bytes_atomically(data, output_path)
                file_info = {'quality': used_quality, 'over_budget': not fits}
            else:
                resized_img.save(output_path, 'JPEG', quality=quality, optimize=True,
                                 icc_profile=icc_profile)

            # Get file size
            file_size = get_file_size_kb(output_path)

            created_files.append({
                'path': output_path,
                'filename': output_filename,
                'width': new_width,
                'height': new_height,
                'size_kb': file_size,
                **file_info,
            })

    return created_files, skipped_sizes


def extract_frames(input_path, output_dir):
    """
    Extract individual frames from a multi-frame image file.

    Supports MPO, animated GIF, APNG, animated WebP, and multi-page TIFF.

    Args:
        input_path: Path to input image
        output_dir: Directory for output frame files

    Returns:
        List of dicts with path, filename, width, height, size_kb for each frame
    """
    input_path = Path(input_path)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    base_name = input_path.stem

    try:
        img = Image.open(input_path)
    except Image.DecompressionBombError:
        raise OSError(
            f"Image exceeds pixel limit ({MAX_IMAGE_PIXELS:,} pixels) — "
            "possible decompression bomb"
        )
    except Exception as e:
        raise OSError(f"Cannot read image: {input_path} ({e})") from e

    with img:
        n_frames = getattr(img, 'n_frames', 1)
        image_format = img.format
        pad_width = len(str(n_frames))
        if pad_width < 3:
            pad_width = 3

        # Determine output extension based on format
        if image_format in ('MPO', 'JPEG'):
            out_ext = '.jpg'
            save_format = 'JPEG'
        elif image_format == 'PNG' or image_format == 'APNG':
            out_ext = '.png'
            save_format = 'PNG'
        elif image_format == 'GIF':
            out_ext = '.png'  # Save GIF frames as PNG to preserve quality
            save_format = 'PNG'
        elif image_format == 'WEBP':
            out_ext = '.png'  # Save WebP frames as PNG to preserve quality
            save_format = 'PNG'
        elif image_format == 'TIFF':
            out_ext = '.tiff'
            save_format = 'TIFF'
        else:
            out_ext = '.png'
            save_format = 'PNG'

        created_files = []

        for frame_idx in range(n_frames):
            img.seek(frame_idx)

            # Build output filename with zero-padded numbering
            frame_num = str(frame_idx + 1).zfill(pad_width)
            output_filename = f"{base_name}_{frame_num}{out_ext}"
            output_path = output_dir / output_filename

            # Refuse to write through a symlink output path
            if output_path.exists() and output_path.is_symlink():
                print(f"Error: Output path is a symlink — refusing to write: {output_path}",
                      file=sys.stderr)
                continue

            # Copy the frame and bake in its EXIF orientation, since frames
            # are saved without EXIF (#24)
            frame_img = apply_exif_orientation(img.copy())

            # Convert to RGB for JPEG output
            if save_format == 'JPEG':
                frame_img = ensure_rgb_for_jpeg(frame_img)

            # Save frame
            save_kwargs = {'format': save_format}
            if save_format == 'JPEG':
                save_kwargs['quality'] = DEFAULT_CONVERT_QUALITY
                save_kwargs['optimize'] = True

            frame_img.save(output_path, **save_kwargs)

            file_size = get_file_size_kb(output_path)
            width, height = frame_img.size

            created_files.append({
                'path': output_path,
                'filename': output_filename,
                'width': width,
                'height': height,
                'size_kb': file_size,
            })

    return created_files


def serialize_exif_value(value):
    """Convert EXIF values to JSON-serializable types."""
    if isinstance(value, IFDRational):
        # Convert IFDRational to float
        return float(value)
    elif isinstance(value, bytes):
        # Convert bytes to string
        try:
            return value.decode('utf-8', errors='ignore')
        except Exception:
            return str(value)
    elif isinstance(value, (tuple, list)):
        # Recursively handle tuples and lists
        return [serialize_exif_value(v) for v in value]
    elif isinstance(value, dict):
        # Recursively handle dicts
        return {k: serialize_exif_value(v) for k, v in value.items()}
    else:
        # Return as-is for JSON-serializable types
        return value


def _format_info_json(info, args):
    """Format image info as JSON and print it.

    Args:
        info: Dictionary from get_image_info()
        args: Parsed CLI arguments (uses exif_all flag)
    """
    output_data = {
        'filename': info['filename'],
        'path': info['path'],
        'format': info['format'],
        'frames': info['frames'],
        'width': info['width'],
        'height': info['height'],
        'orientation': info['orientation'],
        'ratio_raw': info['ratio_raw'],
        'common_ratio': info['common_ratio'],
        'size_kb': round(info['size_kb'], 2),
        'has_exif': info['has_exif'],
        'creation_date': info['creation_date'] if info['creation_date'] else None,
    }

    # Add EXIF data based on flags (serialize for JSON compatibility)
    if args.exif_all and info['exif_all']:
        output_data['exif'] = {k: serialize_exif_value(v) for k, v in info['exif_all'].items()}
    elif info['exif']:
        output_data['exif'] = {k: serialize_exif_value(v) for k, v in info['exif'].items()}
    else:
        output_data['exif'] = None

    print(json.dumps(output_data))


def _format_info_csv(info):
    """Format image info as a single CSV line and print it.

    Args:
        info: Dictionary from get_image_info()
    """
    fields = [
        info['filename'],
        info['format'],
        str(info['frames']),
        str(info['width']),
        str(info['height']),
        info['orientation'],
        info['ratio_raw'],
        info['common_ratio'],
        f"{info['size_kb']:.2f}",
        info['creation_date'] if info['creation_date'] else ''
    ]
    print(','.join(fields))


def _format_info_human(info, args):
    """Format image info as human-readable text and print it.

    Args:
        info: Dictionary from get_image_info()
        args: Parsed CLI arguments (uses exif, exif_all flags)
    """
    print(f"File: {info['filename']}")
    print(f"Path: {info['path']}")
    print(f"Format: {info['format']}")
    if info['frames'] > 1:
        print(f"Frames: {info['frames']}")
    print(f"Dimensions: {info['width']}x{info['height']}")
    print(f"Orientation: {info['orientation']}")
    print(f"Aspect Ratio: {info['ratio_raw']}", end='')
    if info['common_ratio'] != 'none':
        print(f" ({info['common_ratio']})")
    else:
        print()
    print(f"File Size: {info['size_kb']:.2f} KB")
    print(f"EXIF Present: {'Yes' if info['has_exif'] else 'No'}")

    # Show EXIF data if requested or if present
    if (args.exif or args.exif_all) and info['has_exif']:
        print("\nEXIF Data:")
        if args.exif_all and info['exif_all']:
            for key, value in info['exif_all'].items():
                print(f"  {key}: {value}")
        elif info['exif']:
            for key, value in info['exif'].items():
                formatted_key = key.replace('_', ' ').title()
                print(f"  {formatted_key}: {value}")


def cmd_info(args):
    """Handle the info subcommand."""
    input_path = validate_input_file(args.file)

    # Try to get image info
    try:
        info = get_image_info(input_path)
    except Image.DecompressionBombError:
        print(f"Error: Image exceeds pixel limit ({MAX_IMAGE_PIXELS:,} pixels) — "
              "possible decompression bomb", file=sys.stderr)
        sys.exit(EXIT_UNSUPPORTED_FORMAT)
    except Exception as e:
        # If Pillow can't open it, it's unsupported or corrupt
        print(f"Error: Unsupported or unreadable image format: {args.file}", file=sys.stderr)
        sys.exit(EXIT_UNSUPPORTED_FORMAT)

    # Determine output format
    if args.json:
        _format_info_json(info, args)
    elif args.short:
        _format_info_csv(info)
    else:
        _format_info_human(info, args)

    # Return input path for chaining (info is read-only, passes through)
    return [str(input_path)]


def cmd_resize(args):
    """Handle the resize subcommand."""
    input_path = validate_input_file(args.file)

    # Validate it's a JPEG, MPO or HEIF/HEIC (content-based check)
    image_format = get_image_format(input_path)
    if image_format not in RESIZE_INPUT_FORMATS:
        print(f"Error: Unsupported format. Resize supports JPEG, MPO and HEIF/HEIC formats.", file=sys.stderr)
        print(f"Supported extensions: .jpg, .jpeg, .JPG, .JPEG, .MPO, .heic, .HEIC, .heif", file=sys.stderr)
        sys.exit(EXIT_UNSUPPORTED_FORMAT)

    # Determine dimension and sizes
    long_edge = getattr(args, 'long_edge', None)
    if long_edge and (args.width or args.height):
        print("Error: --long-edge cannot be combined with --width or --height",
              file=sys.stderr)
        sys.exit(EXIT_INVALID_ARGS)
    if args.width and args.height:
        print("Error: Cannot specify both --width and --height", file=sys.stderr)
        sys.exit(EXIT_INVALID_ARGS)
    elif long_edge:
        dimension = 'long'
        sizes = parse_sizes(long_edge)
    elif args.width:
        dimension = 'width'
        sizes = parse_sizes(args.width)
    elif args.height:
        dimension = 'height'
        sizes = parse_sizes(args.height)
    else:
        print("Error: Must specify --width, --height or --long-edge", file=sys.stderr)
        sys.exit(EXIT_INVALID_ARGS)

    # Validate quality
    if not (1 <= args.quality <= 100):
        print("Error: Quality must be between 1-100", file=sys.stderr)
        sys.exit(EXIT_INVALID_ARGS)

    prefix = validate_name_affix(getattr(args, 'prefix', ''), 'prefix')
    suffix = validate_name_affix(getattr(args, 'suffix', ''), 'suffix')

    # File-size budget (#29)
    max_size = None
    min_quality = getattr(args, 'min_quality', None)
    if getattr(args, 'max_size', None):
        try:
            max_size = parse_file_size(args.max_size)
        except ValueError as e:
            print(f"Error: --max-size: {e}", file=sys.stderr)
            sys.exit(EXIT_INVALID_ARGS)
        if min_quality is None:
            min_quality = min(DEFAULT_MIN_QUALITY, args.quality)
        if not (1 <= min_quality <= args.quality):
            print(f"Error: --min-quality must be between 1 and --quality "
                  f"({args.quality}), got {min_quality}", file=sys.stderr)
            sys.exit(EXIT_INVALID_ARGS)
    elif min_quality is not None:
        print("Error: --min-quality only applies with --max-size", file=sys.stderr)
        sys.exit(EXIT_INVALID_ARGS)

    # Get image dimensions for output
    try:
        with Image.open(input_path) as img:
            orig_width, orig_height = get_oriented_size(img)
    except Exception as e:
        print(f"Error: Cannot read image: {input_path}", file=sys.stderr)
        sys.exit(EXIT_READ_ERROR)

    # Resolve output directory
    dir_name = get_resize_dir_name(sizes, dimension)
    output_dir = resolve_output_dir(args.output, input_path, dir_name)

    # Print processing info
    print(f"Processing: {input_path.name} ({orig_width}x{orig_height})")
    print(f"Output directory: {output_dir}")
    print()

    # Refuse to clobber existing files in a folder the user named (#31)
    preserve = len(sizes) == 1 and not is_beside_source(output_dir, input_path)
    base_name, extension = resize_name_parts(input_path, image_format,
                                             prefix, suffix)
    limit = {'width': orig_width, 'height': orig_height,
             'long': max(orig_width, orig_height)}[dimension]
    planned = [output_dir / resize_output_filename(base_name, extension, size,
                                                   preserve)
               for size in sizes if size <= limit]
    refuse_existing_overwrite(planned, args.output,
                              force=getattr(args, 'force', False))

    # Process the image
    try:
        created_files, skipped_sizes = resize_image(
            input_path,
            output_dir,
            sizes,
            dimension=dimension,
            quality=args.quality,
            # A single size keeps the plain name only in a folder of its own.
            # Beside the source, the _{size} suffix keeps the original from
            # being overwritten (#25, #31)
            preserve_filename=preserve,
            prefix=prefix,
            suffix=suffix,
            max_size=max_size,
            min_quality=min_quality,
            grayscale=getattr(args, 'grayscale', False),
        )
    except OSError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(EXIT_READ_ERROR)

    # Print results
    for file_info in created_files:
        quality_note = (f"q{file_info['quality']}, "
                        if 'quality' in file_info else "")
        print(f"✓ Created: {file_info['filename']} "
              f"({file_info['width']}x{file_info['height']}, "
              f"{quality_note}{file_info['size_kb']:.0f} KB)")
        if file_info.get('over_budget'):
            print(f"⚠ {file_info['filename']}: {file_info['size_kb']:.0f} KB at "
                  f"q{file_info['quality']} is over the {max_size / 1024:.0f} KB "
                  f"budget (--min-quality {min_quality} is the floor)",
                  file=sys.stderr)

    # Print warnings for skipped sizes
    if skipped_sizes:
        print()
        for size, reason in skipped_sizes:
            print(f"⚠ Skipped {size}px: {reason}")

    # Print summary
    print()
    if created_files:
        print(f"Successfully created {len(created_files)} image(s) from {input_path.name}")
    else:
        print(f"Warning: No images created (all sizes would require upscaling)")

    # Return list of created file paths for chaining
    return [str(f['path']) for f in created_files]


def cmd_rename(args):
    """Handle the rename subcommand."""
    input_path = validate_input_file(args.file)

    # Check if at least one action flag is provided
    if not args.ext and not args.prefix_exif_date:
        print("Error: At least one action flag (--ext or --prefix-exif-date) is required",
              file=sys.stderr)
        sys.exit(EXIT_INVALID_ARGS)

    # Try to read the image format
    image_format = get_image_format(input_path)
    if image_format is None:
        print(f"Error: Cannot read image: {input_path}", file=sys.stderr)
        sys.exit(EXIT_READ_ERROR)

    # Determine new extension if --ext flag is set
    new_ext = None
    if args.ext:
        new_ext = get_format_extension(image_format)

    # Determine date prefix if --prefix-exif-date flag is set
    date_prefix = None
    if args.prefix_exif_date:
        # Extract EXIF data
        exif_data = extract_exif_data(input_path)
        curated = format_exif_curated(exif_data)

        if curated and 'date_taken' in curated:
            date_prefix = format_exif_date_prefix(curated['date_taken'])
        else:
            # No EXIF date - skip with warning
            print(f"Warning: No EXIF date found in {input_path.name}, skipping",
                  file=sys.stderr)
            # If only --prefix-exif-date was requested, return input (passthrough)
            if not args.ext:
                return [str(input_path)]
            # Otherwise continue with just the extension change

    # Build new filename
    new_filename = build_renamed_filename(
        input_path.name,
        ext=new_ext,
        date_prefix=date_prefix
    )

    # Determine output directory
    output_dir = resolve_output_dir(args.output, input_path, "renamed")
    output_dir.mkdir(parents=True, exist_ok=True)

    # Build output path
    output_path = output_dir / new_filename

    # Check if source and destination are the same
    if input_path.resolve() == output_path.resolve():
        # Nothing to do - file already has correct name
        print(f"No change needed: {input_path.name}")
        return [str(input_path)]

    # Handle case-insensitive filesystems (macOS, Windows)
    # If the paths differ only by case, we need to use a temp file
    try:
        if output_path.exists() and os.path.samefile(input_path, output_path):
            # Same file on case-insensitive filesystem - rename via temp file
            # Use tempfile.mkstemp for unpredictable temp filename (L1 security fix)
            fd, temp_name = tempfile.mkstemp(
                dir=str(output_path.parent),
                prefix='.ipro_tmp_',
                suffix=output_path.suffix
            )
            temp_path = Path(temp_name)
            try:
                os.close(fd)
                shutil.copy2(input_path, temp_path)
                os.remove(input_path)
                shutil.move(str(temp_path), str(output_path))
            except Exception:
                # Clean up temp file on failure
                if temp_path.exists():
                    try:
                        temp_path.unlink()
                    except OSError:
                        pass
                raise
            print(f"Created: {output_path}")
            return [str(output_path)]
    except OSError:
        pass  # Files are different, proceed normally

    # Warn if output file already exists (preserves backward compatibility)
    if output_path.exists():
        print(f"Warning: Overwriting existing file: {output_path}", file=sys.stderr)

    # Copy the file (non-destructive)
    shutil.copy2(input_path, output_path)

    # Print success message
    print(f"Created: {output_path}")

    # Return output path for chaining
    return [str(output_path)]


def cmd_convert(args):
    """Handle the convert subcommand."""
    input_path = validate_input_file(args.file)

    # Validate format option
    if not is_supported_output_format(args.format):
        print(f"Error: Unsupported output format: {args.format}", file=sys.stderr)
        print(f"Supported formats: {', '.join(sorted(set(SUPPORTED_OUTPUT_FORMATS.keys())))}",
              file=sys.stderr)
        sys.exit(EXIT_INVALID_ARGS)

    # Validate quality
    if args.quality < 1 or args.quality > 100:
        print(f"Error: Quality must be between 1-100, got {args.quality}", file=sys.stderr)
        sys.exit(EXIT_INVALID_ARGS)

    # Try to read the image to verify it's valid
    image_format = get_image_format(input_path)
    if image_format is None:
        print(f"Error: Cannot read image: {input_path}", file=sys.stderr)
        sys.exit(EXIT_READ_ERROR)

    # Warn if multi-frame image — only the primary frame will be converted
    try:
        with Image.open(input_path) as img:
            n_frames = getattr(img, 'n_frames', 1)
            if n_frames > 1:
                print(f"Warning: {input_path.name} contains {n_frames} frames; "
                      f"only the primary frame will be converted. "
                      f"Use 'extract' to export all frames.",
                      file=sys.stderr)
    except Exception:
        pass

    # Determine output path
    output_dir = resolve_output_dir(args.output, input_path, "converted")
    target_ext = get_target_extension(args.format)
    prefix = validate_name_affix(getattr(args, 'prefix', ''), 'prefix')
    suffix = validate_name_affix(getattr(args, 'suffix', ''), 'suffix')
    output_filename = f"{prefix}{input_path.stem}{suffix}{target_ext}"
    output_path = output_dir / output_filename

    refuse_source_overwrite(output_path, input_path, force=getattr(args, 'force', False))
    refuse_existing_overwrite([output_path], args.output,
                              force=getattr(args, 'force', False))

    # Check if output file already exists
    if output_path.exists():
        print(f"Warning: Overwriting existing file: {output_path}", file=sys.stderr)

    # Create output directory if needed
    output_dir.mkdir(parents=True, exist_ok=True)

    # Convert the image
    success = convert_image(
        input_path,
        output_path,
        args.format,
        quality=args.quality,
        strip_exif=args.strip_exif,
        keep_gps=getattr(args, 'keep_gps', False),
        grayscale=getattr(args, 'grayscale', False),
    )

    if success:
        print(f"Created: {output_path}")
        return [str(output_path)]
    else:
        print(f"Error: Failed to convert image", file=sys.stderr)
        sys.exit(EXIT_READ_ERROR)


def cmd_extract(args):
    """Handle the extract subcommand."""
    input_path = validate_input_file(args.file)

    # Resolve output directory
    output_dir = resolve_output_dir(args.output, input_path, "extracted")

    # Check frame count
    try:
        with Image.open(input_path) as img:
            n_frames = getattr(img, 'n_frames', 1)
    except Exception as e:
        print(f"Error: Cannot read image: {input_path}", file=sys.stderr)
        sys.exit(EXIT_READ_ERROR)

    if n_frames == 1:
        print(f"Note: {input_path.name} contains only 1 frame.")

    # Extract frames
    try:
        created_files = extract_frames(input_path, output_dir)
    except OSError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(EXIT_READ_ERROR)

    # Print results
    for file_info in created_files:
        print(f"Created: {file_info['filename']} "
              f"({file_info['width']}x{file_info['height']}, "
              f"{file_info['size_kb']:.0f} KB)")

    # Print summary
    print()
    print(f"Extracted {len(created_files)} frame(s) from {input_path.name}")

    # Return list of created file paths for chaining
    return [str(f['path']) for f in created_files]


def cmd_rotate(args):
    """Handle the rotate subcommand."""
    input_path = validate_input_file(args.file)

    if not (1 <= args.quality <= 100):
        print(f"Error: Quality must be between 1-100, got {args.quality}", file=sys.stderr)
        sys.exit(EXIT_INVALID_ARGS)

    image_format = get_image_format(input_path)
    if image_format is None:
        print(f"Error: Cannot read image: {input_path}", file=sys.stderr)
        sys.exit(EXIT_READ_ERROR)
    if image_format not in ROTATE_SAVE_FORMATS:
        print(f"Error: Unsupported format for rotate: {image_format}. "
              f"Rotate supports JPEG, MPO, PNG and WebP.", file=sys.stderr)
        print("Use 'convert' first, e.g.: "
              "ipro convert <file> --format jpeg + rotate --degrees 90", file=sys.stderr)
        sys.exit(EXIT_UNSUPPORTED_FORMAT)

    # Warn if multi-frame image — only the primary frame will be rotated
    try:
        with Image.open(input_path) as img:
            n_frames = getattr(img, 'n_frames', 1)
        if n_frames > 1:
            print(f"Warning: {input_path.name} contains {n_frames} frames; "
                  f"only the primary frame will be rotated. "
                  f"Use 'extract' to export all frames.",
                  file=sys.stderr)
    except Exception:
        pass

    output_dir = resolve_output_dir(args.output, input_path, "rotated")
    output_path = output_dir / input_path.name

    refuse_source_overwrite(output_path, input_path, force=getattr(args, 'force', False))
    refuse_existing_overwrite([output_path], args.output,
                              force=getattr(args, 'force', False))

    if output_path.exists():
        print(f"Warning: Overwriting existing file: {output_path}", file=sys.stderr)

    try:
        width, height = rotate_image(
            input_path,
            output_path,
            args.degrees,
            quality=args.quality,
            strip_exif=args.strip_exif,
            keep_gps=getattr(args, 'keep_gps', False),
        )
    except (OSError, ValueError) as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(EXIT_READ_ERROR)

    print(f"Created: {output_path} ({width}x{height}, rotated {args.degrees}° clockwise)")
    return [str(output_path)]


def main():
    """Main entry point for ipro CLI."""
    # Save current directory to restore after processing
    original_dir = os.getcwd()

    try:
        _main_impl()
    finally:
        # Restore original directory
        os.chdir(original_dir)


def _create_parser():
    """Create and return the argument parser with all subcommands.

    This is extracted from _main_impl() so the parser can be reused
    for chain execution (parsing each segment independently).

    Returns:
        argparse.ArgumentParser with all subcommand parsers configured.
    """
    parser = argparse.ArgumentParser(
        description='ipro - Command-line tool for responsive image processing',
        epilog=(
            'Use "ipro <command> --help" for more information about a command.\n'
            'Chain commands with +: ipro resize img.jpg --width 300 + convert --format webp\n'
            '                       ipro resize img.jpg --width 1080 + rotate --degrees 90\n'
            '\n'
            'All commands honor EXIF orientation (e.g. iPhone portrait photos): images are\n'
            'auto-oriented before processing, so outputs are upright even without EXIF.'
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    parser.add_argument('--version', '-v', action='version', version=f'ipro {__version__}')

    # Create subparsers for different commands
    subparsers = parser.add_subparsers(dest='command', help='Available commands')

    _add_info_parser(subparsers)
    _add_resize_parser(subparsers)
    _add_rename_parser(subparsers)
    _add_convert_parser(subparsers)
    _add_extract_parser(subparsers)
    _add_rotate_parser(subparsers)

    return parser


def _add_info_parser(subparsers):
    """Add the info subcommand parser."""
    info_parser = subparsers.add_parser(
        'info',
        help='Display image information and metadata',
        description='Inspect an image file and report metadata, orientation, and aspect ratio. '
                    'Dimensions and orientation honor EXIF orientation (as displayed).'
    )
    info_parser.add_argument('file', help='Path to image file')
    info_parser.add_argument('--json', action='store_true', help='Output in JSON format')
    info_parser.add_argument('--short', action='store_true', help='Output as a single CSV line')
    info_parser.add_argument('--exif', action='store_true', help='Show curated EXIF metadata')
    info_parser.add_argument('--exif-all', action='store_true', help='Show all EXIF metadata tags')
    info_parser.set_defaults(func=cmd_info)


AFFIX_OPTIONS = ('--prefix', '--suffix')


def join_affix_values(argv):
    """Join '--suffix -web' into '--suffix=-web' before argparse sees it.

    Affixes such as '-web' start with a dash, which argparse would otherwise
    read as an unknown option.
    """
    joined = []
    i = 0
    while i < len(argv):
        if argv[i] in AFFIX_OPTIONS and i + 1 < len(argv):
            joined.append(f"{argv[i]}={argv[i + 1]}")
            i += 2
        else:
            joined.append(argv[i])
            i += 1
    return joined


def _add_affix_arguments(parser):
    """Add --prefix/--suffix output naming options (#31)."""
    parser.add_argument('--prefix', default='',
                        help="Text to add before the output basename (e.g. 'blog-')")
    parser.add_argument('--suffix', default='',
                        help="Text to add after the output basename (e.g. '-web')")


def _add_keep_gps_argument(parser):
    """Add --keep-gps: keep GPS location in preserved EXIF (default: strip)."""
    parser.add_argument('--keep-gps', action='store_true',
                        help='Keep GPS location in the output EXIF (stripped by default; '
                             'ignored with --strip-exif)')


def _add_force_argument(parser):
    """Add --force, which allows overwriting the source file (#25)."""
    parser.add_argument('--force', action='store_true',
                        help='Allow overwriting existing files, including the source')


def _add_grayscale_argument(parser):
    """Add --grayscale (#40)."""
    parser.add_argument('--grayscale', action='store_true',
                        help='Write the output in grayscale (black and white)')


def _add_resize_parser(subparsers):
    """Add the resize subcommand parser."""
    resize_parser = subparsers.add_parser(
        'resize',
        help='Resize images to multiple dimensions',
        description='Resize an image to multiple widths or heights while maintaining aspect ratio. '
                    'EXIF orientation is applied first, so --width/--height refer to the '
                    'displayed image and outputs are upright (EXIF is stripped).'
    )
    resize_parser.add_argument('--width', type=str,
                               help='Comma-separated list of target widths (e.g., 300,600,900)')
    resize_parser.add_argument('--height', type=str,
                               help='Comma-separated list of target heights (e.g., 400,800)')
    resize_parser.add_argument('--long-edge', type=str,
                               help='Comma-separated sizes for the longer side, portrait or '
                                    'landscape (e.g., 2500)')
    resize_parser.add_argument('file', help='Path to input image file')
    resize_parser.add_argument('--output', default=None,
                               help='Output directory (default: resized-{size}{w|h}/ or resized/)')
    resize_parser.add_argument('--quality', type=int, default=DEFAULT_RESIZE_QUALITY,
                               help=f'JPEG quality 1-100 (default: {DEFAULT_RESIZE_QUALITY}); '
                                    'the ceiling when --max-size is set')
    resize_parser.add_argument('--max-size', default=None,
                               help='File-size budget per output, e.g. 500KB or 1.5MB '
                                    '(KB = 1024 bytes); picks the highest quality that fits')
    resize_parser.add_argument('--min-quality', type=int, default=None,
                               help=f'Lowest quality --max-size may use (default: '
                                    f'{DEFAULT_MIN_QUALITY}); if it still does not fit, '
                                    'the file is written at this quality with a warning')
    _add_grayscale_argument(resize_parser)
    _add_affix_arguments(resize_parser)
    _add_force_argument(resize_parser)
    resize_parser.set_defaults(func=cmd_resize)


def _add_rename_parser(subparsers):
    """Add the rename subcommand parser."""
    rename_parser = subparsers.add_parser(
        'rename',
        help='Rename image files based on format or EXIF data',
        description='Rename images by correcting extensions or adding EXIF date prefixes'
    )
    rename_parser.add_argument('file', help='Path to image file')
    rename_parser.add_argument('--ext', action='store_true',
                               help='Correct file extension based on actual image format')
    rename_parser.add_argument('--prefix-exif-date', action='store_true',
                               help='Prepend EXIF date to filename (format: YYYY-MM-DDTHHMMSS_)')
    rename_parser.add_argument('--output', help='Output directory (default: renamed/)')
    rename_parser.set_defaults(func=cmd_rename)


def _add_convert_parser(subparsers):
    """Add the convert subcommand parser."""
    convert_parser = subparsers.add_parser(
        'convert',
        help='Convert images between formats',
        description='Convert images to different formats (e.g., HEIC to JPEG). '
                    'EXIF orientation is applied to the pixels, so output is upright '
                    'with or without --strip-exif.'
    )
    convert_parser.add_argument('file', help='Path to source image file')
    convert_parser.add_argument('--format', '-f', required=True,
                                help='Target format (jpeg, jpg, png, webp)')
    convert_parser.add_argument('--output', default=None,
                                help='Output directory (default: converted/)')
    convert_parser.add_argument('--quality', type=int, default=DEFAULT_CONVERT_QUALITY,
                                help=f'JPEG quality 1-100 (default: {DEFAULT_CONVERT_QUALITY})')
    convert_parser.add_argument('--strip-exif', action='store_true',
                                help='Remove EXIF metadata from output (image stays upright)')
    _add_grayscale_argument(convert_parser)
    _add_keep_gps_argument(convert_parser)
    _add_affix_arguments(convert_parser)
    _add_force_argument(convert_parser)
    convert_parser.set_defaults(func=cmd_convert)


def _add_extract_parser(subparsers):
    """Add the extract subcommand parser."""
    extract_parser = subparsers.add_parser(
        'extract',
        help='Extract frames from multi-frame images',
        description='Export individual frames from multi-frame image formats '
                    '(MPO, animated GIF, APNG, animated WebP, multi-page TIFF). '
                    'Frames are auto-oriented from EXIF orientation.'
    )
    extract_parser.add_argument('file', help='Path to image file')
    extract_parser.add_argument('--output', default=None,
                                help='Output directory (default: extracted/)')
    extract_parser.set_defaults(func=cmd_extract)


def _add_rotate_parser(subparsers):
    """Add the rotate subcommand parser."""
    rotate_parser = subparsers.add_parser(
        'rotate',
        help='Rotate images clockwise by 90, 180 or 270 degrees',
        description='Rotate an image clockwise in 90-degree increments. '
                    'EXIF orientation is applied first, so rotation is relative '
                    'to how the image is displayed.',
        epilog='examples:\n'
               '  ipro rotate photo.jpg --degrees 90     # 90 degrees clockwise\n'
               '  ipro rotate photo.jpg --degrees 270    # 90 degrees counter-clockwise\n'
               '  ipro resize photo.jpg --width 1080 + rotate --degrees 90',
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    rotate_parser.add_argument('file', help='Path to image file')
    rotate_parser.add_argument('--degrees', '-d', type=int, required=True,
                               choices=sorted(ROTATION_TRANSPOSE),
                               help='Clockwise rotation in degrees (90, 180, 270)')
    rotate_parser.add_argument('--output', default=None,
                               help='Output directory (default: rotated/)')
    rotate_parser.add_argument('--quality', type=int, default=DEFAULT_ROTATE_QUALITY,
                               help=f'JPEG/WebP quality 1-100 (default: {DEFAULT_ROTATE_QUALITY})')
    rotate_parser.add_argument('--strip-exif', action='store_true',
                               help='Remove all EXIF metadata from output '
                                    '(by default EXIF is kept, GPS data is stripped)')
    _add_keep_gps_argument(rotate_parser)
    _add_force_argument(rotate_parser)
    rotate_parser.set_defaults(func=cmd_rotate)


def _execute_chain(segments):
    """Execute a chain of commands, forwarding output file paths between steps.

    For each segment after the first, the 'file' positional argument is
    auto-injected from the previous command's output. When a command produces
    multiple output files (e.g., resize with multiple widths), the next
    command is executed once per file.

    Args:
        segments: List of argument segments from split_chain().
                  Each segment is a list of strings (command + args).
    """
    parser = _create_parser()
    output_files = None

    for i, segment in enumerate(segments):
        # TOCTOU detection: verify intermediate files still exist before passing
        # to the next command in the chain
        if output_files is not None and i > 0:
            missing = [f for f in output_files if not Path(f).exists()]
            if missing:
                for mf in missing:
                    print(f"Error: Intermediate file disappeared during chain: {mf}",
                          file=sys.stderr)
                sys.exit(EXIT_READ_ERROR)

        if output_files is not None:
            # Chained command: inject file from previous output
            if not output_files:
                # Previous command produced no output files (e.g., all resize sizes skipped)
                return
            next_output_files = []
            for input_file in output_files:
                # Build full args: subcommand_name + input_file + remaining_args
                full_segment = [segment[0], input_file] + segment[1:]
                try:
                    args = parser.parse_args(join_affix_values(full_segment))
                except SystemExit as e:
                    sys.exit(e.code)
                if not args.command:
                    print("Error: Invalid command in chain", file=sys.stderr)
                    sys.exit(EXIT_INVALID_ARGS)
                try:
                    result = args.func(args)
                except SystemExit as e:
                    sys.exit(e.code)
                if result:
                    next_output_files.extend(result)
            output_files = next_output_files
        else:
            # First command: parse normally
            try:
                args = parser.parse_args(join_affix_values(segment))
            except SystemExit as e:
                sys.exit(e.code)
            if not args.command:
                parser.print_help()
                sys.exit(EXIT_SUCCESS)
            try:
                output_files = args.func(args)
            except SystemExit as e:
                sys.exit(e.code)
            if output_files is None:
                output_files = []


def _main_impl():
    """Implementation of main CLI logic."""
    argv = sys.argv[1:]
    segments = split_chain(argv)

    if not segments:
        # No arguments at all - show help
        parser = _create_parser()
        parser.print_help()
        sys.exit(EXIT_SUCCESS)

    if len(segments) == 1:
        # Single command (no chain) - use standard argparse flow
        parser = _create_parser()
        args = parser.parse_args(join_affix_values(sys.argv[1:]))

        # If no command specified, show help
        if not args.command:
            parser.print_help()
            sys.exit(EXIT_SUCCESS)

        # Execute the command
        args.func(args)
    else:
        # Multiple commands chained with '+'
        _execute_chain(segments)


if __name__ == '__main__':
    main()
