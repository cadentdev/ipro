"""--keep-gps for convert and rotate.

convert's GPS note has always said "use --keep-gps to preserve", but the
flag did not exist. GPS stays stripped by default; --keep-gps keeps it.
"""

import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from .fixtures import EXIF_GPS_IFD_TAG

IPRO = str(Path(__file__).parent.parent / 'ipro.py')


def run_ipro(*args):
    return subprocess.run([sys.executable, IPRO] + [str(a) for a in args],
                          capture_output=True, text=True)


def gps_of(path):
    with Image.open(path) as img:
        return dict(img.getexif().get_ifd(EXIF_GPS_IFD_TAG))


@pytest.fixture
def gps_photo(temp_dir):
    img = Image.new('RGB', (400, 300), (200, 30, 30))
    exif = Image.Exif()
    exif[0x010F] = 'Apple'
    gps = exif.get_ifd(EXIF_GPS_IFD_TAG)
    gps[1] = 'N'
    gps[2] = (42.0, 21.0, 15.0)
    path = temp_dir / 'gps.jpg'
    img.save(path, 'JPEG', exif=exif)
    return path


class TestConvertKeepGps:
    def test_default_strips_and_hint_names_a_real_flag(self, gps_photo, temp_dir):
        result = run_ipro('convert', gps_photo, '--format', 'png')
        assert result.returncode == 0, result.stderr
        assert gps_of(temp_dir / 'converted' / 'gps.png') == {}
        assert '--keep-gps' in result.stderr

    def test_keep_gps_preserves_location(self, gps_photo, temp_dir):
        result = run_ipro('convert', gps_photo, '--format', 'jpeg',
                          '--keep-gps', '--output', temp_dir / 'out')
        assert result.returncode == 0, result.stderr
        assert gps_of(temp_dir / 'out' / 'gps.jpg').get(1) == 'N'
        assert 'stripped' not in result.stderr

    def test_strip_exif_wins_over_keep_gps(self, gps_photo, temp_dir):
        result = run_ipro('convert', gps_photo, '--format', 'jpeg',
                          '--keep-gps', '--strip-exif',
                          '--output', temp_dir / 'out')
        assert result.returncode == 0, result.stderr
        assert gps_of(temp_dir / 'out' / 'gps.jpg') == {}


class TestRotateKeepGps:
    def test_default_strips(self, gps_photo, temp_dir):
        result = run_ipro('rotate', gps_photo, '--degrees', '90')
        assert result.returncode == 0, result.stderr
        assert gps_of(temp_dir / 'rotated' / 'gps.jpg') == {}
        assert '--keep-gps' in result.stderr

    def test_keep_gps_preserves_location(self, gps_photo, temp_dir):
        result = run_ipro('rotate', gps_photo, '--degrees', '90',
                          '--keep-gps')
        assert result.returncode == 0, result.stderr
        assert gps_of(temp_dir / 'rotated' / 'gps.jpg').get(1) == 'N'
