"""--grayscale for convert and resize (#40)."""

import io
import struct
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageChops, ImageCms

from .fixtures import EXIF_GPS_IFD_TAG

REPO = Path(__file__).parent.parent
IPRO = str(REPO / 'ipro.py')
DATA = Path(__file__).parent / 'data'

# ITU-R 601 luma of the pure primaries (issue #40, item 2)
LUMA = {(255, 0, 0): 76, (0, 255, 0): 150, (0, 0, 255): 29,
        (255, 255, 255): 255, (0, 0, 0): 0}


def run_ipro(*args):
    return subprocess.run([sys.executable, IPRO] + [str(a) for a in args],
                          capture_output=True, text=True)


def ok(*args):
    result = run_ipro(*args)
    assert result.returncode == 0, result.stderr
    return result


def load(path):
    with Image.open(path) as img:
        img.load()
        return img


def max_channel_spread(img):
    """Largest difference between R, G and B anywhere in the image."""
    r, g, b = img.convert('RGB').split()
    return max(ImageChops.difference(x, y).getextrema()[1]
               for x, y in ((r, g), (g, b), (r, b)))


def p3_profile():
    with Image.open(DATA / 'landscape.png') as img:
        return img.info['icc_profile']


def gray_gamma_profile(gamma):
    """A minimal ICC v2 grayscale profile with a pure gamma curve."""
    def s15(value):
        return struct.pack('>i', round(value * 65536))

    d50 = s15(0.9642) + s15(1.0) + s15(0.8249)
    name = b'gray\0'
    tags = [
        (b'desc', b'desc' + bytes(4) + struct.pack('>I', len(name)) + name
         + bytes(4 + 4 + 2 + 1 + 67)),
        (b'cprt', b'text' + bytes(4) + b'none\0'),
        (b'wtpt', b'XYZ ' + bytes(4) + d50),
        (b'kTRC', b'curv' + bytes(4)
         + struct.pack('>IH', 1, round(gamma * 256))),
    ]
    table, body = struct.pack('>I', len(tags)), b''
    start = 128 + 4 + 12 * len(tags)
    for sig, data in tags:
        table += sig + struct.pack('>II', start + len(body), len(data))
        body += data + bytes(-len(data) % 4)
    header = (struct.pack('>I', start + len(body)) + bytes(4)
              + bytes([2, 0x20, 0, 0]) + b'mntr' + b'GRAY' + b'XYZ '
              + struct.pack('>6H', 2026, 1, 1, 0, 0, 0) + b'acsp'
              + bytes(28) + d50 + bytes(48))
    assert len(header) == 128
    return header + table + body


@pytest.fixture
def color_png(temp_dir):
    """Five 40px-wide solid stripes, one per LUMA key."""
    img = Image.new('RGB', (200, 100))
    for i, color in enumerate(LUMA):
        img.paste(color, (i * 40, 0, (i + 1) * 40, 100))
    path = temp_dir / 'stripes.png'
    img.save(path)
    return path


@pytest.fixture
def color_jpg(temp_dir):
    img = Image.new('RGB', (400, 200), (255, 0, 0))
    img.paste((0, 0, 255), (200, 0, 400, 200))
    path = temp_dir / 'photo.jpg'
    img.save(path, 'JPEG', quality=95, subsampling=0)
    return path


class TestConvertColor:
    @pytest.mark.parametrize('fmt,ext,tolerance', [
        ('png', '.png', 0), ('jpeg', '.jpg', 2), ('webp', '.webp', 3)])
    def test_output_is_colorless_with_standard_luma(self, color_png, temp_dir,
                                                    fmt, ext, tolerance):
        ok('convert', color_png, '--format', fmt, '--grayscale',
           '--output', temp_dir / 'out')
        out = load(temp_dir / 'out' / f'stripes{ext}')
        assert out.size == (200, 100)
        assert max_channel_spread(out) <= tolerance
        gray = out.convert('L')
        for i, expected in enumerate(LUMA.values()):
            assert abs(gray.getpixel((i * 40 + 20, 50)) - expected) <= tolerance

    def test_without_flag_output_stays_in_color(self, color_png, temp_dir):
        ok('convert', color_png, '--format', 'png')
        out = load(temp_dir / 'converted' / 'stripes.png')
        assert out.mode == 'RGB'
        assert out.getpixel((20, 50)) == (255, 0, 0)

    def test_wide_gamut_is_converted_to_srgb_first(self, temp_dir):
        profile = p3_profile()
        source = Image.new('RGB', (64, 64), (230, 40, 40))
        path = temp_dir / 'p3.png'
        source.save(path, icc_profile=profile)

        srgb = ImageCms.profileToProfile(
            source, ImageCms.ImageCmsProfile(io.BytesIO(profile)),
            ImageCms.createProfile('sRGB'), outputMode='RGB')
        expected = srgb.convert('L').getpixel((5, 5))
        naive = source.convert('L').getpixel((5, 5))
        assert abs(expected - naive) >= 3  # the sample can tell them apart

        ok('convert', path, '--format', 'png', '--grayscale')
        out = load(temp_dir / 'converted' / 'p3.png')
        assert abs(out.getpixel((5, 5)) - expected) <= 1

    def test_gray_profile_is_honored(self, temp_dir):
        path = temp_dir / 'linear.png'
        Image.new('L', (32, 32), 55).save(
            path, icc_profile=gray_gamma_profile(1.0))
        ok('convert', path, '--format', 'png', '--grayscale')
        out = load(temp_dir / 'converted' / 'linear.png')
        # Linear light 55/255 = 0.216 is 0.502 in sRGB encoding
        assert abs(out.getpixel((5, 5)) - 128) <= 2

    def test_gray_source_keeps_its_values(self, temp_dir):
        path = temp_dir / 'ramp.png'
        ramp = Image.linear_gradient('L')
        ramp.save(path)
        ok('convert', path, '--format', 'png', '--grayscale')
        out = load(temp_dir / 'converted' / 'ramp.png')
        assert out.mode == 'L'
        assert out.tobytes() == ramp.tobytes()

    @pytest.mark.parametrize('mode,name', [
        ('I;16', 'deep.png'), ('I;16B', 'deep.tif')])
    def test_16_bit_gray_is_scaled_not_clipped(self, temp_dir, mode, name):
        path = temp_dir / name
        Image.new(mode, (32, 32), 0x8000).save(path)
        ok('convert', path, '--format', 'png', '--grayscale')
        out = load(temp_dir / 'converted' / 'deep.png')
        assert out.mode == 'L'
        assert abs(out.getpixel((5, 5)) - 128) <= 1

    def test_cmyk_source(self, temp_dir):
        path = temp_dir / 'cmyk.tif'
        Image.new('CMYK', (32, 32), (0, 0, 0, 255)).save(path)
        ok('convert', path, '--format', 'jpeg', '--grayscale')
        out = load(temp_dir / 'converted' / 'cmyk.jpg')
        assert out.mode == 'L'
        assert out.getpixel((5, 5)) <= 2


class TestFileFormat:
    @pytest.mark.parametrize('fmt,ext', [('png', '.png'), ('jpeg', '.jpg')])
    @pytest.mark.parametrize('sample', ['landscape.jpg', 'landscape.png'])
    def test_single_channel_without_rgb_profile(self, temp_dir, sample, fmt, ext):
        # Both samples embed Display P3, which must not leak through
        ok('convert', DATA / sample, '--format', fmt, '--grayscale',
           '--output', temp_dir)
        out = load(temp_dir / f'landscape{ext}')
        assert out.mode == 'L'
        assert 'icc_profile' not in out.info

    def test_webp_keeps_srgb_profile(self, color_png, temp_dir):
        ok('convert', color_png, '--format', 'webp', '--grayscale')
        assert load(temp_dir / 'converted' / 'stripes.webp').info.get('icc_profile')


class TestTransparency:
    @pytest.fixture
    def rgba_png(self, temp_dir):
        """Left half opaque red, right half fully transparent red."""
        img = Image.new('RGBA', (100, 50), (255, 0, 0, 255))
        img.paste((255, 0, 0, 0), (50, 0, 100, 50))
        path = temp_dir / 'logo.png'
        img.save(path)
        return path

    def test_png_keeps_alpha(self, rgba_png, temp_dir):
        ok('convert', rgba_png, '--format', 'png', '--grayscale')
        out = load(temp_dir / 'converted' / 'logo.png')
        assert out.mode == 'LA'
        assert out.getpixel((10, 10)) == (76, 255)
        assert out.getpixel((90, 10))[1] == 0

    def test_webp_keeps_alpha(self, rgba_png, temp_dir):
        ok('convert', rgba_png, '--format', 'webp', '--grayscale')
        out = load(temp_dir / 'converted' / 'logo.webp')
        assert out.mode == 'RGBA'
        assert out.getpixel((10, 10))[3] == 255
        assert out.getpixel((90, 10))[3] == 0

    def test_jpeg_flattens_onto_white(self, rgba_png, temp_dir):
        ok('convert', rgba_png, '--format', 'jpeg', '--grayscale')
        out = load(temp_dir / 'converted' / 'logo.jpg')
        assert out.mode == 'L'
        assert abs(out.getpixel((10, 10)) - 76) <= 2
        assert out.getpixel((90, 10)) >= 253

    def test_palette_transparency(self, temp_dir):
        img = Image.new('P', (40, 40), 0)
        img.putpalette([255, 0, 0, 0, 255, 0])
        img.paste(1, (20, 0, 40, 40))
        path = temp_dir / 'icon.png'
        img.save(path, transparency=1)
        ok('convert', path, '--format', 'png', '--grayscale')
        out = load(temp_dir / 'converted' / 'icon.png')
        assert out.mode == 'LA'
        assert out.getpixel((5, 5)) == (76, 255)
        assert out.getpixel((30, 5))[1] == 0

    def test_opaque_palette_has_no_alpha(self, temp_dir):
        img = Image.new('P', (40, 40), 0)
        img.putpalette([255, 0, 0])
        path = temp_dir / 'icon.png'
        img.save(path)
        ok('convert', path, '--format', 'png', '--grayscale')
        out = load(temp_dir / 'converted' / 'icon.png')
        assert out.mode == 'L'
        assert out.getpixel((5, 5)) == 76

    def test_transparent_color_key_on_gray_source(self, temp_dir):
        img = Image.new('L', (40, 40), 200)
        img.paste(10, (20, 0, 40, 40))
        path = temp_dir / 'key.png'
        img.save(path, transparency=10)
        ok('convert', path, '--format', 'png', '--grayscale')
        out = load(temp_dir / 'converted' / 'key.png')
        assert out.mode == 'LA'
        assert out.getpixel((5, 5)) == (200, 255)
        assert out.getpixel((30, 5))[1] == 0


class TestConvertExistingOptions:
    @pytest.fixture
    def exif_photo(self, temp_dir):
        """Stored landscape, displayed portrait (Orientation 6), with GPS."""
        exif = Image.Exif()
        exif[0x010F] = 'Apple'
        exif[0x0112] = 6
        exif.get_ifd(EXIF_GPS_IFD_TAG)[1] = 'N'
        path = temp_dir / 'iphone.jpg'
        Image.new('RGB', (400, 300), (200, 30, 30)).save(path, 'JPEG', exif=exif)
        return path

    def test_oriented_with_exif_kept_and_gps_stripped(self, exif_photo, temp_dir):
        ok('convert', exif_photo, '--format', 'jpeg', '--grayscale')
        with Image.open(temp_dir / 'converted' / 'iphone.jpg') as out:
            exif = out.getexif()
            assert out.size == (300, 400)
            assert exif.get(0x010F) == 'Apple'
            assert 0x0112 not in exif
            assert dict(exif.get_ifd(EXIF_GPS_IFD_TAG)) == {}

    def test_keep_gps(self, exif_photo, temp_dir):
        ok('convert', exif_photo, '--format', 'jpeg', '--grayscale', '--keep-gps')
        with Image.open(temp_dir / 'converted' / 'iphone.jpg') as out:
            assert out.getexif().get_ifd(EXIF_GPS_IFD_TAG).get(1) == 'N'

    def test_strip_exif(self, exif_photo, temp_dir):
        ok('convert', exif_photo, '--format', 'jpeg', '--grayscale', '--strip-exif')
        with Image.open(temp_dir / 'converted' / 'iphone.jpg') as out:
            assert len(out.getexif()) == 0

    def test_suffix_keeps_color_and_gray_side_by_side(self, color_png, temp_dir):
        ok('convert', color_png, '--format', 'png')
        ok('convert', color_png, '--format', 'png', '--grayscale',
           '--suffix', '-gray')
        assert load(temp_dir / 'converted' / 'stripes.png').mode == 'RGB'
        assert load(temp_dir / 'converted' / 'stripes-gray.png').mode == 'L'

    def test_source_is_still_protected(self, color_png, temp_dir):
        before = color_png.read_bytes()
        result = run_ipro('convert', color_png, '--format', 'png',
                          '--grayscale', '--output', temp_dir)
        assert result.returncode != 0
        assert '--force' in result.stderr
        assert color_png.read_bytes() == before


class TestResize:
    def test_gray_single_channel_at_every_size(self, color_jpg, temp_dir):
        ok('resize', color_jpg, '--width', '100,200', '--grayscale')
        for width in (100, 200):
            out = load(temp_dir / 'resized' / f'photo_{width}.jpg')
            assert out.size == (width, width // 2)
            assert out.mode == 'L'
            assert abs(out.getpixel((10, 10)) - 76) <= 3
            assert abs(out.getpixel((width - 10, 10)) - 29) <= 3

    def test_without_flag_output_stays_in_color(self, color_jpg, temp_dir):
        ok('resize', color_jpg, '--width', '100')
        out = load(temp_dir / 'resized-100w' / 'photo.jpg')
        assert out.mode == 'RGB'
        assert max_channel_spread(out) > 200

    def test_wide_gamut_matches_convert(self, temp_dir):
        path = temp_dir / 'p3.jpg'
        Image.new('RGB', (64, 64), (230, 40, 40)).save(
            path, quality=95, icc_profile=p3_profile())
        ok('convert', path, '--format', 'png', '--grayscale')
        ok('resize', path, '--width', '32', '--grayscale')
        converted = load(temp_dir / 'converted' / 'p3.png').getpixel((5, 5))
        resized = load(temp_dir / 'resized-32w' / 'p3.jpg').getpixel((5, 5))
        assert abs(converted - resized) <= 1

    def test_portrait_orientation(self, temp_dir):
        ok('resize', DATA / 'portrait_orientation6.jpg', '--long-edge', '100',
           '--grayscale', '--output', temp_dir)
        out = load(temp_dir / 'portrait_orientation6.jpg')
        assert out.mode == 'L'
        assert out.height == 100 and out.width < 100

    def test_heic(self, temp_dir):
        pytest.importorskip('pillow_heif')
        ok('resize', DATA / 'landscape.heic', '--width', '100', '--grayscale',
           '--output', temp_dir)
        assert load(temp_dir / 'landscape.jpg').mode == 'L'

    def test_budget_is_measured_on_the_gray_image(self, temp_dir):
        # Heavy color noise over flat gray luma: costly in color, not in gray
        noise = Image.effect_noise((400, 400), 120)
        flat = Image.new('L', noise.size, 128)
        path = temp_dir / 'noise.jpg'
        Image.merge('YCbCr', (flat, noise, noise)).convert('RGB').save(
            path, quality=95, subsampling=0)

        def quality(*extra):
            out = ok('resize', path, '--width', '300', '--max-size', '30KB',
                     '--min-quality', '10', *extra).stdout
            return int(out.split(', q')[1].split(',')[0])

        color_quality, gray_quality = quality(), quality('--grayscale')
        out_path = temp_dir / 'resized-300w' / 'noise.jpg'
        assert load(out_path).mode == 'L'
        assert out_path.stat().st_size <= 30 * 1024
        assert gray_quality > color_quality

    def test_damaged_profile_is_ignored(self, temp_dir):
        path = temp_dir / 'bad.jpg'
        Image.new('RGB', (100, 100), (255, 0, 0)).save(
            path, quality=95, icc_profile=b'not a profile')
        ok('resize', path, '--width', '50', '--grayscale')
        ok('convert', path, '--format', 'jpeg', '--grayscale')
        for folder in ('resized-50w', 'converted'):
            out = load(temp_dir / folder / 'bad.jpg')
            assert abs(out.getpixel((5, 5)) - 76) <= 2


class TestChains:
    def test_resize_then_convert_grayscale(self, color_jpg, temp_dir):
        ok('resize', color_jpg, '--width', '100', '+',
           'convert', '--format', 'png', '--grayscale')
        [out] = temp_dir.rglob('*.png')
        assert load(out).mode == 'L'

    def test_gray_survives_later_steps(self, color_jpg, temp_dir):
        """A gray image stays colorless through steps without the flag."""
        ok('convert', color_jpg, '--format', 'jpeg', '--grayscale', '+',
           'resize', '--width', '100', '+', 'rotate', '--degrees', '90')
        [out] = temp_dir.rglob('rotated/*.jpg')
        assert load(out).size == (50, 100)
        assert max_channel_spread(load(out)) == 0


@pytest.mark.parametrize('command', ['convert', 'resize'])
def test_help_lists_the_flag(command):
    assert '--grayscale' in ok(command, '--help').stdout
