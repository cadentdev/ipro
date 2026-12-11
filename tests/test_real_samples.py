"""Tests against the real-photo samples in tests/data/ (#32)."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
    HEIF_AVAILABLE = True
except ImportError:  # pragma: no cover
    HEIF_AVAILABLE = False

DATA = Path(__file__).parent / "data"
IPRO = Path(__file__).parent.parent / "ipro.py"
GPS_IFD = 0x8825

needs_heif = pytest.mark.skipif(not HEIF_AVAILABLE, reason="pillow-heif not installed")


def run_ipro(*args, cwd=None):
    return subprocess.run([sys.executable, str(IPRO), *map(str, args)],
                          capture_output=True, text=True, cwd=cwd)


@pytest.fixture
def sample(temp_dir):
    """Copy a sample into a temp dir so outputs never land in tests/data."""
    def _copy(name):
        dst = temp_dir / name
        shutil.copy2(DATA / name, dst)
        return dst
    return _copy


def find_output(root, pattern):
    """Return the single output file matching pattern below the input's dir."""
    matches = [m for m in root.rglob(pattern) if m.parent != root]
    assert len(matches) == 1, f"expected one {pattern}, found {matches}"
    return matches[0]


def upright_size(path):
    from PIL import ImageOps
    with Image.open(path) as img:
        return ImageOps.exif_transpose(img).size


class TestSamplesArePresent:
    @pytest.mark.parametrize("name,fmt,upright", [
        pytest.param("IMG_0721.HEIC", "HEIF", (4032, 3024), marks=needs_heif),
        pytest.param("IMG_0658.HEIC", "HEIF", (4284, 5712), marks=needs_heif),
        pytest.param("landscape.heic", "HEIF", (320, 240), marks=needs_heif),
        ("landscape.jpg", "JPEG", (320, 240)),
        ("landscape.png", "PNG", (320, 240)),
        ("landscape.webp", "WEBP", (320, 240)),
        ("portrait_orientation6.jpg", "JPEG", (240, 320)),
        pytest.param("portrait.heic", "HEIF", (240, 320), marks=needs_heif),
        ("multi_frame_mpo.JPG", "MPO", (320, 240)),
    ])
    def test_sample_matches_readme(self, name, fmt, upright):
        path = DATA / name
        with Image.open(path) as img:
            assert img.format == fmt
            exif = img.getexif()
            assert exif.get(0x010F) == "Apple"
            assert GPS_IFD in exif, "samples keep the original GPS on purpose"
        assert upright_size(path) == upright


@needs_heif
class TestRealHeic:
    def test_info_reports_iphone_exif(self):
        result = run_ipro("info", DATA / "IMG_0721.HEIC", "--exif")
        assert result.returncode == 0, result.stderr
        assert "4032x3024" in result.stdout
        assert "iPhone 17 Pro Max" in result.stdout

    @pytest.mark.parametrize("name", ["IMG_0658.HEIC", "portrait.heic"])
    def test_portrait_heic_carries_irot_rotation(self, name):
        """Portrait HEICs are stored sideways; the container rotates them."""
        with Image.open(DATA / name) as img:
            assert img.info.get("original_orientation") == 6
            assert img.width < img.height

    def test_convert_portrait_heic_strip_exif_stays_upright(self, sample):
        src = sample("portrait.heic")
        result = run_ipro("convert", src, "--format", "jpeg", "--strip-exif")
        assert result.returncode == 0, result.stderr
        with Image.open(find_output(src.parent, "portrait.jpg")) as img:
            assert img.size == (240, 320)
            assert GPS_IFD not in img.getexif()

    def test_chain_real_portrait_heic_stays_upright(self, sample):
        """Full-size real portrait through convert --strip-exif + resize."""
        src = sample("IMG_0658.HEIC")
        result = run_ipro("convert", src, "--format", "jpeg", "--strip-exif", "+",
                          "resize", "--width", "300")
        assert result.returncode == 0, result.stderr
        sizes = sorted(Image.open(m).size for m in src.parent.rglob("IMG_0658*.jpg"))
        assert sizes == [(300, 400), (4284, 5712)]

    def test_convert_heic_to_jpeg_strips_gps_keeps_exif(self, sample):
        src = sample("landscape.heic")
        result = run_ipro("convert", src, "--format", "jpeg")
        assert result.returncode == 0, result.stderr
        out = find_output(src.parent, "landscape.jpg")
        with Image.open(out) as img:
            assert img.format == "JPEG"
            assert img.size == (320, 240)
            exif = img.getexif()
            assert GPS_IFD not in exif
            assert exif.get(0x0110) == "iPhone 17 Pro Max"

    def test_resize_heic_outputs_jpeg(self, sample):
        src = sample("landscape.heic")
        result = run_ipro("resize", src, "--width", "160")
        assert result.returncode == 0, result.stderr
        out = find_output(src.parent, "landscape.jpg")
        with Image.open(out) as img:
            assert img.format == "JPEG"
            assert img.size == (160, 120)

    def test_resize_portrait_heic_stays_portrait(self, sample):
        src = sample("portrait.heic")
        result = run_ipro("resize", src, "--width", "120")
        assert result.returncode == 0, result.stderr
        with Image.open(find_output(src.parent, "portrait*.jpg")) as img:
            assert img.size == (120, 160)

    def test_chain_convert_then_resize(self, sample):
        src = sample("landscape.heic")
        result = run_ipro("convert", src, "--format", "jpeg", "+",
                          "resize", "--width", "160")
        assert result.returncode == 0, result.stderr
        sizes = sorted(Image.open(m).size for m in src.parent.rglob("landscape*.jpg"))
        assert sizes == [(160, 120), (320, 240)]


class TestRotatedJpeg:
    def test_resize_orientation6_is_upright(self, sample):
        src = sample("portrait_orientation6.jpg")
        result = run_ipro("resize", src, "--width", "120")
        assert result.returncode == 0, result.stderr
        with Image.open(find_output(src.parent, "portrait_orientation6*.jpg")) as img:
            assert img.size == (120, 160)

    def test_convert_strip_exif_orientation6_is_upright(self, sample):
        src = sample("portrait_orientation6.jpg")
        result = run_ipro("convert", src, "--format", "png", "--strip-exif")
        assert result.returncode == 0, result.stderr
        with Image.open(find_output(src.parent, "portrait_orientation6.png")) as img:
            assert img.size == (240, 320)
            assert GPS_IFD not in img.getexif()


class TestRealMpo:
    def test_extract_both_frames(self, sample):
        src = sample("multi_frame_mpo.JPG")
        result = run_ipro("extract", src)
        assert result.returncode == 0, result.stderr
        frames = [f for f in src.parent.rglob("*") if f.is_file() and f != src]
        assert len(frames) == 2
