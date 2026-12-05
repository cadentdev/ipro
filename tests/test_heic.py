"""HEIC coverage for resize, convert and chains (issue #32).

Before this file, HEIC was only exercised through `info`. These tests run
generated HEIC files through every command that writes output, including a
HEIC whose stale EXIF Orientation tag must not rotate it a second time.
"""

import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from .fixtures import (
    EXIF_GPS_IFD_TAG,
    EXIF_ORIENTATION_TAG,
    create_heic_file,
    create_oriented_heic_file,
    is_blue,
    is_red,
)

pytest.importorskip('pillow_heif')

IPRO = str(Path(__file__).parent.parent / 'ipro.py')


def run_ipro(*args, cwd=None):
    return subprocess.run(
        [sys.executable, IPRO] + [str(a) for a in args],
        capture_output=True,
        text=True,
        cwd=cwd,
    )


def _assert_upright_portrait(path, expected_size=None):
    """Output is portrait with red on top, and carries no rotation tag."""
    with Image.open(path) as img:
        assert img.getexif().get(EXIF_ORIENTATION_TAG) in (None, 1)
        rgb = img.convert('RGB')
    w, h = rgb.size
    if expected_size is not None:
        assert (w, h) == expected_size
    assert h > w, f"expected portrait output, got {w}x{h}"
    assert is_red(rgb.getpixel((w // 2, h // 4)))
    assert is_blue(rgb.getpixel((w // 2, 3 * h // 4)))


def _gps_of(path):
    with Image.open(path) as img:
        return dict(img.getexif().get_ifd(EXIF_GPS_IFD_TAG))


@pytest.fixture
def plain_heic(temp_dir):
    """Plain 300x400 HEIC with no EXIF."""
    return create_heic_file(temp_dir, filename='IMG_3751.HEIC', size=(300, 400))


@pytest.fixture
def oriented_heic(temp_dir):
    """Upright 200x400 HEIC carrying a stale EXIF Orientation=6 and GPS."""
    return create_oriented_heic_file(temp_dir, filename='IMG_4101.HEIC')


class TestResizeHeic:
    def test_resize_heic_by_width(self, plain_heic, temp_dir):
        result = run_ipro('resize', plain_heic, '--width', '150')
        assert result.returncode == 0, result.stderr
        out = temp_dir / 'resized-150w' / 'IMG_3751.jpg'
        assert out.exists()
        with Image.open(out) as img:
            assert img.format == 'JPEG'
            assert img.size == (150, 200)

    def test_resize_heic_multiple_sizes(self, plain_heic, temp_dir):
        result = run_ipro('resize', plain_heic, '--width', '75,150')
        assert result.returncode == 0, result.stderr
        out_dir = temp_dir / 'resized'
        assert sorted(p.name for p in out_dir.iterdir()) == [
            'IMG_3751_150.jpg', 'IMG_3751_75.jpg']
        with Image.open(out_dir / 'IMG_3751_75.jpg') as img:
            assert img.size == (75, 100)
        with Image.open(out_dir / 'IMG_3751_150.jpg') as img:
            assert img.size == (150, 200)

    def test_resize_heic_never_writes_heic_extension(self, plain_heic,
                                                     temp_dir):
        """Resize writes JPEG, so a .HEIC name would mislabel the output."""
        result = run_ipro('resize', plain_heic, '--width', '75,150')
        assert result.returncode == 0, result.stderr
        suffixes = {p.suffix for p in (temp_dir / 'resized').iterdir()}
        assert suffixes == {'.jpg'}

    def test_resize_oriented_heic_stays_upright(self, oriented_heic, temp_dir):
        result = run_ipro('resize', oriented_heic, '--width', '100')
        assert result.returncode == 0, result.stderr
        _assert_upright_portrait(
            temp_dir / 'resized-100w' / 'IMG_4101.jpg', (100, 200))

    def test_resize_oriented_heic_by_height(self, oriented_heic, temp_dir):
        result = run_ipro('resize', oriented_heic, '--height', '200')
        assert result.returncode == 0, result.stderr
        _assert_upright_portrait(
            temp_dir / 'resized-200h' / 'IMG_4101.jpg', (100, 200))


class TestConvertHeic:
    @pytest.mark.parametrize('fmt,ext,pil_format', [
        ('jpeg', 'jpg', 'JPEG'),
        ('png', 'png', 'PNG'),
        ('webp', 'webp', 'WEBP'),
    ])
    def test_convert_heic_to_format(self, plain_heic, temp_dir,
                                    fmt, ext, pil_format):
        result = run_ipro('convert', plain_heic, '--format', fmt)
        assert result.returncode == 0, result.stderr
        out = temp_dir / 'converted' / f'IMG_3751.{ext}'
        with Image.open(out) as img:
            assert img.format == pil_format
            assert img.size == (300, 400)

    def test_convert_oriented_heic_stays_upright(self, oriented_heic, temp_dir):
        result = run_ipro('convert', oriented_heic, '--format', 'jpeg')
        assert result.returncode == 0, result.stderr
        _assert_upright_portrait(temp_dir / 'converted' / 'IMG_4101.jpg',
                                 (200, 400))

    def test_convert_heic_strips_gps_by_default(self, oriented_heic, temp_dir):
        result = run_ipro('convert', oriented_heic, '--format', 'jpeg')
        assert result.returncode == 0, result.stderr
        out = temp_dir / 'converted' / 'IMG_4101.jpg'
        assert _gps_of(out) == {}
        with Image.open(out) as img:
            # Other EXIF survives
            assert img.getexif().get(0x010F) == 'Apple'

    def test_convert_oriented_heic_strip_exif_stays_upright(
            self, oriented_heic, temp_dir):
        result = run_ipro('convert', oriented_heic, '--format', 'jpeg',
                          '--strip-exif')
        assert result.returncode == 0, result.stderr
        out = temp_dir / 'converted' / 'IMG_4101.jpg'
        _assert_upright_portrait(out, (200, 400))
        with Image.open(out) as img:
            assert len(img.getexif()) == 0


class TestChainHeic:
    def test_convert_then_resize(self, oriented_heic, temp_dir):
        result = run_ipro('convert', oriented_heic, '--format', 'jpeg',
                          '+', 'resize', '--width', '100')
        assert result.returncode == 0, result.stderr
        converted = temp_dir / 'converted' / 'IMG_4101.jpg'
        _assert_upright_portrait(converted, (200, 400))
        assert _gps_of(converted) == {}
        _assert_upright_portrait(temp_dir / 'resized-100w' / 'IMG_4101.jpg',
                                 (100, 200))

    def test_resize_then_convert_webp(self, oriented_heic, temp_dir):
        result = run_ipro('resize', oriented_heic, '--width', '50,100',
                          '+', 'convert', '--format', 'webp')
        assert result.returncode == 0, result.stderr
        webps = sorted(temp_dir.rglob('*.webp'))
        assert len(webps) == 2, list(temp_dir.rglob('*'))
        for path in webps:
            _assert_upright_portrait(path)


class TestInfoOrientedHeic:
    def test_info_reports_upright_dimensions(self, oriented_heic):
        result = run_ipro('info', oriented_heic, '--short')
        assert result.returncode == 0, result.stderr
        assert '200' in result.stdout and '400' in result.stdout
        assert 'portrait' in result.stdout
