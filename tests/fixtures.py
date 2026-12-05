"""Test fixtures for creating synthetic images with EXIF data."""

import io
from pathlib import Path
from PIL import Image, ExifTags
from PIL.ExifTags import TAGS
import tempfile
import os


def create_test_image(width, height, color=(255, 0, 0), format='JPEG'):
    """
    Create a test image with specified dimensions.

    Args:
        width: Image width in pixels
        height: Image height in pixels
        color: RGB tuple for image color
        format: Image format (JPEG, PNG, etc.)

    Returns:
        PIL Image object
    """
    img = Image.new('RGB', (width, height), color)
    return img


def create_image_with_exif(width, height, exif_data=None, color=(0, 255, 0)):
    """
    Create a test JPEG image with synthetic EXIF data.

    Args:
        width: Image width in pixels
        height: Image height in pixels
        exif_data: Dictionary of EXIF tag names to values
        color: RGB tuple for image color

    Returns:
        bytes: JPEG image data with EXIF
    """
    img = Image.new('RGB', (width, height), color)

    # Create EXIF data if provided
    if exif_data:
        # Convert tag names to tag IDs
        exif_ifd = {}
        for tag_name, value in exif_data.items():
            # Find the tag ID for this tag name
            tag_id = None
            for id, name in TAGS.items():
                if name == tag_name:
                    tag_id = id
                    break

            if tag_id is not None:
                exif_ifd[tag_id] = value

        # Create EXIF bytes
        from PIL import Image as PILImage
        exif_bytes = PILImage.Exif()
        for tag_id, value in exif_ifd.items():
            exif_bytes[tag_id] = value

        # Save with EXIF
        output = io.BytesIO()
        img.save(output, format='JPEG', exif=exif_bytes)
        return output.getvalue()

    # Save without EXIF
    output = io.BytesIO()
    img.save(output, format='JPEG')
    return output.getvalue()


def save_test_image(image_bytes, directory=None, filename='test.jpg'):
    """
    Save image bytes to a temporary file.

    Args:
        image_bytes: Bytes of image data
        directory: Directory to save in (uses temp dir if None)
        filename: Filename to use

    Returns:
        Path: Path to saved file
    """
    if directory is None:
        directory = tempfile.gettempdir()

    filepath = Path(directory) / filename
    filepath.write_bytes(image_bytes)
    return filepath


def create_test_image_file(width, height, directory=None, filename='test.jpg',
                           exif_data=None, color=(0, 255, 0)):
    """
    Create and save a test image file with optional EXIF data.

    Args:
        width: Image width in pixels
        height: Image height in pixels
        directory: Directory to save in (uses temp dir if None)
        filename: Filename to use
        exif_data: Dictionary of EXIF tag names to values
        color: RGB tuple for image color

    Returns:
        Path: Path to created file
    """
    image_bytes = create_image_with_exif(width, height, exif_data, color)
    return save_test_image(image_bytes, directory, filename)


# Common aspect ratios for testing
ASPECT_RATIOS = {
    'square': (1000, 1000),  # 1:1
    'landscape_4_3': (1200, 900),  # 4:3
    'landscape_3_2': (1500, 1000),  # 3:2
    'landscape_16_9': (1920, 1080),  # 16:9
    'landscape_instagram': (1910, 1000),  # 1.91:1
    'portrait_4_5': (1080, 1350),  # 4:5
    'portrait_9_16': (1080, 1920),  # 9:16
    'portrait_3_4': (900, 1200),  # 3:4
    'portrait_2_3': (1000, 1500),  # 2:3
    'landscape_5_4': (1250, 1000),  # 5:4
    'weird_ratio': (1234, 567),  # Non-standard ratio
}


# Sample EXIF data sets for testing
EXIF_DATA_FULL = {
    'DateTimeOriginal': '2024:11:12 14:30:00',
    'DateTime': '2024:11:12 14:30:00',
    'Make': 'Canon',
    'Model': 'Canon EOS 5D Mark IV',
    'Orientation': 1,
    'XResolution': (72, 1),
    'YResolution': (72, 1),
    'ResolutionUnit': 2,
    'Software': 'Adobe Lightroom',
    'Artist': 'Test Photographer',
}


EXIF_DATA_MINIMAL = {
    'DateTimeOriginal': '2024:11:12 14:30:00',
    'Make': 'Apple',
    'Model': 'iPhone 15 Pro',
}


EXIF_DATA_NO_DATE = {
    'Make': 'Sony',
    'Model': 'Alpha 7 IV',
    'Orientation': 1,
}


def create_mpo_file(directory, filename='test.mpo',
                    frame1_size=(800, 600), frame2_size=(800, 600),
                    frame1_color=(255, 0, 0), frame2_color=(0, 0, 255)):
    """
    Create a synthetic MPO (Multi-Picture Object) file with two frames.

    MPO files are JPEG-based containers with multiple images.
    Pillow can write MPO by saving a JPEG with append_images.

    Args:
        directory: Directory to save the file in
        filename: Output filename
        frame1_size: (width, height) of first frame
        frame2_size: (width, height) of second frame
        frame1_color: RGB color of first frame
        frame2_color: RGB color of second frame

    Returns:
        Path: Path to created MPO file
    """
    frame1 = Image.new('RGB', frame1_size, frame1_color)
    frame2 = Image.new('RGB', frame2_size, frame2_color)

    filepath = Path(directory) / filename
    frame1.save(filepath, format='MPO', save_all=True, append_images=[frame2])

    return filepath


# EXIF Orientation tag ID (0x0112)
EXIF_ORIENTATION_TAG = 0x0112


def create_oriented_image_file(directory, filename='oriented.jpg',
                               stored_size=(400, 200), orientation=6,
                               extra_exif=None):
    """
    Create a JPEG whose *stored* pixels are split left-red / right-blue and
    which carries an EXIF Orientation tag (e.g. 6 = iPhone portrait).

    With orientation 6 (rotate 90 CW to display), the displayed image is
    portrait, with red on top and blue on the bottom.

    Args:
        directory: Directory to save the file in
        filename: Output filename
        stored_size: (width, height) of the stored pixel data
        orientation: EXIF Orientation value (1-8)
        extra_exif: Optional dict of {tag_id: value} to add to EXIF

    Returns:
        Path: Path to created file
    """
    width, height = stored_size
    img = Image.new('RGB', (width, height), (0, 0, 255))
    img.paste((255, 0, 0), (0, 0, width // 2, height))

    exif = Image.Exif()
    exif[EXIF_ORIENTATION_TAG] = orientation
    for tag_id, value in (extra_exif or {}).items():
        exif[tag_id] = value

    filepath = Path(directory) / filename
    img.save(filepath, format='JPEG', quality=95, exif=exif)
    return filepath


def create_split_image_file(directory, filename='split.jpg', size=(400, 200),
                            format='JPEG'):
    """
    Create an image (no EXIF) split left-red / right-blue.

    Returns:
        Path: Path to created file
    """
    width, height = size
    img = Image.new('RGB', (width, height), (0, 0, 255))
    img.paste((255, 0, 0), (0, 0, width // 2, height))
    filepath = Path(directory) / filename
    img.save(filepath, format=format)
    return filepath


def is_red(pixel):
    """True if an RGB pixel is predominantly red (tolerant of JPEG noise)."""
    r, g, b = pixel[:3]
    return r > 200 and g < 60 and b < 60


def is_blue(pixel):
    """True if an RGB pixel is predominantly blue (tolerant of JPEG noise)."""
    r, g, b = pixel[:3]
    return b > 200 and r < 60 and g < 60


def create_heic_file(directory, filename='IMG_3751.HEIC', size=(300, 400),
                     color=(0, 128, 255)):
    """
    Create a real HEIC/HEIF file (requires pillow-heif).

    Defaults mimic an iPhone portrait photo (3:4) at a small size.

    Returns:
        Path: Path to created file
    """
    from pillow_heif import register_heif_opener
    register_heif_opener()

    filepath = Path(directory) / filename
    Image.new('RGB', size, color).save(filepath, format='HEIF', quality=80)
    return filepath


def create_jpeg_with_heic_extension(directory, filename='IMG_3494.HEIC',
                                    stored_size=(400, 300), orientation=6):
    """
    Create a JPEG saved with a misleading .HEIC extension, as photo-library
    exports sometimes produce. Like an iPhone portrait, the pixels are stored
    landscape with EXIF Orientation=6, so it displays as 3:4 portrait.

    Returns:
        Path: Path to created file
    """
    return create_oriented_image_file(
        directory, filename, stored_size=stored_size, orientation=orientation,
        extra_exif={0x010F: 'Apple', 0x0110: 'iPhone 15 Pro'},
    )


# EXIF GPS IFD pointer tag (0x8825)
EXIF_GPS_IFD_TAG = 0x8825


def create_oriented_heic_file(directory, filename='IMG_4101.HEIC',
                              size=(200, 400), exif_orientation=6,
                              with_gps=True):
    """
    Create a HEIC that looks like an iPhone portrait after libheif decoding:
    the stored pixels are already upright (portrait, red top / blue bottom),
    but the EXIF block still says Orientation=6.

    Real iPhone HEICs record rotation in the HEIF container (``irot``) *and*
    in EXIF. libheif applies ``irot`` while decoding, so if anything applied
    the stale EXIF tag again the photo would come out sideways. This fixture
    guards against that double rotation.

    Args:
        directory: Directory to save the file in
        filename: Output filename
        size: (width, height) of the upright pixels
        exif_orientation: EXIF Orientation value to embed
        with_gps: Embed a GPS IFD (for GPS-stripping tests)

    Returns:
        Path: Path to created file (requires pillow-heif)
    """
    from pillow_heif import register_heif_opener
    register_heif_opener()

    width, height = size
    img = Image.new('RGB', (width, height), (0, 0, 255))
    img.paste((255, 0, 0), (0, 0, width, height // 2))

    exif = Image.Exif()
    exif[EXIF_ORIENTATION_TAG] = exif_orientation
    exif[0x010F] = 'Apple'
    exif[0x0110] = 'iPhone 15 Pro'
    if with_gps:
        gps = exif.get_ifd(EXIF_GPS_IFD_TAG)
        gps[1] = 'N'
        gps[2] = (37.0, 46.0, 30.0)
        gps[3] = 'W'
        gps[4] = (122.0, 25.0, 10.0)

    filepath = Path(directory) / filename
    img.save(filepath, format='HEIF', quality=90, exif=exif)
    return filepath
